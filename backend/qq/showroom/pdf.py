"""The quotation PDF. Rendered from a frozen snapshot and a frozen presentation (branding, logo reference and
verified legal identity), never from live rows, and with no network access.

Presets (PROVISIONAL, see qq/showroom/branding.py): STANDARD (accent-coloured title), BOLD (title on a solid
accent band) and MINIMAL (dark text, light rules).
"""
import hashlib
import logging
import uuid
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

log = logging.getLogger("qq.pdf")
WIDTH = 178 * mm


def _rs(value: str) -> str:
    amount = float(value)
    whole, frac = f"{amount:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ("Rs " + ",".join(groups + [tail]) + "." + frac) if groups else f"Rs {tail}.{frac}"


def _p(text: str, style) -> Paragraph:
    return Paragraph(escape(text or "").replace("\n", "<br/>"), style)


def _logo(presentation: dict, tenant_id: uuid.UUID) -> Image | None:
    logo = presentation.get("logo")
    if not logo:
        return None
    from qq.storage import object_store

    try:
        data = object_store().get(logo["key"], tenant_id)
    except OSError:
        log.warning("Logo file missing; rendering without it")
        return None
    if hashlib.sha256(data).hexdigest() != logo["sha256"]:
        log.warning("Logo failed its integrity check; rendering without it")
        return None
    height = 18 * mm
    width = min(height * logo["width"] / max(logo["height"], 1), 60 * mm)
    return Image(BytesIO(data), width=width, height=width * logo["height"] / max(logo["width"], 1))


def _identity_lines(identity: dict | None) -> list[str]:
    if not identity:
        return []
    lines = [identity["legal_name"]]
    address = ", ".join(x for x in (identity.get("address_line1"), identity.get("address_line2"),
                                    identity.get("city"), f"{identity.get('state')} {identity.get('pincode')}") if x)
    lines.append(address)
    if identity.get("gstin"):
        lines.append(f"GSTIN: {identity['gstin']}")
    return lines


