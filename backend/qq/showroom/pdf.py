"""The quotation PDF. Rendered from a frozen snapshot and a frozen presentation (branding, logo reference and
verified legal identity), never from live rows, and with no network access.

Presets (PROVISIONAL, see qq/showroom/branding.py): STANDARD (accent-coloured title), BOLD (title on a solid
accent band), MINIMAL (dark text, light rules), PRICE_FIRST (the final price in a large box at the top, then how
it adds up), PHONE (a narrow page that reads well on a phone, for quotations sent over WhatsApp) and DEALER (a full
form with a banner, boxes, payment details and signatures; see pdf_dealer.py).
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


def _image(logo: dict | None, tenant_id: uuid.UUID, max_width: float, height: float) -> Image | None:
    """A stored logo or banner, as large as fits the given width and height."""
    if not logo:
        return None
    from qq.storage import object_store

    try:
        data = object_store().get(logo["key"], tenant_id)
    except OSError:
        log.warning("Image file missing; rendering without it")
        return None
    if hashlib.sha256(data).hexdigest() != logo["sha256"]:
        log.warning("Image failed its integrity check; rendering without it")
        return None
    width = min(height * logo["width"] / max(logo["height"], 1), max_width)
    return Image(BytesIO(data), width=width, height=width * logo["height"] / max(logo["width"], 1))


def _logo(presentation: dict, tenant_id: uuid.UUID, max_width: float = 60 * mm) -> Image | None:
    return _image(presentation.get("logo"), tenant_id, max_width, 18 * mm)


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
    if preset == "DEALER":
        from qq.showroom.pdf_dealer import render_dealer
        return render_dealer(state, customer, presentation, tenant_id)
    if preset in ("PRICE_FIRST", "PHONE"):
        render = _price_first if preset == "PRICE_FIRST" else _phone
        return render(state, customer, presentation, tenant_id, branding, accent)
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

    story += _footer(branding, presentation, normal, small)
    doc.build(story)
    return buf.getvalue()


def _footer(branding: dict, presentation: dict, normal, small) -> list:
    """Terms (basic), then the signature block and footer text (advanced branding)."""
    bold = ParagraphStyle("fb", parent=normal, fontName="Helvetica-Bold")
    story = [Spacer(1, 12)]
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
    return story


_DISCOUNTS = (("Offer", lambda o: o["offer_discount"]),
              ("Government discount", lambda o: o["government_discount"]["amount"]),
              ("Company discount", lambda o: o["company_discount"]["amount"]))


def _lines(options: list[dict]) -> list[tuple[str, list[str], bool]]:
    """How the price adds up, one value per option: (label, values, is a discount). Rows that are zero for every
    option are left out, except the three that every quotation has."""
    out = []
    for label, key in (("Ex-showroom price", "ex_showroom_price"), ("Insurance", "insurance_price"),
                       ("RTO", "rto_price"), ("Other charges", "other_charges"), ("Accessories", "accessories_total"),
                       ("Additional items", "custom_items_total")):
        if key in ("ex_showroom_price", "insurance_price", "rto_price") or any(float(o[key]) for o in options):
            out.append((label, [_rs(o[key]) for o in options], False))
    for label, getter in _DISCOUNTS:
        if any(float(getter(o)) for o in options):
            out.append((label, ["- " + _rs(getter(o)) if float(getter(o)) else "-" for o in options], True))
    return out


def _saving(option: dict) -> float:
    return sum(float(getter(option)) for _, getter in _DISCOUNTS)


def _extras(option: dict) -> list[str]:
    extras = [f"{a['name']} ({_rs(a['price'])})" for a in option["accessories"]]
    extras += [f"{c['label']} ({_rs(c['amount'])})" for c in option["custom_items"]]
    if option.get("offer"):
        extras.append(f"Offer: {option['offer']['title']}")
    return extras


def _valid(state: dict) -> str | None:
    return date.fromisoformat(state["valid_until"]).strftime("%d %b %Y") if state.get("valid_until") else None


def _tint(accent, alpha: float = 0.12):
    return colors.Color(accent.red, accent.green, accent.blue, alpha=alpha)


def _dark(accent, factor: float = 0.6):
    return colors.Color(accent.red * factor, accent.green * factor, accent.blue * factor)


def _price_first(state: dict, customer: dict, presentation: dict, tenant_id: uuid.UUID, branding: dict,
                 accent) -> bytes:
    """The final price in a large box first, so it's the first thing the customer sees, then how it adds up."""
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"Quotation {state['quotation_number']}",
                            author=presentation.get("showroom_name", ""), creator="QuickQuotation")
    base = getSampleStyleSheet()["Normal"]
    normal = ParagraphStyle("n", parent=base, fontSize=9.5)
    small = ParagraphStyle("s", parent=base, fontSize=8.5, textColor=colors.HexColor("#444444"))
    bold = ParagraphStyle("b", parent=normal, fontName="Helvetica-Bold")
    name = ParagraphStyle("t", parent=bold, fontSize=15, leading=18)
    right = ParagraphStyle("r", parent=small, alignment=2)
    dark = _dark(accent)
    centre = dict(alignment=1, textColor=dark)
    box_label = ParagraphStyle("bl", parent=normal, **centre)
    box_price = ParagraphStyle("bp", parent=bold, fontSize=24, leading=30, **centre)
    box_note = ParagraphStyle("bn", parent=small, **centre)

    details = [_p(presentation.get("showroom_name", ""), name)]
    details += [_p(line, small) for line in _identity_lines(presentation.get("legal_identity"))]
    contact = " | ".join(x for x in (branding.get("contact_phone"), branding.get("contact_email")) if x)
    if contact:
        details.append(_p(contact, small))
    number = [_p("Quotation", right), _p(state["quotation_number"], ParagraphStyle("rn", parent=bold, alignment=2)),
              _p(date.today().strftime("%d %b %Y"), right)]
    logo = _logo(presentation, tenant_id, 50 * mm)
    cells, widths = ([logo, details, number], [54 * mm, WIDTH - 94 * mm, 40 * mm]) if logo else \
        ([details, number], [WIDTH - 40 * mm, 40 * mm])
    header = Table([cells], colWidths=widths)
    header.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 1.2, accent),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story = [header, Spacer(1, 8)]
    if state["status"] == "DRAFT":
        story += [_p("DRAFT - not an issued quotation", ParagraphStyle("d", parent=bold, textColor=colors.red)),
                  Spacer(1, 4)]
    who = " | ".join(x for x in (customer.get("name"), customer.get("phone")) if x)
    story += [_p(f"Prepared for {who}" if who else "Your quotation", normal), Spacer(1, 6)]

    options = state["options"]
    gap = 4 * mm
    box_width = (WIDTH - gap * (len(options) - 1)) / len(options)
    valid = _valid(state)
    boxes = []
    for o in options:
        notes = []
        if _saving(o):
            notes.append(f"You save {_rs(str(_saving(o)))}")
        if valid:
            notes.append(f"Valid until {valid}")
        inner = Table([[_p(o["vehicle"], box_label)], [_p("Final price", box_note)],
                       [_p(_rs(o["final_price"]), box_price)], [_p(" | ".join(notes), box_note)]],
                      colWidths=[box_width])
        inner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), _tint(accent)),
                                   ("ROUNDEDCORNERS", [8, 8, 8, 8]), ("TOPPADDING", (0, 0), (-1, 0), 10),
                                   ("BOTTOMPADDING", (0, -1), (-1, -1), 10), ("TOPPADDING", (0, 1), (-1, -1), 1),
                                   ("BOTTOMPADDING", (0, 0), (-1, -2), 1)]))
        boxes.append(inner)
    row, widths = [], []
    for i, box in enumerate(boxes):
        if i:
            row.append("")
            widths.append(gap)
        row.append(box)
        widths.append(box_width)
    outer = Table([row], colWidths=widths)
    outer.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [outer, Spacer(1, 12), _p("How it adds up", bold), Spacer(1, 4)]

    saving_style = ParagraphStyle("sv", parent=normal, textColor=dark)
    data = [[_p("", bold)] + [_p(o["vehicle"], bold) for o in options]] if len(options) > 1 else []
    for label, values, discount in _lines(options):
        style = saving_style if discount else normal
        data.append([_p(label, style)] + [_p(v, style) for v in values])
    data.append([_p("Final price", bold)] + [_p(_rs(o["final_price"]), bold) for o in options])
    first = 60 * mm
    table = Table(data, colWidths=[first] + [(WIDTH - first) / len(options)] * len(options), repeatRows=0)
    table.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -2), 0.25, colors.HexColor("#d0d7de")),
                               ("LINEABOVE", (0, -1), (-1, -1), 0.8, accent),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story.append(table)
    for o in options:
        if _extras(o):
            story += [Spacer(1, 4), _p(f"{o['vehicle']}: " + "; ".join(_extras(o)), small)]
    story += [Spacer(1, 8), _p(f"Payment: {state['payment_mode'].title()}", small)]
    if branding.get("contact_phone"):
        story.append(_p(f"To book, call {branding['contact_phone']}", bold))
    if state.get("notes"):
        story += [Spacer(1, 8), _p("Notes", bold), _p(state["notes"], normal)]
    story += _footer(branding, presentation, normal, small)
    doc.build(story)
    return buf.getvalue()


