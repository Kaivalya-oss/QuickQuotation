"""Dashboard, salesperson activity report and exports: role contents, scope, money only for Owners, IST periods,
formula-safe exports, read-only access and showroom isolation."""
import csv
import io
from datetime import date, timedelta

from openpyxl import load_workbook

from tests.conftest import H, admin_token
from tests.test_follow_ups import F, schedule
from tests.test_leads import L, new_lead, team
from tests.test_quotations import B, quote
from tests.test_team_and_plans import assign, plan
from tests.test_test_rides import T, ride

D = f"{B}/dashboard/overview"
ACT = f"{B}/reports/salesperson-activity"
MONEY_WORDS = ("price", "value", "discount", "revenue", "amount")


def money_keys(obj, path="") -> list:
    """Every key anywhere in a JSON document that names a money figure."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if any(w in k.lower() for w in MONEY_WORDS):
                found.append(f"{path}.{k}")
            found += money_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += money_keys(v, f"{path}[{i}]")
    return found


async def busy_showroom(admin, showroom, tok=None):
    """sp1: two customers, two quotations (one accepted), a completed follow-up, a completed ride, a lost lead.
    sp2: one quotation. Quotations start leads: sp1's two share one lead, booked when q1 is accepted; sp2's
    quotation starts a CONTACTED lead."""
    s = await team(admin, showroom, tok)
    s.c1 = (await showroom.post(f"{B}/customers", headers=H(s.sp1["tok"]),
                                json={"name": "=HYPERLINK(\"x\")", "phone": "9855555555"})).json()["data"]
    s.c2 = (await showroom.post(f"{B}/customers", headers=H(s.sp2["tok"]),
                                json={"name": "Meena", "phone": "9866666666"})).json()["data"]
    shim = lambda c: type("X", (), {"customer": c, "std": s.std})  # noqa: E731
    s.q1 = await quote(showroom, s.sp1["tok"], shim(s.c1), company_discount={"type": "AMOUNT", "value": "1000"})
    s.q2 = await quote(showroom, s.sp1["tok"], shim(s.c1))
    s.q3 = await quote(showroom, s.sp2["tok"], shim(s.c2))
    for status in ("ISSUED", "ACCEPTED"):
        r = await showroom.put(f"{B}/quotations/{s.q1['id']}/status", headers=H(s.sp1["tok"]), json={"status": status})
        assert r.status_code == 200, r.text
    await showroom.put(f"{B}/quotations/{s.q2['id']}/status", headers=H(s.sp1["tok"]), json={"status": "ISSUED"})
    lead = await new_lead(showroom, s.sp1["tok"], s.c1["id"])
    fu = await schedule(showroom, s.sp1["tok"], lead["id"])
    await showroom.post(f"{F}/{fu['id']}/complete", headers=H(s.sp1["tok"]), json={"outcome": "Spoke"})
    tr = await ride(showroom, s.sp1["tok"], type("X", (), {"customer": s.c1, "std": s.std}), lead_id=lead["id"])
    await showroom.post(f"{T}/{tr['id']}/complete", headers=H(s.sp1["tok"]), json={"outcome": "Liked it"})
    await showroom.put(f"{L}/{lead['id']}/status", headers=H(s.sp1["tok"]), json={"to_status": "LOST"})
    return s


async def test_dashboard_contents_depend_on_role(admin, showroom):
    s = await busy_showroom(admin, showroom)
    owner = (await showroom.get(D, headers=H(s.owner))).json()["data"]
    head = (await showroom.get(D, headers=H(s.head["tok"]))).json()["data"]
    sales = (await showroom.get(D, headers=H(s.sp1["tok"]))).json()["data"]
    assert "team" in owner and "financials" in owner
    assert "team" in head and "financials" not in head and money_keys(head) == []
    assert "team" not in sales and "financials" not in sales and money_keys(sales) == []
    # Money totals: the accepted main-vehicle value (93000 on-road - 1000 discount), and the issued average.
    fin = owner["financials"]
    assert fin["accepted_quotation_value"] == "92000.00" and fin["accepted_discount_total"] == "1000.00"
    assert fin["accepted_count"] == 1 and fin["average_issued_quotation_value"] == "92500.00"
    assert "not invoiced revenue" in fin["basis"]


async def test_dashboard_figures_are_scoped(admin, showroom):
    s = await busy_showroom(admin, showroom)
    owner = (await showroom.get(D, headers=H(s.owner))).json()["data"]
    sp1 = (await showroom.get(D, headers=H(s.sp1["tok"]))).json()["data"]
    sp2 = (await showroom.get(D, headers=H(s.sp2["tok"]))).json()["data"]
    assert owner["counts"]["quotations"] == 3 and sp1["counts"]["quotations"] == 2 and sp2["counts"]["quotations"] == 1
    assert sp1["quotations_by_status"] == {"ACCEPTED": 1, "ISSUED": 1}
    assert sp2["quotations_by_status"] == {"DRAFT": 1}
    assert sp1["leads_by_status"] == {"BOOKED": 1, "LOST": 1} and sp2["leads_by_status"] == {"CONTACTED": 1}
    assert sp2["counts"]["customers"] == 1
    from qq.showroom.reports import ist_today

    this_month = ist_today().strftime("%Y-%m")  # months are IST months
    assert owner["trend"][-1] == {"month": this_month, "quotations": 3, "accepted": 1}
    assert len(owner["trend"]) == 6
    team_rows = {r["membership_id"]: r for r in owner["team"]}
    assert team_rows[s.sp1["mid"]]["quotations_created"] == 2 and team_rows[s.sp1["mid"]]["quotations_accepted"] == 1
    assert team_rows[s.sp2["mid"]]["quotations_created"] == 1


async def test_salesperson_activity_report(admin, showroom):
    s = await busy_showroom(admin, showroom)
    head = (await showroom.get(ACT, headers=H(s.head["tok"]))).json()["data"]
    rows = {r["membership_id"]: r for r in head["rows"]}
    sp1 = rows[s.sp1["mid"]]
    assert (sp1["customers_created"], sp1["quotations_created"], sp1["quotations_issued"],
            sp1["quotations_accepted"]) == (1, 2, 2, 1)
    assert (sp1["leads_created"], sp1["leads_lost"], sp1["follow_ups_completed"], sp1["test_rides_completed"]) == \
        (2, 1, 1, 1)  # one lead started by the quotations, one added by hand
    assert rows[s.sp2["mid"]]["quotations_created"] == 1 and rows[s.sp2["mid"]]["leads_lost"] == 0
    assert money_keys(head) == []
    # A Salesperson sees only their own row.
    own = (await showroom.get(ACT, headers=H(s.sp2["tok"]))).json()["data"]["rows"]
    assert [r["membership_id"] for r in own] == [s.sp2["mid"]]
    # Periods are validated; an empty period has zero counts.
    old = (date.today() - timedelta(days=400)).isoformat()
    assert (await showroom.get(f"{ACT}?from={old}", headers=H(s.owner))).status_code == 422
    assert (await showroom.get(f"{ACT}?from=2026-03-02&to=2026-03-01", headers=H(s.owner))).status_code == 422
    empty = (await showroom.get(f"{ACT}?from=2020-01-01&to=2020-01-31", headers=H(s.owner))).json()["data"]["rows"]
    assert all(r["quotations_created"] == 0 for r in empty)


def read_csv(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


async def test_exports_are_scoped_and_formula_safe(admin, showroom):
    s = await busy_showroom(admin, showroom)
    url = f"{B}/reports/quotations/export"
    owner = read_csv((await showroom.get(url, headers=H(s.owner))).content)
    assert len(owner) == 4 and owner[0][0] == "Quotation"
    # Head of Sales all-records export is an open decision: own only (they created none here).
    assert len(read_csv((await showroom.get(url, headers=H(s.head["tok"]))).content)) == 1
    sp1 = read_csv((await showroom.get(url, headers=H(s.sp1["tok"]))).content)
    assert {row[0] for row in sp1[1:]} == {s.q1["number"], s.q2["number"]}
    # A customer name that looks like a formula is exported as text.
    assert all(row[4].startswith("'=") for row in sp1[1:])
    # No totals row anywhere.
    assert not any("total" in " ".join(row).lower() for row in owner[1:])
    r = await showroom.get(f"{url}?format=xlsx", headers=H(s.owner))
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'attachment; filename="quotations_' in r.headers["content-disposition"]
    sheet = load_workbook(io.BytesIO(r.content)).active
    assert sheet.max_row == 4 and str(sheet.cell(2, 5).value).startswith("'=")
    # The activity export, the daily export and the leads export.
    act = read_csv((await showroom.get(f"{ACT}/export", headers=H(s.sp1["tok"]))).content)
    assert len(act) == 2 and act[1][0] == "Staff" and act[1][1] == "SALESPERSON"
    assert len(read_csv((await showroom.get(f"{B}/reports/daily-export", headers=H(s.owner))).content)) == 4
    leads = read_csv((await showroom.get(f"{B}/reports/leads/export", headers=H(s.sp2["tok"]))).content)
    assert len(leads) == 2 and leads[1][1] == "CONTACTED"  # sp2 holds only the lead their quotation started
    # Errors stay JSON.
    r = await showroom.get(f"{url}?format=pdf", headers=H(s.owner))
    assert r.status_code == 422 and r.json()["success"] is False


async def test_reports_stay_available_when_read_only(admin, showroom):
    s = await busy_showroom(admin, showroom)
    await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {}), status="CANCELLED")
    for path in (D, ACT, f"{ACT}/export", f"{B}/reports/quotations/export", f"{B}/reports/leads/export"):
        assert (await showroom.get(path, headers=H(s.owner))).status_code == 200, path


async def test_reports_never_include_another_showroom(admin, showroom):
    tok = await admin_token(admin)
    a = await busy_showroom(admin, showroom, tok)
    b = await busy_showroom(admin, showroom, tok)
    dash = (await showroom.get(D, headers=H(a.owner))).json()["data"]
    assert dash["counts"]["quotations"] == 3 and dash["financials"]["accepted_count"] == 1
    ids = {r["membership_id"] for r in (await showroom.get(ACT, headers=H(a.owner))).json()["data"]["rows"]}
    assert b.sp1["mid"] not in ids and b.sp2["mid"] not in ids
    numbers = {row[0] for row in read_csv((await showroom.get(f"{B}/reports/quotations/export",
                                                              headers=H(a.owner))).content)[1:]}
    assert numbers == {a.q1["number"], a.q2["number"], a.q3["number"]}
