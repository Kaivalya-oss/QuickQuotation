"""PDF branding: settings by role and plan, what the PDF shows, logo safety, preview, and that stored PDFs and
their snapshots keep the branding they were made with."""
import io
import re
import zlib

from PIL import Image

from tests.conftest import H, admin_token
from tests.test_leads import team
from tests.test_legal_identity import IDENTITY
from tests.test_onboarding import A
from tests.test_quotations import B, quote, runtime_conn
from tests.test_team_and_plans import assign, plan

P = "/api/v1/showroom/pdf-settings"
BASIC = {"preset": "BOLD", "display_name": "Velo Motors Pune", "accent_color": "#0A7A3E",
         "contact_phone": "+91 20 1234 5678", "contact_email": "sales@velo.example.com",
         "terms": "Booking amount is non-refundable after 7 days."}


def pdf_text(data: bytes) -> str:
    """All text in a ReportLab PDF. Its content streams are ASCII85- then Flate-encoded."""
    import base64

    chunks = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\n?endstream", data, re.S):  # ReportLab writes "~>endstream"
        raw = m.group(1).strip()
        try:
            if raw.endswith(b"~>"):  # ReportLab ends the ASCII85 data with ~> but doesn't open it with <~
                raw = base64.a85decode(raw[:-2].removeprefix(b"<~"))
            raw = zlib.decompress(raw)
        except (ValueError, zlib.error):
            continue
        chunks.append(raw.decode("latin-1"))
    return " ".join("".join(re.findall(r"\((.*?)(?<!\\)\)", c)) for c in chunks)


def png(width=300, height=120, colour=(10, 120, 60)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(out, format="PNG")
    return out.getvalue()


async def issued_pdf(showroom, s) -> tuple[dict, bytes]:
    q = await quote(showroom, s.owner, s)
    await showroom.put(f"{B}/quotations/{q['id']}/status", headers=H(s.owner), json={"status": "ISSUED"})
    return q, (await showroom.get(f"{B}/quotations/{q['id']}/pdf", headers=H(s.owner))).content


async def test_settings_roles_and_what_the_pdf_shows(admin, showroom):
    s = await team(admin, showroom)
    first_q, before = await issued_pdf(showroom, s)
    await admin.put(f"{A}/showrooms/{s.tenant['id']}/legal-identity", headers=H(s.tok), json=IDENTITY)
    assert (await showroom.get(P, headers=H(s.sp1["tok"]))).status_code == 403
    assert (await showroom.put(P, headers=H(s.sp1["tok"]), json=BASIC)).status_code == 403
    r = await showroom.put(P, headers=H(s.head["tok"]), json=BASIC)       # Heads of Sales manage templates too
    assert r.status_code == 200 and r.json()["data"]["accent_color"] == "#0a7a3e"

    _, after = await issued_pdf(showroom, s)
    text = pdf_text(after)
    for expected in ("Velo Motors Pune", "Velo Motors Private Limited", "GSTIN: 27AAPFU0939F1ZV", "Pune",
                     "sales@velo.example.com", "Booking amount is non-refundable"):
        assert expected in text, expected
    # The PDF stored before the change is untouched; settings apply only to PDFs generated afterwards.
    old = await showroom.get(f"{B}/quotations/{first_q['id']}/pdf", headers=H(s.owner))
    assert old.content == before and "Velo Motors Pune" not in pdf_text(old.content)


async def test_advanced_options_follow_the_plan(admin, showroom):
    s = await team(admin, showroom)
    advanced = {**BASIC, "footer_text": "Registered dealer since 1998", "show_signature": True,
                "signature_label": "Sales manager"}
    r = await showroom.put(P, headers=H(s.owner), json=advanced)
    assert r.status_code == 403 and r.json()["error"]["code"] == "PLAN_FEATURE_NOT_INCLUDED"
    assert set(r.json()["error"]["details"]["fields"]) == {"footer_text", "show_signature", "signature_label"}
    code = await plan(admin, s.tok, {"pdf.advanced_branding": True})
    await assign(admin, s.tok, s.tenant["id"], code)
    assert (await showroom.put(P, headers=H(s.owner), json=advanced)).status_code == 200
    _, pdf = await issued_pdf(showroom, s)
    assert "Sales manager" in pdf_text(pdf) and "Registered dealer since 1998" in pdf_text(pdf)
    # After a downgrade the advanced options are kept but no longer applied.
    await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {}))
    info = (await showroom.get(P, headers=H(s.owner))).json()["data"]
    assert info["advanced_branding_included"] is False and "footer_text" in info["not_applied"]
    _, pdf = await issued_pdf(showroom, s)
    assert "Sales manager" not in pdf_text(pdf) and "Velo Motors Pune" in pdf_text(pdf)