def render_quotation(state: dict, customer: dict, presentation: dict, tenant_id: uuid.UUID) -> bytes:
    branding = presentation.get("branding") or {}
    preset = branding.get("preset", "STANDARD")
    accent = colors.HexColor(branding.get("accent_color") or "#1f4e79")
    ink = colors.HexColor("#222222")
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"Quotation {state['quotation_number']}",
                            author=presentation.get("showroom_name", ""), creator="QuickQuotation")
    styles = getSampleStyleSheet()
    title_colour = colors.white if preset == "BOLD" else (ink if preset == "MINIMAL" else accent)
    h = ParagraphStyle("h", parent=styles["Title"], textColor=title_colour, fontSize=18, alignment=0, spaceAfter=0)
    small = ParagraphStyle("s", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#444444"))
    band_small = ParagraphStyle("bs", parent=small, textColor=colors.white if preset == "BOLD" else small.textColor)
    normal = ParagraphStyle("n", parent=styles["Normal"], fontSize=9.5)
    bold = ParagraphStyle("b", parent=normal, fontName="Helvetica-Bold")

    # Header: logo, display name, verified legal identity, contact details.
    details = [_p(presentation.get("showroom_name", ""), h)]
    details += [_p(line, band_small) for line in _identity_lines(presentation.get("legal_identity"))]
    contact = " | ".join(x for x in (branding.get("contact_phone"), branding.get("contact_email")) if x)
    if contact:
        details.append(_p(contact, band_small))
    logo = _logo(presentation, tenant_id)
    cells = [[logo, details]] if logo else [[details]]
    header = Table(cells, colWidths=[64 * mm, WIDTH - 64 * mm] if logo else [WIDTH])
    header_style = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 6)]
    if preset == "BOLD":
        header_style += [("BACKGROUND", (0, 0), (-1, -1), accent), ("TOPPADDING", (0, 0), (-1, -1), 8),
                         ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]
    else:
        header_style += [("LINEBELOW", (0, 0), (-1, -1), 1.2 if preset == "STANDARD" else 0.4,
                          accent if preset == "STANDARD" else colors.HexColor("#999999"))]
    header.setStyle(TableStyle(header_style))
    story = [header, Spacer(1, 6), _p("Vehicle quotation", small), Spacer(1, 4)]
    if state["status"] == "DRAFT":
        story.append(_p("DRAFT - not an issued quotation", ParagraphStyle("d", parent=bold, textColor=colors.red)))

    meta = [["Quotation no.", state["quotation_number"], "Date", date.today().strftime("%d %b %Y")],
            ["Customer", customer.get("name", ""), "Valid until",
             date.fromisoformat(state["valid_until"]).strftime("%d %b %Y") if state.get("valid_until") else "-"],
            ["Phone", customer.get("phone", ""), "Payment", state["payment_mode"].title()]]
    t = Table([[_p(c, bold if i % 2 == 0 else normal) for i, c in enumerate(row)] for row in meta],
              colWidths=[28 * mm, 62 * mm, 24 * mm, 64 * mm])
    t.setStyle(TableStyle([("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 3)]))
    story += [t, Spacer(1, 8)]

    options = state["options"]
    rows = [("Ex-showroom price", "ex_showroom_price"), ("Insurance", "insurance_price"), ("RTO", "rto_price"),
            ("Other charges", "other_charges"), ("Accessories", "accessories_total"),
            ("Additional items", "custom_items_total"), ("On-road price", "on_road_price")]
    data = [[_p(x, bold) for x in [""] + [o["vehicle"] for o in options]]]
    for label, key in rows:
        if key in ("other_charges", "custom_items_total") and all(float(o[key]) == 0 for o in options):
            continue
        data.append([_p(label, bold if key == "on_road_price" else normal)] + [_p(_rs(o[key]), normal) for o in options])
    for label, getter in (("Offer", lambda o: o["offer_discount"]),
                          ("Government discount", lambda o: o["government_discount"]["amount"]),
                          ("Company discount", lambda o: o["company_discount"]["amount"])):
        if any(float(getter(o)) for o in options):
            data.append([_p(label, normal)] + [_p("- " + _rs(getter(o)), normal) for o in options])
    data.append([_p("Final price", bold)] + [_p(_rs(o["final_price"]), bold) for o in options])
    first = 52 * mm
    table = Table(data, colWidths=[first] + [(WIDTH - first) / len(options)] * len(options), repeatRows=1)
    tint = colors.HexColor("#f2f2f2") if preset == "MINIMAL" else colors.Color(accent.red, accent.green, accent.blue,
                                                                               alpha=0.12)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), tint),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, ink if preset == "MINIMAL" else accent),
        ("LINEABOVE", (0, -1), (-1, -1), 0.8, ink if preset == "MINIMAL" else accent),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d7de")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(table)
    for o in options:
        extras = [f"{a['name']} ({_rs(a['price'])})" for a in o["accessories"]]
        extras += [f"{c['label']} ({_rs(c['amount'])})" for c in o["custom_items"]]
        if o.get("offer"):
            extras.append(f"Offer: {o['offer']['title']}")
        if extras:
            story += [Spacer(1, 4), _p(f"{o['vehicle']}: " + "; ".join(extras), small)]
    if state.get("notes"):
        story += [Spacer(1, 8), _p("Notes", bold), _p(state["notes"], normal)]

    # Footer: terms (basic), then footer text and signature block (advanced branding).
    story += [Spacer(1, 12)]
    if branding.get("terms"):
        story += [_p("Terms and conditions", bold), _p(branding["terms"], small), Spacer(1, 6)]
    else:
        story += [_p("Prices are as on the quotation date and subject to change by the manufacturer or authorities. "
                     "Registration, insurance and other charges are as applicable.", small), Spacer(1, 6)]
    if branding.get("show_signature"):
        signer = (presentation.get("legal_identity") or {}).get("legal_name") or presentation.get("showroom_name", "")
        story.append(KeepTogether([Spacer(1, 14), _p(f"For {signer}", normal), Spacer(1, 18),
                                   _p(branding.get("signature_label") or "Authorised signatory", small)]))
    if branding.get("footer_text"):
        story += [Spacer(1, 8), _p(branding["footer_text"], small)]
    doc.build(story)
    return buf.getvalue()
