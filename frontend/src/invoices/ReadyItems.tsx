import { useState, type FormEvent } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, FileCheck2 } from "lucide-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError, queryString, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { Input, moneyLabel, Problem, SelectField, todayInIstanbul } from "../components/ui";
import { refreshBilling } from "./billing";

type ReadyItem = Schema["ReadyItem"];
const missingLabels: Record<string, string> = {
  customer_id: "Müşteri", unit_price: "Fiyat", actual_quantity: "Miktar", billable_quantity: "Faturalanacak miktar", unit: "Birim",
};
const deliveryDay = new Intl.DateTimeFormat("tr-TR", { dateStyle: "medium", timeZone: "Europe/Istanbul" });

export function ReadyItems() {
  const { token, canWriteInvoices } = useOffice();
  const [params, setParams] = useSearchParams();
  const date = params.get("to") ?? "";
  const to = /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : "";
  const incomplete = params.get("incomplete") === "true";
  const pageSize = 25;
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const query = useQuery({
    queryKey: ["invoice-ready", to, incomplete, page],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api<ReadyItem[]>("/invoices/ready-items" + queryString({
      to, only_incomplete: String(incomplete), page, page_size: pageSize,
    }), { token, signal }),
  });

  return <>
    <form className="filters ready-filters" key={params.toString()} onSubmit={event => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      setParams(queryString({ to: String(form.get("to") ?? ""), incomplete: form.has("incomplete") ? "true" : "" }));
    }}>
      <Input label="Teslim tarihi (son gün)" name="to" type="date" defaultValue={to} />
      <label className="checkbox-label"><input name="incomplete" type="checkbox" defaultChecked={incomplete} /> Yalnız eksik bilgili seferler</label>
      <button className="button">Filtrele</button>
    </form>
    <Problem error={query.error} retry={() => void query.refetch()} />
    {query.isPending && <p className="empty" role="status">Seferler yükleniyor…</p>}
    {query.data && <>
      <ReadyTable key={to + incomplete} rows={query.data.data} token={token} editable={canWriteInvoices} loadingPage={query.isPlaceholderData} />
      <Pagination page={page} pageSize={pageSize} total={query.data.meta?.total ?? query.data.data.length}
        onPage={next => setParams(queryString({ to, incomplete: incomplete ? "true" : "", page: next }))} />
    </>}
  </>;
}

