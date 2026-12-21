"""Stock import: add many inventory units at once from a CSV or Excel file.

The file is always checked first (nothing saved) so the manager sees every row's result. Importing then saves
only the rows that passed; rows with problems are listed and left out. The browser keeps the file and sends it
again to import, so nothing is stored between the two steps."""
import csv
import io
import re
import zipfile
from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from qq.errors import AppError, conflict, ok
from qq.showroom.context import MANAGERS
from qq.showroom.deps import Ctx, business
from qq.showroom.reports import ist_today
from qq.types import FIRST_YEAR
from qq.showroom_db.catalogue import Brand, InventoryUnit, Variant, VehicleModel

router = APIRouter(tags=["catalogue"])

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
TEMPLATE_HEADER = ["Vehicle", "Chassis number", "Engine number", "Colour", "Arrived on"]
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y", "%d-%b-%Y", "%d-%b-%y", "%d-%B-%Y")  # day before month, as in India

# Column headings people use in dealer stock lists, after lower-casing and dropping punctuation.
ALIASES = {
    "vehicle": "vehicle", "vehicle name": "vehicle", "model variant": "vehicle", "product": "vehicle",
    "brand": "brand", "make": "brand",
    "model": "model", "model name": "model",
    "variant": "variant", "variant name": "variant", "version": "variant",
    "chassis": "chassis", "chassis number": "chassis", "chassis no": "chassis", "frame number": "chassis",
    "frame no": "chassis", "vin": "chassis", "vin number": "chassis",
    "engine": "engine", "engine number": "engine", "engine no": "engine",
    "arrived on": "arrived", "arrived": "arrived", "arrival date": "arrived", "date of arrival": "arrived",
    "received on": "arrived", "received date": "arrived", "date received": "arrived", "inward date": "arrived",
    "colour": "colour", "color": "colour", "colour name": "colour", "color name": "colour",
}


def _norm(text) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-z]+", " ", str(text or "").lower())).strip()


def _cell(value) -> str:
    """Spreadsheet cells come back as numbers when they look like numbers: 123456.0 becomes "123456"."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _date(text: str) -> date | None:
    """An Excel date cell arrives as "2026-12-01 00:00:00"; typed dates are read day first."""
    text = re.sub(r"[\s/.]+", "-", re.sub(r"[ T]00:00:00$", "", text))
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _read_rows(data: bytes) -> list[list[str]]:
    if data[:4] == b"PK\x03\x04":  # an .xlsx file is a zip archive
        from openpyxl import load_workbook

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:  # refuse zip bombs before openpyxl unpacks anything
                if sum(i.file_size for i in z.infolist()) > 40 * MAX_BYTES:
                    raise AppError("INVALID_FILE", "That spreadsheet is too large to import.", 422)
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            ws = wb.worksheets[0]
            rows = []
            for r in ws.iter_rows(values_only=True):
                rows.append([_cell(v) for v in r])
                if len(rows) > MAX_ROWS + 1:
                    break
            wb.close()
            return rows
        except AppError:
            raise
        except Exception:
            raise AppError("INVALID_FILE", "That Excel file couldn't be read. Save it as .xlsx or .csv and try again.", 422)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    if "\x00" in text:
        raise AppError("INVALID_FILE", "Upload a CSV or Excel (.xlsx) file.", 422)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [[_cell(v) for v in r] for r in csv.reader(io.StringIO(text), dialect)]


def _columns(header: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, h in enumerate(header):
        key = ALIASES.get(_norm(h))
        if key and key not in found:
            found[key] = i
    if "chassis" not in found:
        raise AppError("MISSING_COLUMN", "The first row must name the columns, including a 'Chassis number' column. "
                       "Download the template to see the layout.", 422)
    if "vehicle" not in found and not ("model" in found and "variant" in found):
        raise AppError("MISSING_COLUMN", "Add a 'Vehicle' column, or 'Model' and 'Variant' columns. "
                       "Download the template to see the layout.", 422)
    return found


async def _vehicle_names(ctx: Ctx) -> tuple[dict[str, object], dict[str, list], list[str]]:
    """Full names ("Brand Model Variant") and short names ("Model Variant") of the vehicles on sale."""
    rows = (await ctx.db.execute(
        select(Variant.id, Brand.name, VehicleModel.name, Variant.name)
        .join(VehicleModel, VehicleModel.id == Variant.model_id).join(Brand, Brand.id == VehicleModel.brand_id)
        .where(Variant.deleted_at.is_(None)).order_by(func.lower(Brand.name), func.lower(VehicleModel.name),
                                                      func.lower(Variant.name)))).all()
    full, short, shown = {}, {}, []
    for vid, brand, model, variant in rows:
        full[_norm(f"{brand} {model} {variant}")] = vid
        short.setdefault(_norm(f"{model} {variant}"), []).append(vid)
        shown.append(f"{brand} {model} {variant}")
    return full, short, shown


async def _check(ctx: Ctx, data: bytes) -> list[dict]:
    rows = _read_rows(data)
    while rows and not any(rows[0]):
        rows.pop(0)
    if not rows:
        raise AppError("INVALID_FILE", "The file is empty.", 422)
    col = _columns(rows[0])
    body = rows[1:]
    if len(body) > MAX_ROWS:
        raise AppError("TOO_MANY_ROWS", f"Import at most {MAX_ROWS} units at a time. Split the file and try again.", 422)
    full, short, _ = await _vehicle_names(ctx)
    get = lambda r, key: r[col[key]].strip() if key in col and col[key] < len(r) else ""  # noqa: E731
    chassis_in_file = [get(r, "chassis").upper() for r in body]
    existing = set()
    wanted = [c for c in chassis_in_file if c]
    for i in range(0, len(wanted), 500):
        existing |= set((await ctx.db.execute(select(InventoryUnit.chassis_number).where(
            func.upper(InventoryUnit.chassis_number).in_(wanted[i:i + 500])))).scalars())
    existing = {c.upper() for c in existing}
    today = ist_today()
    seen: set[str] = set()
    out = []
    for n, r in enumerate(body, start=2):  # row 1 is the heading, as the spreadsheet numbers it
        if not any(v.strip() for v in r):
            continue
        if "vehicle" in col and get(r, "vehicle"):
            vehicle = get(r, "vehicle")
        else:
            vehicle = " ".join(x for x in (get(r, "brand"), get(r, "model"), get(r, "variant")) if x)
        chassis, engine, colour = get(r, "chassis").upper(), get(r, "engine"), get(r, "colour")
        arrived_text = get(r, "arrived")
        arrived = _date(arrived_text) if arrived_text else None
        key = _norm(vehicle)
        vid = full.get(key)
        problem = None
        if vid is None and len(short.get(key, [])) == 1:
            vid = short[key][0]
        if not chassis:
            problem = "No chassis number."
        elif not 3 <= len(chassis) <= 100:
            problem = "The chassis number must be 3 to 100 characters."
        elif chassis in seen:
            problem = "This chassis number is already on an earlier row."
        elif chassis in existing:
            problem = "This chassis number is already in stock."
        elif not vehicle:
            problem = "No vehicle."
        elif vid is None:
            problem = ("More than one brand has this model and variant: add the brand name." if len(short.get(key, [])) > 1
                       else "No vehicle with this name. Add it under Vehicles first, or fix the spelling.")
        elif len(engine) > 100:
            problem = "The engine number is too long (100 characters at most)."
        elif len(colour) > 50:
            problem = "The colour is too long (50 characters at most)."
        elif arrived_text and (arrived is None or arrived.year < FIRST_YEAR):
            problem = "The arrival date isn't clear. Write it like 25-12-2026 (day, month, year)."
        elif arrived and arrived > today:
            problem = "The arrival date is in the future."
        if chassis:
            seen.add(chassis)
        out.append({"row": n, "vehicle": vehicle, "variant_id": str(vid) if vid and not problem else None,
                    "chassis_number": chassis, "engine_number": engine or None, "colour": colour or None,
                    "arrived_on": arrived.isoformat() if arrived else None, "ok": problem is None, "problem": problem})
    if not out:
        raise AppError("INVALID_FILE", "The file has a heading row but no units under it.", 422)
    return out


async def _upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise AppError("FILE_TOO_LARGE", "The file must be 2 MB or smaller.", 422)
    return data


def _summary(rows: list[dict], imported: int = 0) -> dict:
    good = sum(r["ok"] for r in rows)
    return {"rows": rows, "ok_count": good, "problem_count": len(rows) - good, "imported": imported}


@router.post("/inventory/import/check")
async def check_import(file: UploadFile = File(...), ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Reads the file and reports every row. Saves nothing."""
    return ok(_summary(await _check(ctx, await _upload(file))))


