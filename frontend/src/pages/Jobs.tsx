import { useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Truck } from "lucide-react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, queryString, type Schema } from "../api/client";
import { canReadExpenses, canReadInvoices, useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { dateLabel, Input, Problem } from "../components/ui";

type Job = Schema["JobOut"];
const statuses = {
  DRAFT: "Taslak",
  DISPATCHED: "Sevk edildi",
  DELIVERED: "Teslim edildi",
  CANCELLED: "İptal",
} satisfies Record<Job["execution_status"], string>;
const tabs = [
  ["", "Tümü"], ["DISPATCHED", "Sevkte"], ["DELIVERED", "Teslim edilen"],
  ["DRAFT", "Taslak"], ["CANCELLED", "İptal"],
] as const;
const pageSize = 25;

function JobStatus({ status }: { status: Job["execution_status"] }) {
  const tone = { DRAFT: "", DISPATCHED: "dispatched", DELIVERED: "issued", CANCELLED: "cancelled" }[status];
  return <span className={`status ${tone}`}>{statuses[status]}</span>;
}

export function Jobs() {
  const { token } = useOffice();
  const [params, setParams] = useSearchParams();
  const [previewId, setPreviewId] = useState<number>();
  const selected = params.get("status") ?? "";
  const status = Object.hasOwn(statuses, selected) ? selected : "";
  const q = (params.get("q") ?? "").trim().slice(0, 100);
  const delivered_from = params.get("delivered_from") ?? "";
  const delivered_to = params.get("delivered_to") ?? "";
  const filters = { status, q, delivered_from, delivered_to };
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const jobs = useQuery({
    queryKey: ["jobs", filters, page],
    queryFn: ({ signal }) => api<Job[]>("/transport-jobs" + queryString({ ...filters, page, page_size: pageSize }), { token, signal }),
  });

  const preview = jobs.data?.data.find(job => job.id === previewId);
  return <>
    <div className="page-heading"><h1>Seferler</h1></div>
    <div className={`dispatch-workspace ${preview ? "has-preview" : ""}`}><section className="panel">
      <nav className="tabs job-tabs" aria-label="Sefer durumları">
        {tabs.map(([value, label]) => <Link key={value} aria-current={status === value ? "page" : undefined}
          to={"/seferler" + queryString({ status: value, q })}>{label}</Link>)}
      </nav>
      <form className="filters" key={q + status + delivered_from + delivered_to} onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setParams(queryString({
          status, q: String(form.get("q") ?? "").trim(),
          delivered_from: String(form.get("delivered_from") ?? ""),
          delivered_to: String(form.get("delivered_to") ?? ""),
        }));
      }}>
        <Input name="q" type="search" label="Sefer no, yük veya referans" defaultValue={q} maxLength={100} />
        {status === "DELIVERED" && <>
          <Input name="delivered_from" label="Teslim başlangıcı" type="date" defaultValue={delivered_from} />
          <Input name="delivered_to" label="Teslim sonu" type="date" defaultValue={delivered_to} />
        </>}
        <button className="button">Filtrele</button>
      </form>
      <Problem error={jobs.error} retry={() => void jobs.refetch()} />
      {jobs.isPending && <p className="empty" role="status">Seferler yükleniyor…</p>}
      {jobs.data && <>
        <div className="table-scroll" role="region" aria-label="Sefer tablosu" tabIndex={0}>
          <table>
            <thead><tr><th>Sefer no</th><th>Müşteri</th><th>Plaka</th><th>Yük</th><th>Planlanan tarih</th><th>Durum</th><th></th></tr></thead>
            <tbody>{jobs.data.data.map(job => <tr key={job.id}>
              <td><Link to={String(job.id)}>{job.job_number}</Link></td>
              <td>{job.customer_name ?? "—"}</td><td>{job.vehicle_plate ?? "—"}</td><td>{job.cargo_description ?? "—"}</td>
              <td>{dateLabel(job.planned_date)}</td><td><JobStatus status={job.execution_status} /></td>
              <td><button type="button" className="text-button" aria-label={`${job.job_number} önizleme`}
                aria-pressed={previewId === job.id} onClick={() => setPreviewId(previewId === job.id ? undefined : job.id)}>Önizle</button></td>
            </tr>)}</tbody>
          </table>
        </div>
        {!jobs.data.data.length && <p className="empty"><Truck size={20} />Bu görünümde sefer bulunamadı.</p>}
        <Pagination page={page} pageSize={pageSize} total={jobs.data.meta?.total ?? jobs.data.data.length}
          onPage={next => setParams(queryString({ ...filters, page: next }))} />
      </>}
    </section>
    {preview && <JobPreview key={preview.id} job={preview} onClose={() => setPreviewId(undefined)} />}
    </div>
  </>;
}

