"""The DEALER quotation design: a dealer's printed quotation pad, filled in.

It is drawn the way a print shop sets such a form. One ink (the showroom's colour) prints the form: the letterhead,
the rules and the small captions. Black fills it in. Everything sits in one ruled frame whose parts share their
lines, and the columns run down to the total, so a short quotation still fills its page. No tints, shadows, rounded
corners or separate cards: please keep it that way.

Parts with nothing to show are left out. The PDF's standard fonts have no rupee sign, so that one character comes
from a small font of our own (fonts/, made from DejaVu Sans; see its licence there).
"""
import uuid
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from urllib.parse import quote as url_quote
from xml.sax.saxutils import escape

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Table, TableStyle

from qq.showroom.pdf import _DISCOUNTS, _image, _p, _rs, _saving, _valid

MARGIN = 9 * mm
WIDTH = A4[0] - 2 * MARGIN - 12  # the page frame keeps 6 points of padding on each side
HEIGHT = A4[1] - 2 * MARGIN - 12
BLACK = colors.HexColor("#111111")
WIDE_BANNER = 2.5  # wider than this for its height, a banner gets the full width; otherwise it sits beside the name
NOT_PAYABLE = ("DRAFT", "REJECTED", "EXPIRED", "CANCELLED")
HAIR, RULE, FRAME = 0.4, 0.8, 1.4  # line weights

for _name, _file in (("QQRupee", "rupee.ttf"), ("QQRupee-Bold", "rupee-bold.ttf")):
    pdfmetrics.registerFont(TTFont(_name, str(Path(__file__).parent / "fonts" / _file)))

_BASE = ParagraphStyle("base", fontName="Helvetica", fontSize=9.5, leading=12.5, textColor=BLACK)
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()


def _style(**changes) -> ParagraphStyle:
    return ParagraphStyle("d", parent=_BASE, **changes)


def _words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + (f"-{_ONES[n % 10]}" if n % 10 else "")
    for size, name in ((10_000_000, "crore"), (100_000, "lakh"), (1_000, "thousand"), (100, "hundred")):
        if n >= size:
            return f"{_words(n // size)} {name}" + (f" {_words(n % size)}" if n % size else "")
    raise AssertionError


def rupees_in_words(value: str) -> str:
    """97600.50 -> Rupees ninety-seven thousand six hundred and fifty paise only, the way cheques and bills say it."""
    amount = Decimal(value).quantize(Decimal("0.01"))
    whole = int(amount)
    paise = int((amount - whole) * 100)
    return f"Rupees {_words(whole)}" + (f" and {_words(paise)} paise" if paise else "") + " only"


def _figures(value) -> str:
    return _rs(str(value)).removeprefix("Rs ")


def _rupee(bold: bool = False) -> str:
    return f'<font name="QQRupee{"-Bold" if bold else ""}">\u20b9</font>'


def _ink(accent) -> colors.Color:
    """The showroom's colour as printing ink: a pale one is darkened until fine print in it can be read on white."""
    r, g, b = accent.red, accent.green, accent.blue
    while 0.299 * r + 0.587 * g + 0.114 * b > 0.42:
        r, g, b = r * 0.9, g * 0.9, b * 0.9
    return colors.Color(r, g, b)