async def test_logo_upload_is_validated_and_reencoded(admin, showroom):
    s = await team(admin, showroom)
    up = lambda data, name="logo.png", mime="image/png": showroom.post(  # noqa: E731
        f"{P}/logo", headers=H(s.owner), files={"file": (name, data, mime)})
    # Trailing bytes after a valid PNG (a polyglot trick) are dropped by re-encoding.
    r = await up(png() + b"<script>alert(1)</script>")
    assert r.status_code == 201, r.text
    logo_id = r.json()["data"]["logo_id"]
    stored = (await showroom.get(f"{P}/logo/{logo_id}", headers=H(s.owner)))
    assert stored.headers["content-type"] == "image/png" and b"<script>" not in stored.content
    assert Image.open(io.BytesIO(stored.content)).format == "PNG"
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, format="GIF")
    for data in (b"not an image", gif.getvalue(), png(5000, 10), b"\x89PNG" + b"0" * 1_000_001):
        assert (await up(data)).status_code == 422
    assert (await showroom.post(f"{P}/logo", headers=H(s.sp1["tok"]),
                                files={"file": ("l.png", png(), "image/png")})).status_code == 403
    # Selecting it puts an image in the next PDF.
    assert (await showroom.put(P, headers=H(s.owner), json={**BASIC, "logo_file_id": logo_id})).status_code == 200
    _, pdf = await issued_pdf(showroom, s)
    assert b"/Subtype /Image" in pdf
    # Restoring a preset keeps the logo.
    r = await showroom.post(f"{P}/restore-default", headers=H(s.owner), json={"preset": "MINIMAL"})
    assert r.json()["data"]["logo_file_id"] == logo_id and r.json()["data"]["display_name"] is None
    assert r.json()["data"]["accent_color"] == "#333333"


async def test_preview_saves_nothing_and_reports_what_it_left_out(admin, showroom):
    s = await team(admin, showroom)
    r = await showroom.post(f"{P}/preview", headers=H(s.owner),
                            json={"settings": {**BASIC, "footer_text": "Advanced only"}, "kind": "comparison"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["x-preview-not-applied"] == "footer_text"
    text = pdf_text(r.content)
    assert "Velo Motors Pune" in text and "Advanced only" not in text and "Deluxe" in text
    assert (await showroom.get(P, headers=H(s.owner))).json()["data"]["settings"]["display_name"] is None


async def test_document_snapshot_freezes_the_presentation(admin, showroom):
    s = await team(admin, showroom)
    await showroom.put(P, headers=H(s.owner), json=BASIC)
    q, _ = await issued_pdf(showroom, s)
    await showroom.put(P, headers=H(s.owner), json={**BASIC, "display_name": "Renamed Later"})
    conn = await runtime_conn(s)
    try:
        frozen = await conn.fetchval(
            "SELECT commercial_snapshot->'presentation'->>'showroom_name' FROM quotation_state_snapshots "
            "WHERE quotation_id = $1 AND trigger_event = 'DOCUMENT'", __import__("uuid").UUID(q["id"]))
    finally:
        await conn.close()
    assert frozen == "Velo Motors Pune"


async def test_logos_and_settings_are_per_showroom(admin, showroom):
    tok = await admin_token(admin)
    a, b = await team(admin, showroom, tok), await team(admin, showroom, tok)
    logo = (await showroom.post(f"{P}/logo", headers=H(b.owner),
                                files={"file": ("l.png", png(), "image/png")})).json()["data"]["logo_id"]
    assert (await showroom.get(f"{P}/logo/{logo}", headers=H(a.owner))).status_code == 404
    r = await showroom.put(P, headers=H(a.owner), json={**BASIC, "logo_file_id": logo})
    assert r.status_code == 404
    await showroom.put(P, headers=H(b.owner), json=BASIC)
    assert (await showroom.get(P, headers=H(a.owner))).json()["data"]["settings"]["display_name"] is None


async def test_read_only_showrooms_cant_change_branding(admin, showroom):
    s = await team(admin, showroom)
    await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {}), status="CANCELLED")
    r = await showroom.put(P, headers=H(s.owner), json=BASIC)
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_READ_ONLY"
    assert (await showroom.get(P, headers=H(s.owner))).status_code == 200


