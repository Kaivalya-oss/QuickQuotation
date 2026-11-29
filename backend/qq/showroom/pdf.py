"""The standard quotation PDF. Rendered from a frozen snapshot (never from live rows), with no network access."""
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ACCENT = colors.HexColor("#1f4e79")


def _rs(value: str) -> str:
    amount = float(value)
    whole, frac = f"{amount:.2f}".split(".")
    # Indian digit grouping: 12,34,567.89
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "Rs " + ",".join(groups + [tail]) + "." + frac if groups else f"Rs {tail}.{frac}"


def _p(text: str, style) -> Paragraph:
    return Paragraph(escape(text or ""), style)


def render_quotation(showroom: str, state: dict, customer: dict) -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"Quotation {state['quotation_number']}",
                            author=showroom, creator="QuickQuotation")
    styles = getSampleStyleSheet()
    h = ParagraphStyle("h", parent=styles["Title"], textColor=ACCENT, fontSize=18, spaceAfter=2)
    small = ParagraphStyle("s", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#444444"))
    normal = ParagraphStyle("n", parent=styles["Normal"], fontSize=9.5)
    bold = ParagraphStyle("b", parent=normal, fontName="Helvetica-Bold")
    story = [_p(showroom, h), _p("Vehicle quotation", small), Spacer(1, 6)]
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
    heads = [""] + [o["vehicle"] for o in options]
    rows = [("Ex-showroom price", "ex_showroom_price"), ("Insurance", "insurance_price"), ("RTO", "rto_price"),
            ("Other charges", "other_charges"), ("Accessories", "accessories_total"),
            ("Additional items", "custom_items_total"), ("On-road price", "on_road_price")]
    data = [[_p(x, bold) for x in heads]]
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
    width = 178 * mm
    first = 52 * mm
    table = Table(data, colWidths=[first] + [(width - first) / len(options)] * len(options), repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, ACCENT),
        ("LINEABOVE", (0, -1), (-1, -1), 0.8, ACCENT),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f3f6fa")),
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
    story += [Spacer(1, 14), _p("Prices are as on the quotation date and subject to change by the manufacturer or "
                                "authorities. Registration, insurance and other charges are as applicable.", small)]
    doc.build(story)
    return buf.getvalue()