function JobPreview({ job, onClose }: { job: Job; onClose: () => void }) {
  const { token, user, canWrite, canManageTransport } = useOffice();
  const canHaveNote = job.execution_status === "DISPATCHED" || job.execution_status === "DELIVERED";
  const documents = useQuery({
    queryKey: ["notes", "job", job.id],
    enabled: canHaveNote,
    queryFn: ({ signal }) => api<Schema["NoteSummary"][]>(`/transport-notes?job_id=${job.id}&status=ISSUED&page_size=1`,
      { token, signal }).then(result => result.data),
  });
  const noteId = documents.data?.[0]?.id;
  const note = useQuery({
    queryKey: ["note", String(noteId)],
    enabled: !!noteId,
    queryFn: ({ signal }) => api<Schema["NoteDetail"]>(`/transport-notes/${noteId}`, { token, signal }).then(result => result.data),
  });
  const confirmed = note.data?.events.some(event =>
    event.event_type === "PRINT_CONFIRMED" && event.detail === String(note.data?.print_count),
  );
  let action = <Link className="button primary" to={`/seferler/${job.id}`}>Sefer detayı</Link>;
  if (job.execution_status === "DRAFT" && canWrite) {
    action = <Link className="button primary" to={`/irsaliyeler/taslak/${job.id}`}>Taslağı aç</Link>;
  } else if (job.execution_status === "DISPATCHED" && noteId && note.data && !confirmed && canWrite) {
    action = <Link className="button primary" to={`/print/notes/${noteId}`}>Matbu baskıya geç</Link>;
  } else if (job.execution_status === "DISPATCHED" && canManageTransport) {
    action = <Link className="button primary" to={`/seferler/${job.id}`}>Teslimatı kaydet</Link>;
  } else if (job.execution_status === "DELIVERED" && job.invoicing_status === "UNBILLED" && canReadInvoices(user.role)) {
    action = <Link className="button primary" to="/faturalar">Faturalama havuzunu aç</Link>;
  }

  return <aside className="panel form-section dispatch-preview" aria-label="Seçili sefer">
    <div className="page-heading">
      <div><p>{job.job_number}</p><h2>{job.customer_name ?? "Müşteri seçilmemiş"}</h2></div>
      <button type="button" className="text-button" onClick={onClose}>Kapat</button>
    </div>
    <dl className="detail-grid">
      <div><dt>Durum</dt><dd><JobStatus status={job.execution_status} /></dd></div>
      <div><dt>Plaka</dt><dd>{job.vehicle_plate ?? "—"}</dd></div>
      {documents.data?.[0] && <div><dt>İrsaliye</dt><dd><Link className="inline-link" to={`/irsaliyeler/${noteId}`}>
        {documents.data[0].document_number}</Link></dd></div>}
      {note.data && <div><dt>Matbu baskı</dt><dd>{confirmed ? "Onaylandı" : note.data.print_count > 0 ? "Onay bekliyor" : "Baskı bekliyor"}</dd></div>}
    </dl>
    <Problem error={documents.error ?? note.error} />
    <div className="form-actions">{action}</div>
  </aside>;
}

