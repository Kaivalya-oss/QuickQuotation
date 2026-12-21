"""Stock import from CSV and Excel: every row is checked first, then only good rows are added."""
import io

from openpyxl import Workbook, load_workbook

from tests.conftest import H
from tests.test_leads import team
from tests.test_quotations import B

U = f"{B}/inventory/import"


def send(showroom, token, data: bytes, name="stock.csv", path="/check"):
    return showroom.post(f"{U}{path}", headers=H(token), files={"file": (name, data, "application/octet-stream")})


def xlsx(rows) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def test_check_then_import_csv(admin, showroom):
    s = await team(admin, showroom)
    await showroom.post(f"{B}/inventory", headers=H(s.owner), json={"variant_id": s.std["id"], "chassis_number": "OLD123"})
    csv_file = ("Vehicle,Chassis number,Engine number,Colour\n"
                "Velo Sprint 125 Standard,ch001,EN1,Red\n"
                "sprint 125  deluxe,CH002,,Blue\n"           # short name, odd spacing and case
                "Velo Sprint 125 Standard,CH001,EN9,Red\n"   # repeated in the file
                "Velo Sprint 125 Standard,old123,,\n"        # already in stock
                ",,,\n"                                      # blank line: skipped
                "Velo Rocket 500,CH003,,\n"                  # unknown vehicle
                "Velo Sprint 125 Standard,,EN4,\n").encode()  # no chassis
    assert (await send(showroom, s.sp1["tok"], csv_file)).status_code == 403
    r = await send(showroom, s.owner, csv_file)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert (d["ok_count"], d["problem_count"], d["imported"]) == (2, 4, 0)
    assert [x["row"] for x in d["rows"]] == [2, 3, 4, 5, 7, 8]
    assert d["rows"][0]["chassis_number"] == "CH001" and d["rows"][1]["variant_id"] == s.dlx["id"]
    assert "earlier row" in d["rows"][2]["problem"] and "already in stock" in d["rows"][3]["problem"]
    assert "No vehicle" in d["rows"][4]["problem"] and "chassis" in d["rows"][5]["problem"]
    # Checking saved nothing.
    units = (await showroom.get(f"{B}/inventory", headers=H(s.owner))).json()["data"]["items"]
    assert len(units) == 1
    r = await send(showroom, s.owner, csv_file, path="")
    assert r.status_code == 200 and r.json()["data"]["imported"] == 2
    units = (await showroom.get(f"{B}/inventory", headers=H(s.owner))).json()["data"]["items"]
    assert sorted(u["chassis_number"] for u in units) == ["CH001", "CH002", "OLD123"]
    assert {u["chassis_number"]: u["colour"] for u in units}["CH002"] == "Blue"
    # Importing the same file again adds nothing.
    assert (await send(showroom, s.owner, csv_file, path="")).status_code == 422


async def test_excel_with_model_and_variant_columns(admin, showroom):
    s = await team(admin, showroom)
    data = xlsx([["Model", "Variant", "Chassis No.", "Engine No.", "Color"],
                 ["Sprint 125", "Standard", "XL001", 123456.0, "Black"],
                 ["Sprint 125", "Deluxe", "XL002", None, None]])
    r = await send(showroom, s.owner, data, "stock.xlsx", path="")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["imported"] == 2
    units = {u["chassis_number"]: u for u in (await showroom.get(f"{B}/inventory", headers=H(s.owner))).json()["data"]["items"]}
    assert units["XL001"]["engine_number"] == "123456" and units["XL001"]["variant_id"] == s.std["id"]


async def test_bad_files_are_refused_plainly(admin, showroom):
    s = await team(admin, showroom)
    for data, code in ((b"", "INVALID_FILE"), (b"Name,Price\nx,1\n", "MISSING_COLUMN"),
                       (b"Chassis number\nABC123\n", "MISSING_COLUMN"),
                       (b"PK\x03\x04 not really a spreadsheet", "INVALID_FILE"),
                       (b"Vehicle,Chassis number\n", "INVALID_FILE"),
                       (b"Vehicle,Chassis\n" + b"x,y\n" * 2001, "TOO_MANY_ROWS"),
                       (b"x" * (2 * 1024 * 1024 + 1), "FILE_TOO_LARGE")):
        r = await send(showroom, s.owner, data)
        assert r.status_code == 422 and r.json()["error"]["code"] == code, (code, r.text)


async def test_template_lists_this_showrooms_vehicles(admin, showroom):
    s = await team(admin, showroom)
    r = await showroom.get(f"{U}/template", headers=H(s.owner))
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert [c.value for c in wb["Stock"][1]] == ["Vehicle", "Chassis number", "Engine number", "Colour", "Arrived on"]
    names = [row[0].value for row in wb["Vehicle names"].iter_rows(min_row=2)]
    assert names == ["Velo Sprint 125 Deluxe", "Velo Sprint 125 Standard"]
    csv_r = await showroom.get(f"{U}/template?format=csv", headers=H(s.owner))
    assert csv_r.content.decode("utf-8-sig").strip() == "Vehicle,Chassis number,Engine number,Colour,Arrived on"
    assert (await showroom.get(f"{U}/template", headers=H(s.sp1["tok"]))).status_code == 403
