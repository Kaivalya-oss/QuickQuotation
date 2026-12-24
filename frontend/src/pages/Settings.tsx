import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { day, rupees, titleCase, when } from "../components/format";
import { Empty, ErrorText, PageHeader, Status, SubscriptionStatus, openPdf } from "../components/ui";
import { CustomerReminders } from "./CustomerReminders";

export function Settings() {
  const owner = useAuth().session?.active_tenant?.role === "OWNER";
  const tabs = ["branding", "reminders", "messaging", ...(owner ? ["legal", "subscription"] : [])] as const;
  const [params, setParams] = useSearchParams();
  const asked = params.get("tab") ?? "";
  const tab = (tabs as readonly string[]).includes(asked) ? asked : "branding";
  const setTab = (t: string) => setParams({ tab: t }, { replace: true });
  return (
    <div className="stack">
      <PageHeader title="Settings" />
      <div className="tabs" role="tablist">
        {tabs.map((t) => (
          <button type="button" key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {{ branding: "Quotation PDF", reminders: "Customer reminders", messaging: "Messaging", legal: "Legal details", subscription: "Subscription" }[t]}
          </button>
        ))}
      </div>
      {tab === "branding" && <Branding />}
      {tab === "reminders" && <CustomerReminders />}
      {tab === "messaging" && <Messaging />}
      {tab === "legal" && owner && <Legal />}
      {tab === "subscription" && owner && <Subscription />}
    </div>
  );
}

interface BrandSettings {
  preset: string; display_name: string | null; accent_color: string; logo_file_id: string | null; show_logo: boolean;
  contact_phone: string | null; contact_email: string | null; terms: string | null; footer_text: string | null;
  show_signature: boolean; signature_label: string | null; banner_file_id: string | null;
  social_instagram: string | null; social_facebook: string | null;
}
interface PaymentDetails { bank_name: string | null; bank_account_name: string | null; bank_account_number: string | null;
  bank_ifsc: string | null; upi_id: string | null; booking_amount: string | null }
const STYLE_NAMES: Record<string, string> = { PRICE_FIRST: "Big price first", PHONE: "Phone-friendly (for WhatsApp)",
  DEALER: "Dealer (full form)" };
interface BrandInfo { settings: BrandSettings; presets: { key: string; accent_color: string }[];
  advanced_branding_included: boolean; not_applied: string[]; payment: PaymentDetails; can_edit_payment: boolean }

/** A stored logo or banner as an address an <img> can show (the file needs the sign-in token, so it can't be linked). */
function useStoredImage(kind: "logo" | "banner", id: string | null | undefined) {
  const [shown, setShown] = useState<string | null>(null);
  useEffect(() => {
    let url: string | null = null;
    let current = true;
    setShown(null);
    if (id) {
      api<Response>(`/api/v1/showroom/pdf-settings/${kind}/${id}`, { raw: true }).then((r) => r.blob())
        .then((b) => { if (current) { url = URL.createObjectURL(b); setShown(url); } }).catch(() => undefined);
    }
    return () => { current = false; if (url) URL.revokeObjectURL(url); };
  }, [kind, id]);
  return shown;
}