const deliveredTime = new Intl.DateTimeFormat("tr-TR", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Istanbul",
});
const istanbulOffset = new Intl.DateTimeFormat("en", {
  timeZone: "Europe/Istanbul", timeZoneName: "longOffset",
});

export function JobDetail() {
  const { token, canWrite, canManageTransport, user } = useOffice();
  const { id } = useParams();
  const validId = /^\d+$/.test(id ?? "");
  const job = useQuery({
    queryKey: ["job", id],
    enabled: validId,
    queryFn: ({ signal }) => api<Job>("/transport-jobs/" + id, { token, signal }).then(result => result.data),
  });
  const record = job.data;

  return <>
    <Link className="back-link" to="/seferler"><ArrowLeft size={16} /> Seferler</Link>
    <div className="page-heading">
      <div><h1>{record?.job_number ?? "Sefer"}</h1>
        {record && <p role="status"><JobStatus status={record.execution_status} /></p>}</div>
      {record && <div className="heading-actions">
        {canReadExpenses(user.role) && <Link className="button" to={`/giderler?job_id=${record.id}`}>Sefer giderleri</Link>}
        {record.execution_status === "DRAFT" && canWrite &&
          <Link className="button primary" to={`/irsaliyeler/taslak/${record.id}`}>Taslağı düzenle</Link>}
      </div>}
    </div>
    {!validId && <p>Sefer bulunamadı.</p>}
    {validId && job.isPending && <p role="status">Sefer yükleniyor…</p>}
    <Problem error={job.error} retry={() => void job.refetch()} />
    {record && <div className="job-details">
      <section className="panel form-section">
        <h2>Sefer bilgileri</h2>
        <dl className="detail-grid">
          {[
            ["Müşteri", record.customer_name], ["Planlanan tarih", dateLabel(record.planned_date)],
            ["Yükleme adresi", record.origin_address], ["Teslimat adresi", record.destination_address],
            ["Araç plakası", record.vehicle_plate], ["Şoför", record.driver_name], ["Malın cinsi", record.cargo_description],
            ["Teslim zamanı", record.delivered_at && deliveredTime.format(new Date(record.delivered_at + "Z"))],
          ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? "—"}</dd></div>)}
        </dl>
      </section>
      {(canWrite || canManageTransport) && <JobActions key={record.id} record={record} token={token}
        canDuplicate={canWrite} canCancel={canManageTransport && (record.execution_status === "DRAFT" || record.execution_status === "DISPATCHED") && record.invoicing_status !== "INVOICED"} />}
      {record.execution_status === "DISPATCHED" && canManageTransport &&
        <DeliveryForm key={record.id} job={record} token={token} />}
    </div>}
  </>;
}