PHONE_PAGE = (105 * mm, 228 * mm)
PHONE_WIDTH = 91 * mm - 12  # the page frame keeps 6 points of padding on each side


def _phone(state: dict, customer: dict, presentation: dict, tenant_id: uuid.UUID, branding: dict,
           accent) -> bytes:
    """A narrow page, about the shape of a phone screen, with large text, so it reads without zooming."""
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=PHONE_PAGE, leftMargin=7 * mm, rightMargin=7 * mm, topMargin=7 * mm,
                            bottomMargin=7 * mm, title=f"Quotation {state['quotation_number']}",
                            author=presentation.get("showroom_name", ""), creator="QuickQuotation")
    base = getSampleStyleSheet()["Normal"]
    normal = ParagraphStyle("n", parent=base, fontSize=10, leading=13)
    small = ParagraphStyle("s", parent=base, fontSize=8.5, leading=11, textColor=colors.HexColor("#444444"))
    bold = ParagraphStyle("b", parent=normal, fontName="Helvetica-Bold")
    centre_small = ParagraphStyle("cs", parent=small, alignment=1)
    band_name = ParagraphStyle("bn", parent=bold, fontSize=14, leading=17, alignment=1, textColor=colors.white)
    band_line = ParagraphStyle("bl", parent=normal, fontSize=9, alignment=1, textColor=colors.white)
    vehicle = ParagraphStyle("v", parent=bold, fontSize=12, leading=15)
    dark = _dark(accent)
    final_label = ParagraphStyle("fl", parent=normal, alignment=1, textColor=dark)
    final_price = ParagraphStyle("fp", parent=bold, fontSize=18, leading=23, alignment=1, textColor=dark)
    amount = ParagraphStyle("a", parent=normal, alignment=2)
    saving = ParagraphStyle("sv", parent=normal, textColor=dark)
    saving_amount = ParagraphStyle("sva", parent=amount, textColor=dark)

    story = []
    logo = _logo(presentation, tenant_id, 45 * mm)
    if logo:
        logo.hAlign = "CENTER"
        story += [logo, Spacer(1, 4)]
    band = Table([[_p(presentation.get("showroom_name", ""), band_name)],
                  [_p(f"Quotation {state['quotation_number']} | {date.today().strftime('%d %b %Y')}", band_line)]],
                 colWidths=[PHONE_WIDTH])
    band.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), accent), ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                              ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, -1), (-1, -1), 8)]))
    story += [band, Spacer(1, 8)]
    if state["status"] == "DRAFT":
        story += [_p("DRAFT - not an issued quotation", ParagraphStyle("d", parent=bold, textColor=colors.red)),
                  Spacer(1, 4)]
    first_name = (customer.get("name") or "").split(" ")[0]
    story.append(_p(f"Hello {first_name}, here is your price." if first_name else "Here is your price.", normal))

    lines = _lines(state["options"])
    for i, o in enumerate(state["options"]):
        story += [Spacer(1, 8), _p(o["vehicle"], vehicle), Spacer(1, 3)]
        rows = []
        for label, values, discount in lines:
            if values[i] == "-":
                continue
            rows.append([_p(label, saving if discount else normal), _p(values[i], saving_amount if discount else amount)])
        t = Table(rows, colWidths=[PHONE_WIDTH * 0.55, PHONE_WIDTH * 0.45])
        t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d7de"))]))
        box_rows = [[_p("Final price", final_label)], [_p(_rs(o["final_price"]), final_price)]]
        if _saving(o):
            box_rows.append([_p(f"You save {_rs(str(_saving(o)))}", final_label)])
        box = Table(box_rows, colWidths=[PHONE_WIDTH])
        box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), _tint(accent)), ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                                 ("TOPPADDING", (0, 0), (-1, 0), 6), ("BOTTOMPADDING", (0, -1), (-1, -1), 6),
                                 ("TOPPADDING", (0, 1), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -2), 0)]))
        block = [t, Spacer(1, 6), box]
        if _extras(o):
            block += [Spacer(1, 3), _p("; ".join(_extras(o)), small)]
        story.append(KeepTogether(block))

    valid = _valid(state)
    story += [Spacer(1, 10), _p(" | ".join(x for x in (f"Valid until {valid}" if valid else None,
                                                    f"Payment: {state['payment_mode'].title()}") if x), centre_small)]
    contact = " | ".join(x for x in (branding.get("contact_phone"), branding.get("contact_email")) if x)
    if contact:
        story.append(_p(contact, ParagraphStyle("c", parent=bold, alignment=1)))
    identity = _identity_lines(presentation.get("legal_identity"))
    if identity:
        story += [Spacer(1, 6)] + [_p(line, centre_small) for line in identity]
    if state.get("notes"):
        story += [Spacer(1, 8), _p("Notes", bold), _p(state["notes"], normal)]
    story += _footer(branding, presentation, normal, small)
    doc.build(story)
    return buf.getvalue()
