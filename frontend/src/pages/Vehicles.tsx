import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Page } from "../api/client";
import type { Accessory, Brand, InventoryUnit, Offer, Variant, VehicleModel } from "../api/types";
import { useIsManager } from "../components/Layout";
import { day, rupees } from "../components/format";
import { Empty, ErrorText, Modal, PageHeader, Pager, Status, download } from "../components/ui";

/** Prices: 0 or more, up to 2 decimal places. The server checks too; this stops a minus sign before sending. */
const AMOUNT = "[0-9]+([.][0-9]{1,2})?";

export function useVariants(search = "", page = 1, pageSize = 50) {
  return useQuery({
    queryKey: ["vehicles", search, page, pageSize],
    queryFn: () => api<Page<Variant>>(`/api/v1/vehicles?page=${page}&page_size=${pageSize}&search=${encodeURIComponent(search)}`),
  });
}

export const vehicleName = (v: Variant) => [v.brand_name, v.model_name, v.name].filter(Boolean).join(" ");

export function Vehicles() {
  const [tab, setTab] = useState<"variants" | "inventory" | "offers" | "accessories">("variants");
  return (
    <div className="stack">
      <PageHeader title="Vehicles" />
      <div className="tabs" role="tablist">
        {(["variants", "inventory", "offers", "accessories"] as const).map((t) => (
          <button type="button" key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {t === "variants" ? "Catalogue" : t[0].toUpperCase() + t.slice(1)}
          </button>
        ))}
      </div>
      {tab === "variants" && <Catalogue />}
      {tab === "inventory" && <Inventory />}
      {tab === "offers" && <Offers />}
      {tab === "accessories" && <Accessories />}
    </div>
  );
}