function Branding() {
  const qc = useQueryClient();
  const info = useQuery({ queryKey: ["pdf-settings"], queryFn: () => api<BrandInfo>("/api/v1/showroom/pdf-settings") });
  const [s, setS] = useState<BrandSettings | null>(null);
  const logoUrl = useStoredImage("logo", s?.logo_file_id);
  const bannerUrl = useStoredImage("banner", s?.banner_file_id);
  const [saved, setSaved] = useState(false);
  useEffect(() => { if (info.data) setS(info.data.settings); }, [info.data]);

  const body = () => ({ ...s!, display_name: s!.display_name || null, contact_phone: s!.contact_phone || null,
    contact_email: s!.contact_email || null, terms: s!.terms || null, footer_text: s!.footer_text || null,
    signature_label: s!.signature_label || null, social_instagram: s!.social_instagram || null,
    social_facebook: s!.social_facebook || null });
  const save = useMutation({
    mutationFn: () => api<BrandSettings>("/api/v1/showroom/pdf-settings", { method: "PUT", body: body() }),
    onSuccess: () => { setSaved(true); qc.invalidateQueries({ queryKey: ["pdf-settings"] }); },
  });
  const preview = useMutation({
    mutationFn: async () => openPdf(await api<Response>("/api/v1/showroom/pdf-settings/preview",
      { body: { settings: body(), kind: s!.preset === "DEALER" ? "single" : "comparison" }, raw: true })),
  });
  const upload = useMutation({
    mutationFn: (file: File) => { const f = new FormData(); f.append("file", file);
      return api<{ logo_id: string }>("/api/v1/showroom/pdf-settings/logo", { body: f }); },
    onSuccess: (r) => setS({ ...s!, logo_file_id: r.logo_id, show_logo: true }),
  });
  // Deleting keeps any other unsaved changes on screen; the server has already stopped using the logo.
  const removeLogo = useMutation({
    mutationFn: (id: string) => api(`/api/v1/showroom/pdf-settings/logo/${id}`, { method: "DELETE" }),
    onSuccess: () => setS({ ...s!, logo_file_id: null, show_logo: false }),
  });
  const uploadBanner = useMutation({
    mutationFn: (file: File) => { const f = new FormData(); f.append("file", file);
      return api<{ banner_id: string }>("/api/v1/showroom/pdf-settings/banner", { body: f }); },
    onSuccess: (r) => { setSaved(false); setS((now) => now && { ...now, banner_file_id: r.banner_id }); },
  });
  const removeBanner = useMutation({
    mutationFn: (id: string) => api(`/api/v1/showroom/pdf-settings/banner/${id}`, { method: "DELETE" }),
    onSuccess: () => setS((now) => now && { ...now, banner_file_id: null }),
  });
  const restore = useMutation({
    mutationFn: (preset: string) => api<BrandSettings>("/api/v1/showroom/pdf-settings/restore-default", { body: { preset } }),
    onSuccess: (r) => { setS(r); qc.invalidateQueries({ queryKey: ["pdf-settings"] }); },
  });
  if (!s || !info.data) return info.isLoading ? <p className="muted">Loading…</p> : <ErrorText error={info.error} />;
  const set = (k: keyof BrandSettings) => (e: { target: { value: string; checked?: boolean; type?: string } }) => {
    setSaved(false); setS({ ...s, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  };
  const advanced = info.data.advanced_branding_included;

  return (
    <div className="stack">
    <form className="stack" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <section className="card stack">
        <h2>Look</h2>
        <div className="grid-3">
          <label>Style<select value={s.preset} onChange={(e) => { const p = info.data!.presets.find((x) => x.key === e.target.value);
            setSaved(false); setS({ ...s, preset: e.target.value, accent_color: p?.accent_color ?? s.accent_color }); }}>
            {info.data.presets.map((p) => <option key={p.key} value={p.key}>{STYLE_NAMES[p.key] ?? titleCase(p.key)}</option>)}</select></label>
          <label>Accent colour<input type="color" value={s.accent_color} onChange={set("accent_color")} /></label>
          <label>Display name<input value={s.display_name ?? ""} onChange={set("display_name")} placeholder="Shown at the top" /></label>
        </div>
        <div className="actions">
          {logoUrl && s.show_logo && <img src={logoUrl} alt="Current logo" style={{ maxHeight: 48 }} />}
          <label className="check"><input type="file" accept="image/png,image/jpeg"
            onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} /></label>
          {s.logo_file_id && <label className="check"><input type="checkbox" checked={s.show_logo} onChange={set("show_logo")} /> Show logo</label>}
          {s.logo_file_id && <button type="button" className="link danger" disabled={removeLogo.isPending}
            onClick={() => { if (confirm("Delete this logo? New PDFs won't show a logo. PDFs already made keep theirs.")) removeLogo.mutate(s.logo_file_id!); }}>
            Delete logo</button>}
        </div>
        <p className="muted small">PNG or JPEG up to 1 MB. Uploading doesn't change anything until you save.</p>
      </section>
      <section className="card stack">
        <h2>Contact and terms</h2>
        <div className="grid-2">
          <label>Phone<input value={s.contact_phone ?? ""} onChange={set("contact_phone")} /></label>
          <label>Email<input type="email" value={s.contact_email ?? ""} onChange={set("contact_email")} /></label>
        </div>
        <label>Terms and conditions<textarea rows={3} maxLength={1500} value={s.terms ?? ""} onChange={set("terms")} /></label>
      </section>
      <section className="card stack">
        <h2>Advanced branding {!advanced && <span className="status grey">Not in your plan</span>}</h2>
        <fieldset disabled={!advanced} className="stack">
          <label>Footer text<input value={s.footer_text ?? ""} onChange={set("footer_text")} /></label>
          <div className="grid-2">
            <label className="check"><input type="checkbox" checked={s.show_signature} onChange={set("show_signature")} /> Signature block</label>
            <label>Signature label<input value={s.signature_label ?? ""} onChange={set("signature_label")} placeholder="Authorised signatory" /></label>
          </div>
          {s.preset === "DEALER" && <>
            <p className="muted small">The Dealer style always has signature spaces. It can also show these:</p>
            <div className="actions">
              {bannerUrl && <img src={bannerUrl} alt="Current banner" style={{ maxHeight: 72, maxWidth: "100%" }} />}
              <label>Banner photo<input type="file" accept="image/png,image/jpeg" disabled={uploadBanner.isPending}
                onChange={(e) => { if (e.target.files?.[0]) uploadBanner.mutate(e.target.files[0]); e.target.value = ""; }} /></label>
              {s.banner_file_id && <button type="button" className="link danger" disabled={removeBanner.isPending}
                onClick={() => { if (confirm("Delete this banner? PDFs already made keep theirs.")) removeBanner.mutate(s.banner_file_id!); }}>
                Delete banner</button>}
            </div>
            <p className="muted small">PNG or JPEG up to 5 MB. A wide picture fills the top of the page; other shapes sit beside your name.
              Only use brand logos and photos you're allowed to use.</p>
            <div className="grid-2">
              <label>Instagram name<input value={s.social_instagram ?? ""} maxLength={30} onChange={set("social_instagram")} /></label>
              <label>Facebook page name<input value={s.social_facebook ?? ""} maxLength={60} onChange={set("social_facebook")} /></label>
            </div>
          </>}
        </fieldset>
        {!advanced && info.data.not_applied.length > 0 && (
          <p className="muted small">Saved advanced options aren't printed on your current plan.</p>)}
      </section>
      <ErrorText error={save.error ?? preview.error ?? upload.error ?? restore.error ?? removeLogo.error
        ?? uploadBanner.error ?? removeBanner.error} />
      {saved && <p className="success">Saved. New PDFs use these settings; PDFs already made don't change.</p>}
      <div className="actions">
        <button className="primary" type="submit" disabled={save.isPending}>Save</button>
        <button type="button" onClick={() => preview.mutate()} disabled={preview.isPending}>Preview</button>
        <button type="button" className="link" onClick={() => { if (confirm("Reset to the default look? Your logo, banner and payment details stay.")) restore.mutate(s.preset); }}>
          Restore defaults</button>
      </div>
    </form>
    {s.preset === "DEALER" && <Payment info={info.data} />}
    </div>
  );
}

/** Where the Dealer style tells customers to pay. Saved apart from the look, and only by the Owner. */
function Payment({ info }: { info: BrandInfo }) {
  const qc = useQueryClient();
  const [p, setP] = useState(info.payment);
  const [saved, setSaved] = useState(false);
  useEffect(() => { setP(info.payment); }, [info.payment]);
  const filled = Object.values(p).some(Boolean);
  const save = useMutation({
    mutationFn: () => api<PaymentDetails>("/api/v1/showroom/pdf-settings/payment", { method: "PUT",
      body: Object.fromEntries(Object.entries(p).map(([k, v]) => [k, v?.trim() || null])) }),
    // Only the payment part is replaced, so unsaved changes to the look stay on screen.
    onSuccess: (r) => { setSaved(true); setP(r);
      qc.setQueryData<BrandInfo>(["pdf-settings"], (now) => now && { ...now, payment: r }); },
  });
  const field = (k: keyof PaymentDetails, tidy: (v: string) => string = (v) => v) => ({
    value: p[k] ?? "", onChange: (e: { target: { value: string } }) => { setSaved(false); setP({ ...p, [k]: tidy(e.target.value) }); } });
  const nospace = (v: string) => v.replace(/\s/g, "");
  const locked = !info.can_edit_payment || (!info.advanced_branding_included && !filled);
  return (
    <form className="card stack" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <h2>Payment details {!info.advanced_branding_included && <span className="status grey">Not in your plan</span>}</h2>
      <p className="muted small">Printed on Dealer style quotations, so customers can pay the booking amount.
        {info.can_edit_payment ? " Check every digit: customers' money goes to this account." : " Only the Owner can change these."}</p>
      <fieldset disabled={locked} className="stack">
        <div className="grid-2">
          <label>UPI ID<input {...field("upi_id", nospace)} maxLength={100} placeholder="showroom@bank" /></label>
          <label>Booking amount (₹)<input {...field("booking_amount", nospace)} inputMode="decimal" placeholder="5000" /></label>
          <label>Bank name<input {...field("bank_name")} maxLength={80} /></label>
          <label>Account holder's name<input {...field("bank_account_name")} maxLength={120} /></label>
          <label>Account number<input {...field("bank_account_number", nospace)} inputMode="numeric" maxLength={18} autoComplete="off" /></label>
          <label>IFSC<input {...field("bank_ifsc", (v) => nospace(v).toUpperCase())} maxLength={11} /></label>
        </div>
      </fieldset>
      <p className="muted small">The UPI ID makes a "scan to pay" code. QuickQuotation can't see these payments; check them in your bank account.</p>
      <ErrorText error={save.error} />
      {saved && <p className="success">Saved. New PDFs use these details. Make a preview and scan the code to check it.</p>}
      {info.can_edit_payment && <div className="actions"><button className="primary" type="submit" disabled={locked || save.isPending}>Save payment details</button></div>}
    </form>
  );
}

interface Usage { included: boolean; period: string; limit: number; consumed: number; reserved: number; remaining: number; resets_at: string }

function Messaging() {
  const u = useQuery({ queryKey: ["messaging-usage"], queryFn: () => api<Record<"email" | "whatsapp", Usage> & { credits_left: number }>("/api/v1/showroom/messaging/usage") });
  if (!u.data) return <ErrorText error={u.error} />;
  return (
    <section className="card">
      <h2>This month's allowance</h2>
      <table>
        <thead><tr><th>Channel</th><th className="num">Sent</th><th className="num">Sending</th><th className="num">Left</th><th>Resets</th></tr></thead>
        <tbody>{(["email", "whatsapp"] as const).map((c) => (
          <tr key={c}><td>{c === "email" ? "Email" : "WhatsApp"}{!u.data[c].included && <span className="muted small"> (not in plan)</span>}</td>
            <td className="num">{u.data[c].consumed}</td><td className="num">{u.data[c].reserved}</td>
            <td className="num">{u.data[c].remaining} of {u.data[c].limit}</td><td>{day(u.data[c].resets_at)}</td></tr>
        ))}</tbody>
      </table>
      <p className="muted small">Unused messages don't carry over. Once an allowance runs out, each message uses one credit.</p>
      <p><strong>{u.data.credits_left.toLocaleString("en-IN")}</strong> extra credits left. <Link to="/credits">See or buy credits</Link></p>
    </section>
  );
}

interface Identity { legal_name: string; trade_name: string | null; gstin: string | null; address_line1: string;
  address_line2: string | null; city: string; state: string; pincode: string; verified_at: string }
interface ChangeRequest { id: string; proposed: Identity; reason: string; status: string; decided_reason: string | null;
  created_at: string }

function Legal() {
  const qc = useQueryClient();
  const current = useQuery({ queryKey: ["legal"], queryFn: () => api<Identity | null>("/api/v1/showroom/legal-identity") });
  const requests = useQuery({ queryKey: ["legal-requests"],
    queryFn: () => api<ChangeRequest[]>("/api/v1/showroom/legal-identity/change-requests") });
  const empty = { legal_name: "", trade_name: "", gstin: "", address_line1: "", address_line2: "", city: "", state: "", pincode: "" };
  const [d, setD] = useState(empty);
  const [reason, setReason] = useState("");
  const refresh = () => { qc.invalidateQueries({ queryKey: ["legal"] }); qc.invalidateQueries({ queryKey: ["legal-requests"] }); };
  const send = useMutation({
    mutationFn: () => api("/api/v1/showroom/legal-identity/change-requests", { body: { reason, proposed: {
      ...d, trade_name: d.trade_name || null, gstin: d.gstin || null, address_line2: d.address_line2 || null } } }),
    onSuccess: () => { setD(empty); setReason(""); refresh(); },
  });
  const withdraw = useMutation({
    mutationFn: (id: string) => api(`/api/v1/showroom/legal-identity/change-requests/${id}/withdraw`, { method: "POST" }),
    onSuccess: refresh,
  });
  const pending = requests.data?.find((r) => r.status === "PENDING");
  const f = (k: keyof typeof d, label: string, extra = {}) => (
    <label>{label}<input value={d[k]} onChange={(e) => setD({ ...d, [k]: e.target.value })} {...extra} /></label>);
  return (
    <div className="stack">
      <section className="card">
        <h2>Printed on quotations</h2>
        {current.data ? (
          <dl className="facts">
            <dt>Legal name</dt><dd>{current.data.legal_name}</dd>
            {current.data.gstin && <><dt>GSTIN</dt><dd>{current.data.gstin}</dd></>}
            <dt>Address</dt><dd>{[current.data.address_line1, current.data.address_line2, current.data.city,
              `${current.data.state} ${current.data.pincode}`].filter(Boolean).join(", ")}</dd>
            <dt>Verified</dt><dd>{when(current.data.verified_at)}</dd>
          </dl>
        ) : <Empty>Not set yet. Quotations show your display name until QuickQuotation verifies your details.</Empty>}
      </section>
      <section className="card stack">
        <h2>Request a change</h2>
        {pending ? (
          <p>A request is waiting for QuickQuotation to verify it ({pending.proposed.legal_name}).{" "}
            <button className="link" onClick={() => withdraw.mutate(pending.id)}>Withdraw it</button></p>
        ) : (
          <form className="stack" onSubmit={(e) => { e.preventDefault(); send.mutate(); }}>
            <div className="grid-2">{f("legal_name", "Legal name", { required: true })}{f("trade_name", "Trade name")}</div>
            <div className="grid-2">{f("gstin", "GSTIN (optional)", { maxLength: 15 })}{f("pincode", "PIN code", { required: true, inputMode: "numeric" })}</div>
            {f("address_line1", "Address", { required: true })}{f("address_line2", "Address line 2")}
            <div className="grid-2">{f("city", "City", { required: true })}{f("state", "State", { required: true })}</div>
            <label>Reason<input value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} /></label>
            <div><button className="primary" type="submit" disabled={send.isPending}>Send for verification</button></div>
          </form>
        )}
        <ErrorText error={send.error ?? withdraw.error} />
      </section>
      {!!requests.data?.length && (
        <section className="card">
          <h2>Past requests</h2>
          <table><thead><tr><th>Sent</th><th>Legal name</th><th>Status</th><th>Note</th></tr></thead>
            <tbody>{requests.data.map((r) => (
              <tr key={r.id}><td>{day(r.created_at)}</td><td>{r.proposed.legal_name}</td><td><Status value={r.status} /></td>
                <td className="small muted">{r.decided_reason ?? ""}</td></tr>))}</tbody></table>
        </section>
      )}
    </div>
  );
}

interface Billing { status: string; due_date: string | null; days_until_due: number | null; days_overdue: number | null;
  read_only_from: string | null; read_only: boolean; cancel_at_period_end: boolean;
  trial_ends_at: string | null; trial_days_left: number | null }
interface Sub { plan_name: string | null; price: string | null; status: string | null; billing: Billing | null;
  payments: { id: string; amount: string; months: number; method: string; reference: string; paid_at: string; period_end: string }[] }

function Subscription() {
  const s = useQuery({ queryKey: ["subscription"], queryFn: () => api<Sub>("/api/v1/showroom/subscription") });
  if (s.error) return <ErrorText error={s.error instanceof ApiError ? s.error : null} />;
  if (!s.data) return <p className="muted">Loading…</p>;
  const b = s.data.billing;
  return (
    <div className="stack">
      <section className="card">
        <h2>{s.data.plan_name && s.data.price ? `${s.data.plan_name} plan · ${rupees(s.data.price)} / month` : "No plan chosen yet"}</h2>
        <dl className="facts">
          <dt>Status</dt><dd><SubscriptionStatus status={s.data.status} trialEndsAt={b?.trial_ends_at ?? null} /></dd>
          {b?.trial_ends_at && <><dt>{b.read_only ? "Trial ended" : "Trial ends"}</dt><dd>{when(b.trial_ends_at)}</dd></>}
          {b?.due_date && <><dt>Paid until</dt><dd>{day(b.due_date)}</dd></>}
          {b?.days_until_due !== null && b?.days_until_due !== undefined && <><dt>Due in</dt><dd>{b.days_until_due} day(s)</dd></>}
          {b?.days_overdue !== null && b?.days_overdue !== undefined && <><dt>Overdue by</dt><dd className="warn-text">{b.days_overdue} day(s)</dd></>}
          {b?.read_only_from && <><dt>Read-only from</dt><dd className="warn-text">{day(b.read_only_from)}</dd></>}
          {b?.cancel_at_period_end && <><dt>Ending</dt><dd>At the end of the paid period</dd></>}
        </dl>
        {b?.trial_ends_at && !b.read_only && <p className="muted">The free trial includes the Advanced plan's features, with Basic's staff and message limits. After it, the showroom is read-only until the first payment.</p>}
        {b?.read_only && <p className="warn-text">The showroom is read-only. You can still view and export everything; paying restores full access straight away.</p>}
        <p><Link to="/plans">Pay, renew or change plan</Link></p>
      </section>
      <section className="card">
        <h2>Payments</h2>
        {s.data.payments.length ? (
          <table><thead><tr><th>Paid</th><th className="num">Amount</th><th>Months</th><th>Method</th><th>Reference</th><th>Covers until</th></tr></thead>
            <tbody>{s.data.payments.map((p) => (
              <tr key={p.id}><td>{day(p.paid_at)}</td><td className="num">{rupees(p.amount)}</td><td>{p.months || "Move up"}</td>
                <td>{titleCase(p.method)}</td><td>{p.reference}</td><td>{day(p.period_end)}</td></tr>))}</tbody></table>
        ) : <Empty>No payments recorded yet.</Empty>}
      </section>
    </div>
  );
}
