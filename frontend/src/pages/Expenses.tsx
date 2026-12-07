import { useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Plus, ReceiptText } from "lucide-react";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, queryString, type Schema } from "../api/client";
import { canReadExpenses, useOffice } from "../api/office";
import { ExpenseReference } from "../components/ExpenseReference";
import { useUnsavedChanges } from "../components/useUnsavedChanges";
import { Pagination } from "../components/Pagination";
import { dateLabel, Input, moneyLabel, Problem, SelectField, todayInIstanbul } from "../components/ui";

type Expense = Schema["ExpenseOut"];
const categories = {
  FUEL: "Yakıt", TOLL: "Geçiş ücreti", MAINTENANCE: "Bakım", REPAIR: "Onarım",
  TIRE: "Lastik", DRIVER_ADVANCE: "Şoför avansı", OTHER: "Diğer",
} satisfies Record<Expense["expense_type"], string>;
const pageSize = 25;
const datePattern = /^\d{4}-\d{2}-\d{2}$/;
const idPattern = /^[1-9]\d*$/;


export function Expenses() {
  const { token, user, canWriteExpenses } = useOffice();
  const [params, setParams] = useSearchParams();
  const showCancelled = params.get("include_cancelled") === "true";
  const from = params.get("from") ?? "";
  const to = params.get("to") ?? "";
  const jobId = params.get("job_id") ?? "";
  const job = idPattern.test(jobId) ? jobId : "";
  const currentVehicle = params.get("vehicle_id") ?? "";
  const vehicleFilter = idPattern.test(currentVehicle) ? currentVehicle : "";
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const filters = {
    from: datePattern.test(from) ? from : "", to: datePattern.test(to) ? to : "",
    include_cancelled: showCancelled ? "true" : "", vehicle_id: vehicleFilter, job_id: job,
  };
  const query = useQuery({
    queryKey: ["expenses", filters, page],
    enabled: canReadExpenses(user.role),
    queryFn: ({ signal }) => api<Expense[]>("/expenses" + queryString({ ...filters, page, page_size: pageSize }), { token, signal }),
  });
  if (!canReadExpenses(user.role)) return <Navigate to="/" replace />;

  return <>
    <div className="page-heading">
      <div><h1>Araç giderleri</h1>{job && <p><Link className="inline-link" to={`/seferler/${job}`}>İlgili sefer</Link></p>}</div>
      {canWriteExpenses && <Link className="button primary" to={"/giderler/yeni" + queryString({ sefer: job })}><Plus size={16} /> Yeni gider</Link>}
    </div>
    <section className="panel">
      <ExpenseFilters key={params.toString()} filters={filters} onApply={setParams} />
      <Problem error={query.error} retry={() => void query.refetch()} />
      {query.isPending && <p className="empty" role="status">Giderler yükleniyor…</p>}
      {query.data && <>
        <div className="table-scroll" role="region" aria-label="Araç giderleri tablosu" tabIndex={0}>
          <table>
            <thead><tr><th>Tarih</th><th>Tür</th><th>Plaka</th><th>Sefer</th><th>Fiş / fatura no</th><th>KDV dahil tutar</th><th>Durum</th></tr></thead>
            <tbody>{query.data.data.map(expense => <tr key={expense.id}>
              <td>{dateLabel(expense.expense_date)}</td>
              <td><Link to={String(expense.id)} aria-label={`${categories[expense.expense_type]} gideri, ${expense.vehicle_plate}, ${dateLabel(expense.expense_date)}`}>{categories[expense.expense_type]}</Link></td>
              <td>{expense.vehicle_plate}</td><td>{expense.job_number ?? "—"}</td><td>{expense.document_reference ?? "—"}</td>
              <td>{moneyLabel(expense.amount)}</td>
              <td><span className={`status ${expense.is_cancelled ? "cancelled" : "issued"}`}>{expense.is_cancelled ? "İptal" : "Kayıtlı"}</span>
                {!!expense.warnings.length && <small>Araç eşleşmiyor</small>}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {!query.data.data.length && <p className="empty"><ReceiptText size={20} />Bu görünümde gider bulunamadı.</p>}
        <Pagination page={page} pageSize={pageSize} total={query.data.meta?.total ?? query.data.data.length}
          onPage={next => setParams(queryString({ ...filters, page: next }))} />
      </>}
    </section>
  </>;
}

function ExpenseFilters({ filters, onApply }: {
  filters: { from: string; to: string; include_cancelled: string; vehicle_id: string; job_id: string };
  onApply: (params: string) => void;
}) {
  const [vehicle, setVehicle] = useState(filters.vehicle_id);
  const job = filters.job_id;
  return <form className="filters expense-filters" onSubmit={event => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    onApply(queryString({
      from: String(form.get("from") ?? ""), to: String(form.get("to") ?? ""),
      vehicle_id: vehicle, job_id: job, include_cancelled: form.has("cancelled") ? "true" : "",
    }));
  }}>
    <ExpenseReference kind="vehicle" value={vehicle} onChange={setVehicle} />
    <Input label="Başlangıç tarihi" type="date" name="from" defaultValue={filters.from} />
    <Input label="Bitiş tarihi" type="date" name="to" defaultValue={filters.to} />
    <label className="checkbox-label"><input type="checkbox" name="cancelled" defaultChecked={!!filters.include_cancelled} /> İptalleri göster</label>
    <button className="button">Filtrele</button>
    {job && <Link className="button" to="/giderler">Tüm seferler</Link>}
  </form>;
}

export function ExpenseForm() {
  const { token, canWriteExpenses } = useOffice();
  const [params] = useSearchParams();
  const selectedJob = params.get("sefer") ?? "";
  const [job, setJob] = useState(idPattern.test(selectedJob) ? selectedJob : "");
  const [vehicle, setVehicle] = useState("");
  const [problem, setProblem] = useState<unknown>();
  const [amountError, setAmountError] = useState("");
  const [saving, setSaving] = useState(false);
  const pending = useRef(false);
  const [dirty, setDirty] = useState(false);
  const allowNavigation = useUnsavedChanges(dirty);
  const navigate = useNavigate();
  const cache = useQueryClient();
  const today = todayInIstanbul();

  if (!canWriteExpenses) return <Navigate to="/giderler" replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current) return;
    const form = new FormData(event.currentTarget);
    const amount = String(form.get("amount") ?? "").trim().replace(",", ".");
    setProblem(undefined);
    setAmountError("");
    if (!/^\d{1,16}(\.\d{1,2})?$/.test(amount) || !/[1-9]/.test(amount)) {
      setAmountError("Sıfırdan büyük bir tutar girin. En fazla iki ondalık hane kullanın.");
      return;
    }
    const body: Schema["ExpenseCreate"] = {
      vehicle_id: Number(vehicle), job_id: job ? Number(job) : null,
      expense_date: String(form.get("expense_date")), expense_type: form.get("expense_type") as Expense["expense_type"],
      amount, document_reference: String(form.get("document_reference")).trim() || null,
      description: String(form.get("description")).trim() || null,
    };
    pending.current = true;
    setSaving(true);
    try {
      const { data } = await api<Expense>("/expenses", { method: "POST", body, token });
      cache.setQueryData(["expense", String(data.id)], data);
      void cache.invalidateQueries({ queryKey: ["expenses"] });
      void cache.invalidateQueries({ queryKey: ["dashboard"] });
      allowNavigation();
      navigate(`/giderler/${data.id}`, { replace: true });
    } catch (error) {
      if (error instanceof ApiError && error.details.some(detail => detail.field === "amount")) setAmountError(error.message);
      else setProblem(error);
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  return <>
    <Link className="back-link" to="/giderler"><ArrowLeft size={16} /> Araç giderleri</Link>
    <div className="page-heading"><h1>Yeni gider</h1></div>
    <form className="editor expense-editor" onSubmit={submit} onChange={() => setDirty(true)}>
      <Problem error={problem} />
      <fieldset className="panel form-section" disabled={saving}>
        <h2>Araç ve sefer</h2>
        <div className="form-grid">
          <ExpenseReference kind="vehicle" value={vehicle} onChange={setVehicle} required />
          <ExpenseReference kind="job" value={job} onChange={setJob} />
        </div>
      </fieldset>
      <fieldset className="panel form-section" disabled={saving}>
        <h2>Gider bilgileri</h2>
        <div className="form-grid">
          <SelectField label="Gider türü" name="expense_type" required defaultValue="">
            <option value="">Seçin</option>
            {Object.entries(categories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </SelectField>
          <Input label="Gider tarihi" name="expense_date" type="date" max={today} defaultValue={today} required />
          <Input label="KDV dahil tutar (TL)" name="amount" inputMode="decimal" maxLength={19} required error={amountError}
            onChange={() => { if (amountError) setAmountError(""); }} />
          <Input label="Fiş / fatura no" name="document_reference" maxLength={100} />
          <Input label="Açıklama" name="description" maxLength={500} />
        </div>
      </fieldset>
      <div className="form-actions"><button className="button primary" disabled={saving || !vehicle}>{saving ? "Kaydediliyor…" : "Gideri kaydet"}</button></div>
    </form>
  </>;
}

export function ExpenseDetail() {
  const { token, user, canWriteExpenses } = useOffice();
  const { id } = useParams();
  const validId = idPattern.test(id ?? "");
  const expense = useQuery({
    queryKey: ["expense", id],
    enabled: validId && canReadExpenses(user.role),
    queryFn: ({ signal }) => api<Expense>("/expenses/" + id, { token, signal }).then(response => response.data),
  });
  if (!canReadExpenses(user.role)) return <Navigate to="/" replace />;
  const entry = expense.data;

  return <>
    <Link className="back-link" to="/giderler"><ArrowLeft size={16} /> Araç giderleri</Link>
    <div className="page-heading"><div><h1>{entry ? categories[entry.expense_type] + " gideri" : "Gider detayı"}</h1>
      {entry && <p role="status"><span className={`status ${entry.is_cancelled ? "cancelled" : "issued"}`}>{entry.is_cancelled ? "İptal" : "Kayıtlı"}</span></p>}
    </div></div>
    {!validId && <p>Gider bulunamadı.</p>}
    {validId && expense.isPending && <p role="status">Gider yükleniyor…</p>}
    <Problem error={expense.error} retry={() => void expense.refetch()} />
    {entry && <div className="job-details">
      {!!entry.warnings.length && <aside className="expense-warning" aria-label="Gider uyarıları">
        {entry.warnings.map(warning => <p key={warning.code}>{warning.message}</p>)}
      </aside>}
      <section className="panel form-section">
        <h2>Kayıt bilgileri</h2>
        <dl className="detail-grid">
          {([
            ["Araç plakası", entry.vehicle_plate], ["KDV dahil tutar", moneyLabel(entry.amount)],
            ["Gider tarihi", dateLabel(entry.expense_date)],
            ["Sefer", entry.job_id ? <Link className="inline-link" to={`/seferler/${entry.job_id}`}>{entry.job_number}</Link> : "—"],
            ["Fiş / fatura no", entry.document_reference], ["Açıklama", entry.description],
          ] as const).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? "—"}</dd></div>)}
        </dl>
      </section>
      {canWriteExpenses && !entry.is_cancelled && <CancelExpense key={entry.id} expense={entry} token={token} />}
    </div>}
  </>;
}

function CancelExpense({ expense, token }: { expense: Expense; token: string }) {
  const [open, setOpen] = useState(false);
  const [failure, setFailure] = useState<unknown>();
  const [saving, setSaving] = useState(false);
  const [reason, setReason] = useState("");
  const pending = useRef(false);
  const cache = useQueryClient();

  async function cancel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || !reason.trim()) return;
    pending.current = true;
    setSaving(true);
    setFailure(undefined);
    const key = ["expense", String(expense.id)];
    try {
      const { data } = await api<Expense>(`/expenses/${expense.id}/cancel`, {
        method: "POST", body: { reason: reason.trim() } satisfies Schema["ExpenseCancelRequest"], token,
      });
      await cache.cancelQueries({ queryKey: key });
      cache.setQueryData(key, data);
    } catch (error) {
      setFailure(error);
      if (!(error instanceof ApiError) || error.status === 409 || error.status >= 500) {
        void cache.invalidateQueries({ queryKey: key });
      }
    } finally {
      void cache.invalidateQueries({ queryKey: ["expenses"] });
      void cache.invalidateQueries({ queryKey: ["dashboard"] });
      pending.current = false;
      setSaving(false);
    }
  }

  return <section className="panel form-section delivery-panel">
    <h2>Gider iptali</h2>
    {!open ? <button className="button" onClick={() => setOpen(true)}>Gideri iptal et</button> :
      <form className="delivery-form" onSubmit={cancel}>
        <p className="muted">İptal edilen gider yeniden açılamaz.</p>
        <Problem error={failure} />
        <Input label="İptal gerekçesi" value={reason} onChange={event => setReason(event.target.value)} required maxLength={500} disabled={saving} />
        <div className="form-actions">
          <button className="button" type="button" disabled={saving} onClick={() => { setFailure(undefined); setOpen(false); }}>Vazgeç</button>
          <button className="button danger" disabled={saving || !reason.trim()}>{saving ? "İptal ediliyor…" : "İptali onayla"}</button>
        </div>
      </form>}
  </section>;
}