function Catalogue() {
  const manager = useIsManager();
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<Variant | "new" | null>(null);
  const [adding, setAdding] = useState<"brand" | "model" | null>(null);
  const list = useVariants(search, page, 20);
  return (
    <section className="card">
      <div className="toolbar">
        <input type="search" placeholder="Search brand, model or variant" value={search}
          onChange={(e) => { setSearch(e.target.value); setPage(1); }} aria-label="Search vehicles" />
        {manager && <>
          <button onClick={() => setAdding("brand")}>Add brand</button>
          <button onClick={() => setAdding("model")}>Add model</button>
          <button className="primary" onClick={() => setEditing("new")}>Add variant</button>
        </>}
      </div>
      {list.data?.items.length ? (
        <table>
          <thead><tr><th>Vehicle</th><th className="num">Ex-showroom</th><th className="num">Insurance</th>
            <th className="num">RTO</th><th className="num">Other</th>{manager && <th />}</tr></thead>
          <tbody>
            {list.data.items.map((v) => (
              <tr key={v.id}>
                <td>{vehicleName(v)}{v.colour ? <span className="muted small"> · {v.colour}</span> : null}</td>
                <td className="num">{rupees(v.ex_showroom_price)}</td><td className="num">{rupees(v.insurance_price)}</td>
                <td className="num">{rupees(v.rto_price)}</td><td className="num">{rupees(v.other_charges)}</td>
                {manager && <td><button className="link" onClick={() => setEditing(v)}>Edit</button></td>}
              </tr>
            ))}
          </tbody>
        </table>
      ) : <Empty>{list.isLoading ? "Loading…" : "No vehicles yet."}</Empty>}
      {list.data && <Pager page={page} pages={list.data.pages} onPage={setPage} />}
      {editing && <VariantForm variant={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
      {adding && <BrandModelForm kind={adding} onClose={() => setAdding(null)} />}
    </section>
  );
}

function useBrands() {
  return useQuery({ queryKey: ["brands"], queryFn: () => api<Brand[]>("/api/v1/catalog/brands") });
}
function useModels() {
  return useQuery({ queryKey: ["models"], queryFn: () => api<VehicleModel[]>("/api/v1/catalog/models") });
}

function BrandModelForm({ kind, onClose }: { kind: "brand" | "model"; onClose: () => void }) {
  const qc = useQueryClient();
  const brands = useBrands();
  const [name, setName] = useState("");
  const [brandId, setBrandId] = useState("");
  const [category, setCategory] = useState("");
  const save = useMutation({
    mutationFn: () => kind === "brand"
      ? api("/api/v1/catalog/brands", { body: { name } })
      : api("/api/v1/catalog/models", { body: { brand_id: brandId, name, category: category || null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: [kind === "brand" ? "brands" : "models"] }); onClose(); },
  });
  return (
    <Modal open title={kind === "brand" ? "Add brand" : "Add model"} onClose={onClose} busy={save.isPending}
      onSubmit={() => save.mutate()}>
      {kind === "model" && (
        <label>Brand
          <select value={brandId} onChange={(e) => setBrandId(e.target.value)} required>
            <option value="">Choose…</option>
            {brands.data?.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
        </label>
      )}
      <label>Name<input value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} /></label>
      {kind === "model" && <label>Category<input value={category} onChange={(e) => setCategory(e.target.value)}
        placeholder="Scooter, motorcycle…" /></label>}
      <ErrorText error={save.error} />
    </Modal>
  );
}

function VariantForm({ variant, onClose }: { variant: Variant | null; onClose: () => void }) {
  const qc = useQueryClient();
  const models = useModels();
  const brands = useBrands();
  const [d, setD] = useState({
    model_id: variant?.model_id ?? "", name: variant?.name ?? "", colour: variant?.colour ?? "",
    fuel_type: variant?.fuel_type ?? "", ex_showroom_price: variant?.ex_showroom_price ?? "",
    insurance_price: variant?.insurance_price ?? "0", rto_price: variant?.rto_price ?? "0",
    other_charges: variant?.other_charges ?? "0", is_active: variant?.is_active ?? true,
  });
  const brandName = (id: string) => brands.data?.find((b) => b.id === id)?.name ?? "";
  const save = useMutation({
    mutationFn: () => {
      const body = { ...d, colour: d.colour || null, fuel_type: d.fuel_type || null };
      return variant ? api(`/api/v1/vehicles/${variant.id}`, { method: "PUT", body }) : api("/api/v1/vehicles", { body });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["vehicles"] }); onClose(); },
  });
  const set = (k: keyof typeof d) => (e: { target: { value: string } }) => setD({ ...d, [k]: e.target.value });
  return (
    <Modal open title={variant ? "Edit variant" : "Add variant"} onClose={onClose} busy={save.isPending}
      onSubmit={() => save.mutate()}>
      <label>Model
        <select value={d.model_id} onChange={set("model_id")} required>
          <option value="">Choose…</option>
          {models.data?.map((m) => <option key={m.id} value={m.id}>{brandName(m.brand_id)} {m.name}</option>)}
        </select>
      </label>
      <div className="grid-2">
        <label>Variant name<input value={d.name} onChange={set("name")} required /></label>
        <label>Colour<input value={d.colour} onChange={set("colour")} /></label>
      </div>
      <div className="grid-2">
        <label>Ex-showroom price (₹)<input inputMode="decimal" pattern={AMOUNT} title="A number of 0 or more, like 80000 or 80000.50" value={d.ex_showroom_price} onChange={set("ex_showroom_price")} required /></label>
        <label>Insurance (₹)<input inputMode="decimal" pattern={AMOUNT} title="A number of 0 or more, like 80000 or 80000.50" value={d.insurance_price} onChange={set("insurance_price")} /></label>
        <label>RTO (₹)<input inputMode="decimal" pattern={AMOUNT} title="A number of 0 or more, like 80000 or 80000.50" value={d.rto_price} onChange={set("rto_price")} /></label>
        <label>Other charges (₹)<input inputMode="decimal" pattern={AMOUNT} title="A number of 0 or more, like 80000 or 80000.50" value={d.other_charges} onChange={set("other_charges")} /></label>
      </div>
      <p className="muted small">Price changes apply to new quotations; existing quotations keep their prices.</p>
      <ErrorText error={save.error} />
    </Modal>
  );
}