async def test_price_first_and_phone_designs(admin, showroom):
    s = await team(admin, showroom)
    keys = [p["key"] for p in (await showroom.get(P, headers=H(s.owner))).json()["data"]["presets"]]
    assert {"PRICE_FIRST", "PHONE"} <= set(keys)
    for preset, accent, width, words in (("PRICE_FIRST", "#0f6e56", b"595", "How it adds up"),
                                         ("PHONE", "#1f4e79", b"297", "here is your price")):
        r = await showroom.post(f"{P}/restore-default", headers=H(s.owner), json={"preset": preset})
        assert r.status_code == 200 and r.json()["data"]["accent_color"] == accent
        assert (await showroom.put(P, headers=H(s.owner), json={**BASIC, "preset": preset})).status_code == 200
        _, pdf = await issued_pdf(showroom, s)
        text = pdf_text(pdf)
        assert "Velo Motors Pune" in text and "Final price" in text and words in text
        assert "Booking amount is non-refundable" in text            # terms still printed
        assert re.search(rb"/MediaBox \[ 0 0 " + width, pdf)           # A4, or the narrow phone page
        r = await showroom.post(f"{P}/preview", headers=H(s.owner),
                                json={"settings": {**BASIC, "preset": preset}, "kind": "comparison"})
        assert r.status_code == 200 and "Deluxe" in pdf_text(r.content)
    assert (await showroom.put(P, headers=H(s.owner), json={**BASIC, "preset": "FANCY"})).status_code == 422


PAYMENT = {"bank_name": "Sample Bank", "bank_account_name": "Velo Motors", "bank_account_number": "001234567890",
           "bank_ifsc": "SAMP0000001", "upi_id": "velo@samplebank", "booking_amount": "5000"}


async def dealer(admin, showroom, advanced=True):
    s = await team(admin, showroom)
    if advanced:
        await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {"pdf.advanced_branding": True}))
    r = await showroom.put(P, headers=H(s.owner), json={**BASIC, "preset": "DEALER"})
    assert r.status_code == 200, r.text
    return s


async def test_dealer_design_on_the_basic_plan(admin, showroom):
    s = await dealer(admin, showroom, advanced=False)
    r = await showroom.put(f"{B}/customers/{s.customer['id']}", headers=H(s.owner), json={
        "name": "Rahul Sharma", "phone": "9822011223", "address": "Kothrud,\nPune"})
    assert r.status_code == 200, r.text
    q, pdf = await issued_pdf(showroom, s)
    text = pdf_text(pdf)
    for words in ("Velo Motors Pune", "Kothrud, Pune", "Salesperson", "RTO and insurance", "Rupees ", "Booking amount",
                  "Customer's signature", "Thank you for choosing"):
        assert words in text, words
    assert "Scan to pay" not in text and "Rs " not in text
    # The banner, social links and payment details need the higher plan.
    r = await showroom.put(P, headers=H(s.owner), json={**BASIC, "preset": "DEALER", "social_instagram": "velo"})
    assert r.json()["error"]["code"] == "PLAN_FEATURE_NOT_INCLUDED"
    assert (await showroom.put(f"{P}/payment", headers=H(s.owner), json=PAYMENT)).status_code == 403
    assert (await showroom.put(f"{P}/payment", headers=H(s.owner), json={})).status_code == 200
    assert (await showroom.post(f"{P}/banner", headers=H(s.owner),
                                files={"file": ("b.png", png(), "image/png")})).status_code == 403