@router.post("/inventory/import")
async def run_import(file: UploadFile = File(...), ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Checks the file again, then adds the rows that pass. Rows with problems are reported and left out."""
    rows = await _check(ctx, await _upload(file))
    good = [r for r in rows if r["ok"]]
    if not good:
        raise AppError("NOTHING_TO_IMPORT", "No row can be imported. Fix the problems shown and try again.", 422)
    for r in good:
        ctx.db.add(InventoryUnit(variant_id=r["variant_id"], chassis_number=r["chassis_number"],
                                 engine_number=r["engine_number"], colour=r["colour"],
                                 arrived_on=date.fromisoformat(r["arrived_on"]) if r["arrived_on"] else None))
    try:
        await ctx.db.flush()
    except IntegrityError:
        await ctx.db.rollback()
        raise conflict("Someone added some of these chassis numbers just now. Check the file again.", "DUPLICATE")
    ctx.log("INVENTORY_IMPORTED", "inventory_unit", None, f"{len(good)} units imported",
            details={"imported": len(good), "left_out": len(rows) - len(good)})
    await ctx.db.commit()
    return ok(_summary(rows, imported=len(good)))


@router.get("/inventory/import/template")
async def template(format: str = Query("xlsx", pattern="^(csv|xlsx)$"), ctx: Ctx = Depends(business(*MANAGERS))):
    """An empty sheet with the right headings. The Excel version also lists this showroom's vehicle names."""
    _, _, names = await _vehicle_names(ctx)
    if format == "csv":
        buf = io.StringIO()
        csv.writer(buf).writerow(TEMPLATE_HEADER)
        data, mime = ("\ufeff" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8"
    else:
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "Stock"
        ws.append(TEMPLATE_HEADER)
        for letter, width in zip("ABCDE", (40, 24, 20, 16, 16)):
            ws.column_dimensions[letter].width = width
        vs = wb.create_sheet("Vehicle names")
        vs.append(["Copy a name from here into the Vehicle column"])
        for n in names:
            vs.append(["'" + n if n[:1] in "=+-@" else n])
        vs.column_dimensions["A"].width = 50
        out = io.BytesIO()
        wb.save(out)
        data, mime = out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="stock-import.{format}"'})