function ReadyTable({ rows, token, editable, loadingPage }: { rows: ReadyItem[]; token: string; editable: boolean; loadingPage: boolean }) {
  const cache = useQueryClient();
  const navigate = useNavigate();
  const [selected, setSelected] = useState<ReadyItem[]>([]);
  const [pricingId, setPricingId] = useState<number>();
  const [composing, setComposing] = useState(false);
  const customer = selected[0]?.customer_id;
  const selection = selected.map(item => rows.find(row => row.note_id === item.note_id) ?? item)
    .filter(row => row.ready && row.customer_id === customer);
  const subtotal = selection.reduce((sum, row) => {
    const [whole, fraction = ""] = (row.preview_total ?? "0").split(".");
    return sum + BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0"));
  }, 0n);
  const subtotalLabel = moneyLabel(`${subtotal / 100n}.${(subtotal % 100n).toString().padStart(2, "0")}`);
  const pricingRow = rows.find(row => row.note_id === pricingId);
  const draft = useMutation({
    mutationFn: (body: Schema["InvoiceCreate"]) => api<Schema["InvoiceDetail"]>("/invoices", { method: "POST", body, token }),
    onSuccess: ({ data }) => {
      cache.setQueryData(["invoice", String(data.id)], data);
      refreshBilling(cache);
      navigate(`/faturalar/${data.id}`);
    },
    onError: error => {
      if (error instanceof ApiError && (error.status === 409 || error.status === 422)) {
        refreshBilling(cache);
        setSelected([]);
        setComposing(false);
      }
    },
  });

  function createDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!customer || !selection.length || draft.isPending || loadingPage) return;
    const fields = new FormData(event.currentTarget);
    draft.mutate({
      customer_id: customer, note_ids: selection.map(row => row.note_id),
      invoice_date: String(fields.get("invoice_date")),
      period_start: String(fields.get("period_start") ?? "") || null,
      period_end: String(fields.get("period_end") ?? "") || null,
    });
  }

  return <>
    {editable && (rows.length > 0 || selected.length > 0) && <div className="billing-selection">
      <span>{selection.length ? `${selection.length} irsaliye seçildi · ${selection[0].customer_name ?? "Müşteri"} · ${subtotalLabel} KDV hariç` : "Taslak için aynı müşteriye ait irsaliyeleri seçin."}</span>
      {!!selected.length && <button className="text-button" type="button" disabled={draft.isPending}
        onClick={() => { setSelected([]); setComposing(false); draft.reset(); }}>Seçimi kaldır</button>}
      <button className="button primary" type="button" disabled={!selection.length || composing || draft.isPending || loadingPage}
        onClick={() => { setPricingId(undefined); setComposing(true); }}>Fatura taslağı <ArrowRight size={16} /></button>
    </div>}
    <div className="table-scroll" role="region" tabIndex={0} aria-label="Faturaya hazır seferler tablosu">
      <table className={`ready-table ${editable ? "ready-editable" : ""}`}>
        <thead><tr>{editable && <th>Seç</th>}<th>İrsaliye</th><th>Müşteri</th><th>Teslim tarihi</th>
          <th>Plaka / sefer</th><th>KDV hariç tutar</th><th>Durum</th>{editable && <th>İşlem</th>}</tr></thead>
        <tbody>{rows.map(row => <tr key={row.note_id}>
          {editable && <td><input className="billing-checkbox" type="checkbox" aria-label={`${row.document_number} seç`}
            checked={selection.some(item => item.note_id === row.note_id)}
            disabled={!row.ready || !row.customer_id || (!!customer && customer !== row.customer_id) ||
              (selection.length >= 200 && !selection.some(item => item.note_id === row.note_id)) || draft.isPending || loadingPage}
            onChange={event => {
              const checked = event.target.checked;
              setSelected(items => checked ? [...items.filter(item => item.note_id !== row.note_id), row] :
                items.filter(item => item.note_id !== row.note_id));
              draft.reset();
            }} /></td>}
          <td className="ready-document"><Link to={`/irsaliyeler/${row.note_id}`}>{row.document_number}</Link><small>{row.cargo_description}</small>
            <details className="ready-mobile-details"><summary>Sefer bilgileri</summary>
              <small>{row.job_number} · {row.vehicle_plate}</small>
              <small>Teslim {deliveryDay.format(new Date(row.delivered_at + "Z"))}</small>
            </details></td>
          <td className="ready-customer">{row.customer_name ?? "—"}</td><td className="ready-delivery">{deliveryDay.format(new Date(row.delivered_at + "Z"))}</td>
          <td className="ready-vehicle">{row.vehicle_plate}<small><Link to={`/seferler/${row.job_id}`}>{row.job_number}</Link></small></td>
          <td className="ready-amount">{row.preview_total === null ? "—" : moneyLabel(row.preview_total)}</td>
          <td className="ready-status">{row.ready ? <span className="status issued">Hazır</span> :
            <span className="status pending-info">Eksik · {row.missing_fields.map(field => missingLabels[field] ?? "Kayıt bilgisi").join(", ")}</span>}</td>
          {editable && <td className="ready-action"><button className="text-button" type="button" disabled={draft.isPending || loadingPage} onClick={() => {
            setPricingId(row.note_id);
            setComposing(false);
          }}>Fiyatlandır</button></td>}
        </tr>)}</tbody>
      </table>
    </div>
    {!rows.length && <p className="empty"><FileCheck2 size={20} />Bu görünümde sefer bulunamadı.</p>}
    <Problem error={draft.error} />
    {editable && pricingRow && <PricingForm key={pricingRow.note_id} initialRow={pricingRow} token={token} onClose={() => setPricingId(undefined)} />}
    {editable && composing && !!selection.length && <form className="billing-inline-form" onSubmit={createDraft}>
      <h2>Fatura taslağı</h2>
      <fieldset className="form-grid three" disabled={draft.isPending}>
        <Input label="Fatura tarihi" name="invoice_date" type="date" defaultValue={todayInIstanbul()} required />
        <Input label="Dönem başlangıcı" name="period_start" type="date" />
        <Input label="Dönem sonu" name="period_end" type="date" />
      </fieldset>
      <div className="form-actions">
        <button className="button" type="button" disabled={draft.isPending} onClick={() => { setComposing(false); draft.reset(); }}>Vazgeç</button>
        <button className="button primary" disabled={draft.isPending || loadingPage}>{draft.isPending ? "Oluşturuluyor…" : "Taslağı oluştur"}</button>
      </div>
    </form>}
  </>;
}