async def test_only_the_owner_changes_payment_details(admin, showroom):
    s = await dealer(admin, showroom)
    url = f"{P}/payment"
    for person in (s.head, s.sp1):
        assert (await showroom.put(url, headers=H(person["tok"]), json=PAYMENT)).status_code == 403
    for bad in ({"bank_ifsc": "SAMP1000001"}, {"bank_account_number": "12 34"}, {"bank_name": None}, {"upi_id": "velo"},
                {"booking_amount": "0"}, {"upi_id": "a@b&am=1"}):
        assert (await showroom.put(url, headers=H(s.owner), json={**PAYMENT, **bad})).status_code == 422, bad
    assert (await showroom.put(url, headers=H(s.owner), json={"booking_amount": "5000"})).status_code == 422
    r = await showroom.put(url, headers=H(s.owner), json=PAYMENT)
    assert r.status_code == 200 and r.json()["data"]["booking_amount"] == "5000.00"
    seen = (await showroom.get(P, headers=H(s.head["tok"]))).json()["data"]
    assert seen["payment"]["upi_id"] == "velo@samplebank" and seen["can_edit_payment"] is False
    # Neither saving the look nor restoring it touches them, and the log names what changed without the details.
    assert (await showroom.put(P, headers=H(s.head["tok"]), json={**BASIC, "preset": "DEALER"})).status_code == 200
    assert (await showroom.post(f"{P}/restore-default", headers=H(s.head["tok"]), json={"preset": "DEALER"})).status_code == 200
    now = (await showroom.get(P, headers=H(s.owner))).json()["data"]
    assert now["payment"]["bank_account_number"] == PAYMENT["bank_account_number"] and now["can_edit_payment"] is True
    conn = await runtime_conn(s)
    try:
        details = await conn.fetchval("SELECT details::text FROM activity_log WHERE action = 'PDF_PAYMENT_DETAILS_SAVED'")
    finally:
        await conn.close()
    assert "bank_account_number" in details and PAYMENT["bank_account_number"] not in details

    q, pdf = await issued_pdf(showroom, s)
    text = pdf_text(pdf)
    assert "Scan to pay" in text and PAYMENT["bank_account_number"] in text and "SAMP0000001" in text
    draft = await quote(showroom, s.owner, s)
    text = pdf_text((await showroom.get(f"{B}/quotations/{draft['id']}/pdf", headers=H(s.owner))).content)
    assert "DRAFT" in text and "Scan to pay" not in text      # nobody should pay against a draft
    await showroom.put(P, headers=H(s.owner), json=BASIC)     # other designs never print them
    _, pdf = await issued_pdf(showroom, s)
    assert PAYMENT["bank_account_number"] not in pdf_text(pdf)
    # A plan that loses the feature stops printing them but keeps them.
    await showroom.put(P, headers=H(s.owner), json={**BASIC, "preset": "DEALER"})
    await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {}))
    _, pdf = await issued_pdf(showroom, s)
    assert "Scan to pay" not in pdf_text(pdf)
    assert (await showroom.get(P, headers=H(s.owner))).json()["data"]["payment"]["upi_id"] == "velo@samplebank"


async def test_banner_upload_use_and_delete(admin, showroom):
    s = await dealer(admin, showroom)
    async def up(data, tok=s.owner):
        return await showroom.post(f"{P}/banner", headers=H(tok), files={"file": ("b.png", data, "image/png")})
    assert (await up(png(), s.sp1["tok"])).status_code == 403
    assert (await up(b"not an image")).status_code == 422
    r = await up(png(1600, 400))
    assert r.status_code == 201, r.text
    banner = r.json()["data"]["banner_id"]
    got = await showroom.get(f"{P}/banner/{banner}", headers=H(s.owner))
    assert Image.open(io.BytesIO(got.content)).format == "JPEG"
    # A banner is not a logo, or the other way round.
    assert (await showroom.get(f"{P}/logo/{banner}", headers=H(s.owner))).status_code == 404
    assert (await showroom.put(P, headers=H(s.owner), json={**BASIC, "logo_file_id": banner})).status_code == 404
    look = {**BASIC, "preset": "DEALER", "banner_file_id": banner, "social_instagram": "velo.motors"}
    assert (await showroom.put(P, headers=H(s.owner), json=look)).status_code == 200
    q, pdf = await issued_pdf(showroom, s)
    assert b"/Subtype /Image" in pdf and "velo.motors" in pdf_text(pdf)
    r = await showroom.delete(f"{P}/banner/{banner}", headers=H(s.owner))
    assert r.status_code == 200 and r.json()["data"]["banner_file_id"] is None
    assert (await showroom.get(f"{P}/banner/{banner}", headers=H(s.owner))).status_code == 404
    again = await showroom.get(f"{B}/quotations/{q['id']}/pdf", headers=H(s.owner))
    assert again.content == pdf  # a PDF already made keeps its banner


def test_dealer_words_and_upi_link():
    from decimal import Decimal

    from qq.showroom.pdf_dealer import rupees_in_words, upi_link

    assert rupees_in_words("97600.00") == "Rupees ninety-seven thousand six hundred only"
    assert rupees_in_words("182192.50") == ("Rupees one lakh eighty-two thousand one hundred ninety-two and fifty "
                                            "paise only")
    assert rupees_in_words("0") == "Rupees zero only"
    link, amount = upi_link({**PAYMENT, "bank_account_name": "A & B Motors"}, "x", "QQ-1", Decimal("90000"))
    assert link == "upi://pay?pa=velo@samplebank&pn=A%20%26%20B%20Motors&am=5000.00&cu=INR&tn=Booking%20QQ-1"
    assert "am=" not in upi_link(PAYMENT, "x", "QQ-1", Decimal("4000"))[0]