function DeliveryForm({ job, token }: { job: Job; token: string }) {
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<unknown>();
  const submitting = useRef(false);
  const cache = useQueryClient();

  async function deliver(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current) return;
    const localTime = String(new FormData(event.currentTarget).get("delivered_at") ?? "");
    const body: Schema["DeliverJobRequest"] = {};
    if (localTime) {
      // Interpret the form value in Istanbul even if the operator's device is in another zone.
      const parts = istanbulOffset.formatToParts(new Date(localTime + "Z"));
      const offset = parts.find(part => part.type === "timeZoneName")?.value.slice(3) || "Z";
      body.delivered_at = localTime + ":00" + offset;
    }

    submitting.current = true;
    setSaving(true);
    setFailure(undefined);
    const key = ["job", String(job.id)];
    try {
      const { data } = await api<Job>(`/transport-jobs/${job.id}/deliver`, { method: "POST", body, token });
      await cache.cancelQueries({ queryKey: key });
      cache.setQueryData(key, data);
      await Promise.all([
        cache.invalidateQueries({ queryKey: ["jobs"] }),
        cache.invalidateQueries({ queryKey: ["invoice-ready"] }),
        cache.invalidateQueries({ queryKey: ["dashboard"] }),
      ]);
    } catch (error) {
      setFailure(error);
      // A concurrent update or an interrupted response can leave the local status stale.
      if (!(error instanceof ApiError) || error.status === 409 || error.status >= 500) {
        void cache.invalidateQueries({ queryKey: key });
        void cache.invalidateQueries({ queryKey: ["jobs"] });
        void cache.invalidateQueries({ queryKey: ["invoice-ready"] });
        void cache.invalidateQueries({ queryKey: ["dashboard"] });
      }
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  }

  return <section className="panel form-section delivery-panel">
    <h2>Teslimat</h2>
    {!open ? <button className="button primary" onClick={() => setOpen(true)}><CheckCircle2 size={16} /> Teslimatı kaydet</button> :
      <form className="delivery-form" onSubmit={deliver}>
        <p className="muted">Teslim kaydedildikten sonra sefer ve irsaliye iptal edilemez.</p>
        <Problem error={failure} />
        <Input name="delivered_at" label="Teslim zamanı (Türkiye saati)" type="datetime-local" disabled={saving}
          aria-describedby="delivery-time-hint" />
        <p id="delivery-time-hint" className="muted">Boş bırakırsanız kayıt anı kullanılır.</p>
        <div className="form-actions">
          <button className="button" type="button" disabled={saving} onClick={() => { setFailure(undefined); setOpen(false); }}>Vazgeç</button>
          <button className="button primary" disabled={saving}>{saving ? "Kaydediliyor…" : "Teslimatı onayla"}</button>
        </div>
      </form>}
  </section>;
}


function JobActions({ record, token, canDuplicate, canCancel }: {
  record: Job; token: string; canDuplicate: boolean; canCancel: boolean;
}) {
  const [confirm, setConfirm] = useState(false);
  const cache = useQueryClient();
  const navigate = useNavigate();
  const action = useMutation({
    mutationFn: ({ kind, reason }: { kind: "cancel" | "duplicate"; reason?: string }) =>
      api<Job>(`/transport-jobs/${record.id}/${kind}`, {
        method: "POST", token, body: kind === "cancel" ? { reason } : undefined,
      }),
    onSuccess: async ({ data }, { kind }) => {
      const key = ["job", String(data.id)];
      await cache.cancelQueries({ queryKey: key });
      cache.setQueryData(key, data);
      for (const key of ["jobs", "notes", "note", "dashboard", "invoice-ready"]) {
        void cache.invalidateQueries({ queryKey: [key] });
      }
      setConfirm(false);
      if (kind === "duplicate") navigate(`/irsaliyeler/taslak/${data.id}`);
    },
  });
  return <section className="panel form-section">
    <h2>Sefer işlemleri</h2>
    <Problem error={action.error} />
    {confirm && canCancel ? <form className="delivery-form" onSubmit={event => {
      event.preventDefault();
      const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
      if (reason && !action.isPending) action.mutate({ kind: "cancel", reason });
    }}>
      {record.execution_status === "DISPATCHED" && <p>Seferle birlikte aktif irsaliye de iptal edilir.</p>}
      <Input label="İptal gerekçesi" name="reason" maxLength={500} required disabled={action.isPending} />
      <div className="form-actions">
        <button type="button" className="button" disabled={action.isPending} onClick={() => setConfirm(false)}>Vazgeç</button>
        <button className="button danger" disabled={action.isPending}>Sefer iptalini onayla</button>
      </div>
    </form> : <div className="heading-actions">
      {canDuplicate && <button className="button" disabled={action.isPending} onClick={() => action.mutate({ kind: "duplicate" })}>Taslak olarak çoğalt</button>}
      {canCancel && <button className="button" disabled={action.isPending} onClick={() => setConfirm(true)}>Seferi iptal et</button>}
    </div>}
  </section>;
}