function Inventory() {
  const manager = useIsManager();
  const qc = useQueryClient();
  const variants = useVariants();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<InventoryUnit | "new" | null>(null);
  const [selling, setSelling] = useState<InventoryUnit | null>(null);
  const [importing, setImporting] = useState(false);
  const list = useQuery({
    queryKey: ["inventory", status, page],
    queryFn: () => api<Page<InventoryUnit>>(`/api/v1/inventory?page=${page}&page_size=20${status ? `&status=${status}` : ""}`),
  });
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "reserve" | "release" | "sell" | "unsell" }) =>
      api(`/api/v1/inventory/${id}/${action}`, { body: {} }),
    onSuccess: () => { setSelling(null); qc.invalidateQueries({ queryKey: ["inventory"] }); qc.invalidateQueries({ queryKey: ["insights"] }); },
  });
  const name = (id: string) => { const v = variants.data?.items.find((x) => x.id === id); return v ? vehicleName(v) : "—"; };
  return (
    <section className="card">
      <div className="toolbar">
        <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} aria-label="Status">
          <option value="">All units</option><option value="AVAILABLE">Available</option>
          <option value="RESERVED">Reserved</option><option value="SOLD">Sold</option>
        </select>
        {manager && <button onClick={() => setImporting(true)}>Import from file</button>}
        {manager && <button className="primary" onClick={() => setEditing("new")}>Add unit</button>}
      </div>
      {list.data?.items.length ? (
        <table>
          <thead><tr><th>Chassis</th><th>Vehicle</th><th>Colour</th><th>Arrived</th><th>Status</th><th /></tr></thead>
          <tbody>
            {list.data.items.map((u) => (
              <tr key={u.id}>
                <td>{u.chassis_number}</td><td>{name(u.variant_id)}</td><td>{u.colour ?? "—"}</td>
                <td>{u.arrived_on ? day(u.arrived_on) : <span className="muted">Not recorded</span>}</td>
                <td><Status value={u.status} />{u.sold_at && <span className="muted small"> {day(u.sold_at)}</span>}</td>
                <td><div className="actions">
                  {u.status === "AVAILABLE" && <button className="link" onClick={() => act.mutate({ id: u.id, action: "reserve" })}>Reserve</button>}
                  {u.status === "RESERVED" && <button className="link" onClick={() => act.mutate({ id: u.id, action: "release" })}>Release</button>}
                  {manager && u.status !== "SOLD" && <button className="link" onClick={() => setSelling(u)}>Mark sold</button>}
                  {manager && u.status === "SOLD" && <button className="link" onClick={() => act.mutate({ id: u.id, action: "unsell" })}>Undo sale</button>}
                  {manager && <button className="link" onClick={() => setEditing(u)}>Edit</button>}
                </div></td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <Empty>{list.isLoading ? "Loading…" : "No units."}</Empty>}
      <ErrorText error={act.error} />
      {list.data && <Pager page={page} pages={list.data.pages} onPage={setPage} />}
      {editing && <UnitForm unit={editing === "new" ? null : editing} variants={variants.data?.items ?? []} onClose={() => setEditing(null)} />}
      {selling && (
        <Modal open title="Mark this unit sold?" onClose={() => setSelling(null)} busy={act.isPending} submitLabel="Mark sold"
          onSubmit={() => act.mutate({ id: selling.id, action: "sell" })}>
          <p>{name(selling.variant_id)}, chassis <strong>{selling.chassis_number}</strong>, leaves your stock.
            {selling.status === "RESERVED" && " It is reserved at the moment."} You can undo this later.</p>
          <ErrorText error={act.error} />
        </Modal>
      )}
      {importing && <StockImport onClose={() => setImporting(false)} />}
    </section>
  );
}

type ImportRow = { row: number; vehicle: string; chassis_number: string; colour: string | null; ok: boolean; problem: string | null };
type ImportResult = { rows: ImportRow[]; ok_count: number; problem_count: number; imported: number };

/** Upload a CSV or Excel stock list: every row is checked first, then only the good rows are added. */
function StockImport({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const form = (f: File) => { const d = new FormData(); d.append("file", f); return d; };
  const check = useMutation({ mutationFn: (f: File) => api<ImportResult>("/api/v1/inventory/import/check", { body: form(f) }) });
  const run = useMutation({
    mutationFn: () => api<ImportResult>("/api/v1/inventory/import", { body: form(file!) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["inventory"] }),
  });
  const template = useMutation({
    mutationFn: async (format: "xlsx" | "csv") =>
      download(await api<Response>(`/api/v1/inventory/import/template?format=${format}`, { raw: true }), `stock-import.${format}`),
  });
  // Checked as soon as it is chosen; nothing is saved until Import.
  const pick = (f: File | undefined) => { if (!f) return; setFile(f); run.reset(); check.mutate(f); };
  const done = run.data;
  const result = done ?? check.data;
  const problems = result?.rows.filter((r) => !r.ok) ?? [];
  return (
    <Modal open wide title="Import stock from a file" onClose={onClose} busy={run.isPending || check.isPending}
      submitLabel={result ? `Import ${result.ok_count} unit${result.ok_count === 1 ? "" : "s"}` : "Import"}
      disabled={!result || !result.ok_count} onSubmit={done ? undefined : () => run.mutate()}>
      {done ? (
        <p className="success">Added {done.imported} unit{done.imported === 1 ? "" : "s"} to stock.
          {done.problem_count > 0 && ` ${done.problem_count} row${done.problem_count === 1 ? " was" : "s were"} left out (listed below).`}</p>
      ) : (
        <>
          <p>Use a CSV or Excel file with the columns <strong>Vehicle</strong>, <strong>Chassis number</strong>,
            Engine number, Colour and Arrived on (like 25-12-2026). Separate <strong>Model</strong> and <strong>Variant</strong> columns work too.</p>
          <p className="small">Template:{" "}
            <button type="button" className="link" onClick={() => template.mutate("xlsx")}>Excel</button>{" · "}
            <button type="button" className="link" onClick={() => template.mutate("csv")}>CSV</button>
            <span className="muted"> (the Excel one lists your vehicle names)</span></p>
          <label>File<input type="file" accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(e) => pick(e.target.files?.[0])} /></label>
          {check.isPending && <p className="muted">Checking the file…</p>}
          {result && (
            <p><strong>{result.ok_count}</strong> ready to add{result.problem_count > 0 &&
              <>, <strong>{result.problem_count}</strong> with problems (these will be left out)</>}.
              {" "}Nothing is saved until you press Import.</p>
          )}
        </>
      )}
      {problems.length > 0 && (
        <table>
          <thead><tr><th className="num">Row</th><th>Vehicle</th><th>Chassis</th><th>Problem</th></tr></thead>
          <tbody>{problems.slice(0, 200).map((r) => (
            <tr key={r.row}><td className="num">{r.row}</td><td>{r.vehicle || "—"}</td><td>{r.chassis_number || "—"}</td><td>{r.problem}</td></tr>
          ))}</tbody>
        </table>
      )}
      {problems.length > 200 && <p className="muted small">Showing the first 200 problems.</p>}
      <ErrorText error={check.error ?? run.error ?? template.error} />
    </Modal>
  );
}

function UnitForm({ unit, variants, onClose }: { unit: InventoryUnit | null; variants: Variant[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [d, setD] = useState({ variant_id: unit?.variant_id ?? "", chassis_number: unit?.chassis_number ?? "",
    engine_number: unit?.engine_number ?? "", colour: unit?.colour ?? "", arrived_on: unit?.arrived_on ?? "" });
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
  const save = useMutation({
    mutationFn: () => api(unit ? `/api/v1/inventory/${unit.id}` : "/api/v1/inventory", { method: unit ? "PUT" : "POST",
      body: { ...d, engine_number: d.engine_number || null, colour: d.colour || null, arrived_on: d.arrived_on || null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["inventory"] }); qc.invalidateQueries({ queryKey: ["insights"] }); onClose(); },
  });
  const set = (k: keyof typeof d) => (e: { target: { value: string } }) => setD({ ...d, [k]: e.target.value });
  return (
    <Modal open title={unit ? "Edit unit" : "Add unit"} onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <label>Vehicle
        <select value={d.variant_id} onChange={set("variant_id")} required>
          <option value="">Choose…</option>
          {unit && !variants.some((v) => v.id === unit.variant_id) && <option value={unit.variant_id}>Current vehicle</option>}
          {variants.map((v) => <option key={v.id} value={v.id}>{vehicleName(v)}</option>)}
        </select>
      </label>
      <div className="grid-2">
        <label>Chassis number<input value={d.chassis_number} onChange={set("chassis_number")} required /></label>
        <label>Engine number<input value={d.engine_number} onChange={set("engine_number")} /></label>
      </div>
      <div className="grid-2">
        <label>Colour<input value={d.colour} onChange={set("colour")} /></label>
        <label>Arrived on<input type="date" max={today} value={d.arrived_on} onChange={set("arrived_on")} /></label>
      </div>
      <ErrorText error={save.error} />
    </Modal>
  );
}

function Offers() {
  const manager = useIsManager();
  const [editing, setEditing] = useState<Offer | "new" | null>(null);
  const [all, setAll] = useState(false); // managers can also see ended, future and switched-off offers
  const list = useQuery({ queryKey: ["offers", all], queryFn: () => api<Offer[]>(`/api/v1/offers?active=${!all}`) });
  const today = new Date().toISOString().slice(0, 10);
  const state = (o: Offer) => !o.is_active ? "Switched off" : o.valid_to < today ? "Ended"
    : o.valid_from > today ? "Starts later" : "Running";
  return (
    <section className="card">
      {manager && <div className="toolbar">
        <button className="primary" onClick={() => setEditing("new")}>Add offer</button>
        <label className="check"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Show ended and switched-off offers</label>
      </div>}
      {list.data?.length ? (
        <table>
          <thead><tr><th>Offer</th><th>Discount</th><th>Valid</th><th>Applies to</th>{all && <th>State</th>}{manager && <th />}</tr></thead>
          <tbody>
            {list.data.map((o) => (
              <tr key={o.id}>
                <td>{o.title}</td>
                <td>{o.type === "PERCENTAGE" ? `${Number(o.value)}% of ex-showroom` : rupees(o.value)}</td>
                <td>{day(o.valid_from)} – {day(o.valid_to)}</td>
                <td>{o.applies_to_all ? "All vehicles" : `${o.variant_ids.length} vehicle(s)`}</td>
                {all && <td>{state(o)}</td>}
                {manager && <td className="num"><button className="link" onClick={() => setEditing(o)}>Edit</button></td>}
              </tr>
            ))}
          </tbody>
        </table>
      ) : <Empty>{list.isLoading ? "Loading…" : all ? "No offers yet." : "No offers running today."}</Empty>}
      {editing && <OfferForm offer={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </section>
  );
}

function OfferForm({ offer, onClose }: { offer: Offer | null; onClose: () => void }) {
  const qc = useQueryClient();
  const variants = useVariants();
  const today = new Date().toISOString().slice(0, 10);
  const [d, setD] = useState(offer
    ? { title: offer.title, type: offer.type as string, value: String(Number(offer.value)), valid_from: offer.valid_from,
        valid_to: offer.valid_to, applies_to_all: offer.applies_to_all, variant_ids: offer.variant_ids, is_active: offer.is_active }
    : { title: "", type: "AMOUNT", value: "", valid_from: today, valid_to: today, applies_to_all: false,
        variant_ids: [] as string[], is_active: true });
  const save = useMutation({
    mutationFn: () => offer ? api(`/api/v1/offers/${offer.id}`, { method: "PUT", body: d }) : api("/api/v1/offers", { body: d }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["offers"] }); onClose(); },
  });
  return (
    <Modal open title={offer ? "Edit offer" : "Add offer"} onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <label>Title<input value={d.title} onChange={(e) => setD({ ...d, title: e.target.value })} required /></label>
      <div className="grid-2">
        <label>Type
          <select value={d.type} onChange={(e) => setD({ ...d, type: e.target.value })}>
            <option value="AMOUNT">Amount (₹)</option><option value="PERCENTAGE">Percentage of ex-showroom</option>
          </select>
        </label>
        <label>Value<input inputMode="decimal" pattern={AMOUNT} title="A number of 0 or more, like 80000 or 80000.50" value={d.value} onChange={(e) => setD({ ...d, value: e.target.value })} required /></label>
        <label>From<input type="date" value={d.valid_from} onChange={(e) => setD({ ...d, valid_from: e.target.value })} /></label>
        <label>To<input type="date" value={d.valid_to} onChange={(e) => setD({ ...d, valid_to: e.target.value })} /></label>
      </div>
      <label className="check"><input type="checkbox" checked={d.applies_to_all}
        onChange={(e) => setD({ ...d, applies_to_all: e.target.checked })} /> Applies to every vehicle</label>
      {!d.applies_to_all && (
        <label>Vehicles
          <select multiple size={6} value={d.variant_ids}
            onChange={(e) => setD({ ...d, variant_ids: [...e.target.selectedOptions].map((o) => o.value) })}>
            {variants.data?.items.map((v) => <option key={v.id} value={v.id}>{vehicleName(v)}</option>)}
          </select>
        </label>
      )}
      {offer && <label className="check"><input type="checkbox" checked={d.is_active}
        onChange={(e) => setD({ ...d, is_active: e.target.checked })} /> Offered (untick to switch it off)</label>}
      {offer && <p className="muted small">Quotations already made keep the discount they were made with.</p>}
      <ErrorText error={save.error} />
    </Modal>
  );
}

function Accessories() {
  const manager = useIsManager();
  const [editing, setEditing] = useState<Accessory | "new" | null>(null);
  const [all, setAll] = useState(false);
  const list = useQuery({ queryKey: ["accessories", all],
    queryFn: () => api<Accessory[]>(`/api/v1/catalog/accessories${all ? "?include_inactive=true" : ""}`) });
  return (
    <section className="card">
      {manager && <div className="toolbar">
        <button className="primary" onClick={() => setEditing("new")}>Add accessory</button>
        <label className="check"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Show switched-off accessories</label>
      </div>}
      {list.data?.length ? (
        <table><thead><tr><th>Accessory</th><th>Fits</th><th className="num">Price</th>{manager && <th />}</tr></thead>
          <tbody>{list.data.map((a) => (
            <tr key={a.id}>
              <td>{a.name}{!a.is_active && <span className="muted small"> · switched off</span>}</td>
              <td>{a.variant_ids.length} vehicle(s)</td>
              <td className="num">{rupees(a.price)}</td>
              {manager && <td className="num"><button className="link" onClick={() => setEditing(a)}>Edit</button></td>}
            </tr>))}
          </tbody>
        </table>
      ) : <Empty>{list.isLoading ? "Loading…" : "No accessories yet."}</Empty>}
      {editing && <AccessoryForm accessory={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </section>
  );
}

function AccessoryForm({ accessory, onClose }: { accessory: Accessory | null; onClose: () => void }) {
  const qc = useQueryClient();
  const variants = useVariants();
  const [d, setD] = useState(accessory
    ? { name: accessory.name, price: String(Number(accessory.price)), variant_ids: accessory.variant_ids, is_active: accessory.is_active }
    : { name: "", price: "", variant_ids: [] as string[], is_active: true });
  const save = useMutation({
    mutationFn: () => accessory
      ? api(`/api/v1/catalog/accessories/${accessory.id}`, { method: "PUT", body: d })
      : api("/api/v1/catalog/accessories", { body: d }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["accessories"] }); onClose(); },
  });
  return (
    <Modal open title={accessory ? "Edit accessory" : "Add accessory"} onClose={onClose} busy={save.isPending} onSubmit={() => save.mutate()}>
      <div className="grid-2">
        <label>Name<input value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} required /></label>
        <label>Price (₹)<input inputMode="decimal" pattern={AMOUNT} title="A number of 0 or more, like 80000 or 80000.50" value={d.price} onChange={(e) => setD({ ...d, price: e.target.value })} required /></label>
      </div>
      <label>Fits these vehicles
        <select multiple size={6} value={d.variant_ids}
          onChange={(e) => setD({ ...d, variant_ids: [...e.target.selectedOptions].map((o) => o.value) })}>
          {variants.data?.items.map((v) => <option key={v.id} value={v.id}>{vehicleName(v)}</option>)}
        </select>
      </label>
      {accessory && <label className="check"><input type="checkbox" checked={d.is_active}
        onChange={(e) => setD({ ...d, is_active: e.target.checked })} /> Offered (untick to switch it off)</label>}
      {accessory && <p className="muted small">Quotations already made keep the name and price they were made with.</p>}
      <ErrorText error={save.error} />
    </Modal>
  );
}