function PricingForm({ initialRow, token, onClose }: { initialRow: ReadyItem; token: string; onClose: () => void }) {
  const [row] = useState(initialRow);
  const cache = useQueryClient();
  const [validation, setValidation] = useState("");
  const [stale, setStale] = useState(false);
  const pricing = useMutation({
    mutationFn: (body: Schema["BulkPricingItem"]) => api("/transport-jobs/bulk-pricing", { method: "POST", body: [body], token }),
    onSuccess: () => { refreshBilling(cache); onClose(); },
    onError: error => {
      if (error instanceof ApiError && error.status === 409) setStale(true);
    },
  });

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pricing.isPending || stale) return;
    const fields = new FormData(event.currentTarget);
    const price = String(fields.get("unit_price")).trim().replace(",", ".");
    const quantity = String(fields.get("billable_quantity")).trim().replace(",", ".");
    if (!/^\d{1,16}(\.\d{1,2})?$/.test(price) || (quantity && !/^\d{1,15}(\.\d{1,3})?$/.test(quantity))) {
      setValidation("Fiyat için en fazla iki, miktar için en fazla üç ondalık hane kullanın.");
      return;
    }
    setValidation("");
    pricing.mutate({
      job_id: row.job_id, row_version: row.row_version,
      price_type: fields.get("price_type") === "PER_TRIP" ? "PER_TRIP" : "PER_UNIT",
      unit_price: price, billable_quantity: quantity || null,
    });
  }

  return <form className="billing-inline-form" onSubmit={save}>
    <h2>Fiyatlandırma · {row.job_number}</h2>
    <Problem error={pricing.error} retry={stale ? () => { refreshBilling(cache); onClose(); } : undefined} />
    {validation && <p className="problem" role="alert">{validation}</p>}
    <fieldset className="form-grid three" disabled={pricing.isPending || stale}>
      <SelectField label="Fiyat tipi" name="price_type" defaultValue={row.price_type}>
        <option value="PER_UNIT">Birim başı</option><option value="PER_TRIP">Sefer başı</option>
      </SelectField>
      <Input label="KDV hariç fiyat (TL)" name="unit_price" inputMode="decimal" defaultValue={row.unit_price ?? ""} required />
      <Input label="Faturalanacak miktar" name="billable_quantity" inputMode="decimal" defaultValue={row.billable_quantity ?? ""} />
    </fieldset>
    <p className="muted">Birim başı fiyatlandırmada miktar boşsa fiili miktar kullanılır.</p>
    <div className="form-actions">
      <button className="button" type="button" disabled={pricing.isPending} onClick={onClose}>Kapat</button>
      <button className="button primary" disabled={pricing.isPending || stale}>Fiyatı kaydet</button>
    </div>
  </form>;
}