class _Form:
    """The pieces of the form, all printed in the same ink."""

    def __init__(self, ink):
        self.ink = ink
        self.hex = "#" + ink.hexval()[2:]
        self.caption = _style(fontSize=7.5, leading=10, textColor=ink)
        self.heading = _style(fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=ink)

    def part(self, rows: list[list], widths: list[float], *rules, pad: float = 5, repeat: int = 0,
             heights: list | None = None) -> Table:
        """One full-width strip of the form. Strips touch, so neighbours share the line between them."""
        table = Table(rows, colWidths=widths, rowHeights=heights, repeatRows=repeat)
        table.setStyle(TableStyle([
            ("LINEBEFORE", (0, 0), (0, -1), FRAME, self.ink), ("LINEAFTER", (-1, 0), (-1, -1), FRAME, self.ink),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), pad),
            ("BOTTOMPADDING", (0, 0), (-1, -1), pad), *rules]))
        return table

    def filled(self, pairs: list[tuple[str, str | None]], caption_width: float, width: float) -> Table | None:
        """Printed captions with the details written on dotted lines beside them."""
        rows = [[_p(label, self.caption), _p(" ".join(value.split()), _style())] for label, value in pairs if value]
        if not rows:
            return None
        table = Table(rows, colWidths=[caption_width, width - caption_width])
        table.setStyle(TableStyle([
            ("LINEBELOW", (1, 0), (1, -1), HAIR, self.ink, "round", (0.3, 2)), ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("LEFTPADDING", (1, 0), (1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 1.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
        return table


def _letterhead(form: _Form, presentation: dict, branding: dict, status: str, tenant_id: uuid.UUID) -> list:
    """GSTIN, the word Quotation and the phone number along the top, then the name, as on a dealer's bill book."""
    identity = presentation.get("legal_identity") or {}
    name = presentation.get("showroom_name", "")
    small = dict(fontSize=8.5, leading=11)
    top = (("LINEABOVE", (0, 0), (-1, 0), FRAME, form.ink),)
    word = "QUOTATION (DRAFT - not issued)" if status == "DRAFT" else "QUOTATION"
    third = WIDTH / 3
    parts = [form.part([[
        _p(f"GSTIN: {identity['gstin']}" if identity.get("gstin") else "", _style(**small)),
        _p(word, _style(fontName="Helvetica-Bold", alignment=1, textColor=form.ink, **small)),
        _p(f"Phone: {branding['contact_phone']}" if branding.get("contact_phone") else "",
           _style(alignment=2, **small))]], [third] * 3, *top, pad=4)]

    banner = presentation.get("banner")
    wide = bool(banner) and banner["width"] >= WIDE_BANNER * banner["height"]
    photo = _image(banner, tenant_id, WIDTH - 2 * FRAME, 46 * mm) if wide else _image(banner, tenant_id, 58 * mm, 36 * mm)
    if wide and photo:
        parts.append(form.part([[photo]], [WIDTH], ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), pad=0))
        photo = None
        size = 20 if len(name) <= 36 else 14
    else:
        size = 32 if len(name) <= 18 else 25 if len(name) <= 28 else 18
    if photo and size > 25:
        size = 26
    lines = [_p(name, _style(fontName="Times-Bold", fontSize=size, leading=size * 1.12, alignment=1,
                             textColor=form.ink, spaceAfter=3))]
    legal = identity.get("legal_name")
    if legal and legal.casefold() != name.casefold():
        lines.append(_p(legal, _style(fontName="Helvetica-Bold", alignment=1, **small)))
    place = f"{identity.get('state') or ''} {identity.get('pincode') or ''}".strip()
    address = ", ".join(x for x in (identity.get("address_line1"), identity.get("address_line2"), identity.get("city"),
                                    place) if x)
    lines += [_p(x, _style(alignment=1, **small)) for x in (address, branding.get("contact_email")) if x]
    logo = _image(presentation.get("logo"), tenant_id, 34 * mm, 22 * mm)
    left, right = ([photo, 64 * mm] if photo else [logo, 40 * mm] if logo else [None, 0]), (
        [logo, 38 * mm] if photo and logo else ["", 40 * mm] if logo else [None, 0])  # the name stays centred
    cells = [x for x in (left, [lines, WIDTH - left[1] - right[1]], right) if x[0] is not None]
    parts.append(form.part([[c for c, _ in cells]], [w for _, w in cells], ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("LINEBELOW", (0, 0), (-1, -1), FRAME, form.ink),
                           ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)))
    return parts


def _parties(form: _Form, state: dict, customer: dict) -> Table:
    address = " ".join((customer.get("address") or "").split())
    address = address[:177] + "..." if len(address) > 180 else address
    left = WIDTH * 0.56
    to = [_p("To", form.caption), _p(customer.get("name") or "", _style(fontName="Helvetica-Bold", fontSize=11,
                                                                      leading=14))]
    to += [_p(x, _style()) for x in (address, f"Phone {customer['phone']}" if customer.get("phone") else "") if x]
    details = form.filled([("Quotation no.", state["quotation_number"]), ("Date", date.today().strftime("%d %b %Y")),
                           ("Valid until", _valid(state)), ("Payment", state["payment_mode"].title()),
                           ("Salesperson", customer.get("salesperson"))], 21 * mm, WIDTH - left - 14)
    return form.part([[to, details]], [left, WIDTH - left], ("LINEAFTER", (0, 0), (0, -1), HAIR, form.ink),
                     ("LINEBELOW", (0, 0), (-1, -1), RULE, form.ink))


def _sections(options: list[dict]) -> list[tuple[str, list[tuple[str, list, bool]]]]:
    """The price in three parts: (subtotal label, [(label, a value per option or None, is a discount)])."""
    one = options[0]["vehicle"] if len(options) == 1 else None
    bike = [(f"{one}, ex-showroom price" if one else "Ex-showroom price", [o["ex_showroom_price"] for o in options],
             False)]
    for label, getter in _DISCOUNTS:
        values = [getter(o) if float(getter(o)) else None for o in options]
        if any(values):
            titles = {o["offer"]["title"] for o in options if label == "Offer" and o.get("offer")}
            bike.append((f"{label}: {titles.pop()}" if len(titles) == 1 else label, values, True))
    fees = [("RTO registration", [o["rto_price"] for o in options], False),
            ("Insurance", [o["insurance_price"] for o in options], False)]
    other = any(float(o["other_charges"]) for o in options)
    if other:
        fees.append(("Other charges", [o["other_charges"] for o in options], False))
    extras: dict[str, list] = {}
    for i, o in enumerate(options):
        for name, amount in [(a["name"], a["price"]) for a in o["accessories"]] + \
                            [(c["label"], c["amount"]) for c in o["custom_items"]]:
            values = extras.setdefault(name, [None] * len(options))
            values[i] = str(Decimal(values[i] or 0) + Decimal(amount))
    return [("Bike price", bike), ("RTO, insurance and other charges" if other else "RTO and insurance", fees),
            ("Accessories and extras", [(name, values, False) for name, values in extras.items()])]


def _prices(form: _Form, options: list[dict], spare: float = 0, tight: bool = False) -> Table:
    """The ruled columns. Lines run down, not across, and `spare` carries them on to the total on a short quotation."""
    n = len(options)
    normal, right = _style(), _style(alignment=2)
    label_style, label_right = _style(fontSize=8.5, leading=11, alignment=2), _style(fontName="Helvetica-Bold", alignment=2)
    head = form.heading
    head_right = ParagraphStyle("hr", parent=head, alignment=2)
    amount = f"Amount ({_rupee(bold=True)})"
    rows = [[_p("No.", head), _p("Particulars", head)]
            + ([Paragraph(amount, head_right)] if n == 1
               else [Paragraph(f"{escape(o['vehicle'])}<br/>{amount}", head_right) for o in options])]
    rules, number = [], 0
    for label, items in _sections(options):
        for text, values, discount in items:
            number += 1
            rows.append([_p(str(number), normal), _p(f"Less: {text}" if discount else text, normal)]
                        + [_p("-" if v is None else ("- " if discount else "") + _figures(v), right) for v in values])
        if len(items) > 1:
            totals = [sum((-1 if d else 1) * Decimal(values[i] or 0) for _, values, d in items) for i in range(n)]
            rows.append(["", _p(label, label_style)] + [_p(_figures(t), label_right) for t in totals])
            last = len(rows) - 1
            rules += [("LINEABOVE", (2, last), (-1, last), HAIR, form.ink), ("BOTTOMPADDING", (0, last), (-1, last), 4 if tight else 9)]
    heights = [None] * len(rows)
    if spare > 0:
        rows.append([""] * (n + 2))
        heights.append(spare)
    width = 36 * mm if n == 1 else 40 * mm
    return form.part(rows, [11 * mm, WIDTH - 11 * mm - width * n] + [width] * n,
                     ("LINEBELOW", (0, 0), (-1, 0), RULE, form.ink), ("LINEAFTER", (0, 0), (-2, -1), HAIR, form.ink),
                     ("LINEBELOW", (0, "splitlast"), (-1, "splitlast"), FRAME, form.ink),
                     ("LINEABOVE", (0, "splitfirst"), (-1, "splitfirst"), FRAME, form.ink),
                     *rules, pad=1.5 if tight else 3, repeat=1, heights=heights)


def _total(form: _Form, options: list[dict]) -> Table:
    n = len(options)
    width = 36 * mm if n == 1 else 40 * mm
    words = []
    for o in options:
        text = rupees_in_words(o["final_price"])
        words.append(_p(text if n == 1 else f"{o['vehicle']}: {text}", _style(fontName="Times-Italic", fontSize=10.5,
                                                                         leading=13)))
        if _saving(o):
            words.append(Paragraph(f"You save {_rupee()} {_figures(_saving(o))}", _style(fontSize=8.5, leading=12)))
    big = _style(fontName="Helvetica-Bold", fontSize=14 if n == 1 else 12.5, leading=17, alignment=2)
    label = _p("Final price", ParagraphStyle("fp", parent=form.heading, fontSize=10, alignment=2))
    return form.part([[words, label] + [_p(_figures(o["final_price"]), big) for o in options]],
                     [WIDTH - 25 * mm - width * n, 25 * mm] + [width] * n,
                     ("LINEABOVE", (0, 0), (-1, 0), RULE, form.ink), ("LINEBEFORE", (2, 0), (-1, 0), HAIR, form.ink),
                     ("LINEBELOW", (0, 0), (-1, 0), RULE, form.ink, "butt", None, None, 2, 1.6),
                     ("VALIGN", (0, 0), (-1, -1), "MIDDLE"))


def _lines_part(form: _Form, title: str, lines: list[Paragraph]) -> Table:
    """A full-width strip with one row per line, so long text can carry on over the page."""
    return form.part([[_p(title, form.heading)], *[[x] for x in lines]], [WIDTH],
                     ("BOTTOMPADDING", (0, -1), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, 0), 5),
                     ("LINEBELOW", (0, "splitlast"), (-1, "splitlast"), FRAME, form.ink),
                     ("LINEABOVE", (0, "splitfirst"), (-1, "splitfirst"), FRAME, form.ink),
                     ("LINEBELOW", (0, -1), (-1, -1), RULE, form.ink), pad=1)


def upi_link(payment: dict, showroom: str, number: str, highest: Decimal) -> tuple[str, str | None]:
    """What the QR code holds, and the amount in it. The customer's own UPI app shows who they are paying. The
    booking amount is left out when it is more than the whole price."""
    amount = payment.get("booking_amount")
    if amount is not None and Decimal(amount) > highest:
        amount = None
    parts = [("pa", payment["upi_id"]), ("pn", payment.get("bank_account_name") or showroom)]
    parts += [("am", f"{Decimal(amount):.2f}")] if amount is not None else []
    parts += [("cu", "INR"), ("tn", f"Booking {number}")]
    return "upi://pay?" + "&".join(f"{k}={url_quote(v, safe='@')}" for k, v in parts), amount


def _payment(form: _Form, payment: dict, state: dict, showroom: str, width: float) -> list | None:
    if not (payment.get("upi_id") or payment.get("bank_account_number")) or state["status"] in NOT_PAYABLE:
        return None
    booking = payment.get("booking_amount")
    upi = bool(payment.get("upi_id"))
    details = form.filled([("Bank", payment.get("bank_name")), ("A/c name", payment.get("bank_account_name")),
                           ("A/c no.", payment.get("bank_account_number")), ("IFSC", payment.get("bank_ifsc")),
                           ("UPI", payment.get("upi_id"))], 14 * mm, width - (31 * mm if upi else 0))
    title = _p("To book, pay to" if booking else "Payment details", form.heading)
    if not upi:
        return [title, details] + ([Paragraph(f"Booking amount {_rupee(bold=True)} {_figures(booking)}",
                                             _style(fontName="Helvetica-Bold", spaceBefore=4))] if booking else [])
    link, amount = upi_link(payment, showroom, state["quotation_number"],
                            min(Decimal(o["final_price"]) for o in state["options"]))
    side = 26 * mm
    drawing = Drawing(side, side)
    drawing.add(QrCodeWidget(link, barLevel="M", barWidth=side, barHeight=side, barBorder=1))
    scan = Paragraph(f"Scan to pay<br/>{_rupee(bold=True)} {_figures(amount)}" if amount else "Scan to pay",
                     _style(fontName="Helvetica-Bold", fontSize=8, leading=10, alignment=1))
    table = Table([[[title, details], [drawing, scan]]], colWidths=[width - 28 * mm, 28 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "CENTER"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (0, 0), 3 * mm),
                               ("RIGHTPADDING", (1, 0), (1, 0), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return [table]


def _terms(branding: dict) -> list[Paragraph]:
    text = branding.get("terms") or ("Prices are as on the quotation date and subject to change by the manufacturer or "
                                     "authorities. Registration, insurance and other charges are as applicable.")
    return [_p(line, _style(fontSize=8, leading=10.5)) for line in text.splitlines() if line.strip()]


def _closing(form: _Form, presentation: dict, branding: dict, showroom: str) -> list:
    """Signature spaces, with room for a rubber stamp, and one line under the form."""
    signer = (presentation.get("legal_identity") or {}).get("legal_name") or showroom
    below = _style(fontSize=8, leading=10, textColor=form.ink)
    below_right = ParagraphStyle("br", parent=below, alignment=2)
    signatures = form.part([["", _p(f"For {signer}", _style(fontName="Helvetica-Bold", alignment=2))],
                            [_p("Customer's signature", below),
                             _p(branding.get("signature_label") or "Authorised signatory", below_right)]],
                           [WIDTH * 0.45, WIDTH * 0.55], ("LINEBELOW", (0, -1), (-1, -1), FRAME, form.ink),
                           ("LINEABOVE", (0, 0), (-1, 0), RULE, form.ink), ("VALIGN", (0, 1), (-1, 1), "BOTTOM"), heights=[22, 44])
    social = " \u00a0 \u00a0 ".join(f"{label}: {value}" for label, value in (("Instagram", branding.get("social_instagram")),
                                                               ("Facebook", branding.get("social_facebook"))) if value)
    text = " ".join((branding.get("footer_text") or f"Thank you for choosing {showroom}").split())
    cells, widths = [_p(text, _style(fontSize=8, leading=10))], [WIDTH]
    if social:
        cells, widths = cells + [_p(social, _style(fontSize=8, leading=10, alignment=2))], [WIDTH / 2] * 2
    last = Table([cells], colWidths=widths)
    last.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 1), ("RIGHTPADDING", (0, 0), (-1, -1), 1),
                              ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return [signatures, last]


def render_dealer(state: dict, customer: dict, presentation: dict, tenant_id: uuid.UUID) -> bytes:
    branding = presentation.get("branding") or {}
    form = _Form(_ink(colors.HexColor(branding.get("accent_color") or "#b3202a")))
    showroom = presentation.get("showroom_name", "")
    options = state["options"]
    top = [*_letterhead(form, presentation, branding, state["status"], tenant_id), _parties(form, state, customer)]
    after = [_total(form, options)]
    if state.get("notes"):
        after.append(_lines_part(form, "Notes", [_p(x, _style()) for x in state["notes"].splitlines() if x.strip()]))

    half = WIDTH / 2
    terms = _terms(branding)
    payment = _payment(form, presentation.get("payment") or {}, state, showroom, half - 14)
    title = _p("Terms and conditions", form.heading)
    beside = payment is not None and sum(t.wrap(half - 14, 1000)[1] for t in terms) <= 60 * mm
    if payment:
        cells = [[title, *terms], payment] if beside else [payment]
        after.append(form.part([cells], [WIDTH / len(cells)] * len(cells), ("LINEBELOW", (0, 0), (-1, -1), RULE, form.ink),
                               ("LINEBEFORE", (1, 0), (-1, -1), HAIR, form.ink)))
    if not beside:  # long terms get the full width, where they can carry on over the page
        after.append(_lines_part(form, "Terms and conditions", terms))
    closing = _closing(form, presentation, branding, showroom)

    def spare(tight: bool) -> float:
        parts = [*top, _prices(form, options, tight=tight), *after, *closing]
        return HEIGHT - 2 - sum(x.wrap(WIDTH, HEIGHT)[1] for x in parts)

    tight = spare(False) < 0  # set closer together when that keeps the signatures on the first page
    story = [*top, _prices(form, options, max(0, spare(tight)), tight), *after, KeepTogether(closing)]
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=MARGIN,
                      title=f"Quotation {state['quotation_number']}", author=showroom,
                      creator="QuickQuotation").build(story)
    return buf.getvalue()
