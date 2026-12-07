import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FileText, Plus, Printer } from "lucide-react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, queryString, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { dateLabel, Input, Problem, SelectField } from "../components/ui";

const pageSize = 25;
const units = { TON: "ton", KG: "kg", PIECE: "adet", PALLET: "palet", M3: "m³" };

export function Notes() {
  const { token, canWrite } = useOffice();
  const [params, setParams] = useSearchParams();
  const drafts = params.get("view") === "drafts";
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const q = (params.get("q") ?? "").slice(0, 100);
  const status = params.get("status") ?? "";
  const query = useQuery({
    queryKey: ["notes", drafts, page, q, status],
    queryFn: ({ signal }) => drafts
      ? api<(Schema["JobOut"] | Schema["NoteSummary"])[]>("/transport-jobs" + queryString({ page, page_size: pageSize, q, status: "DRAFT" }), { token, signal })
      : api<(Schema["JobOut"] | Schema["NoteSummary"])[]>("/transport-notes" + queryString({ page, page_size: pageSize, q, status }), { token, signal }),
  });

  return <>
    <div className="page-heading">
      <h1>İrsaliyeler</h1>
      {canWrite && <Link className="button primary" to="/irsaliyeler/yeni"><Plus size={17} /> Yeni irsaliye</Link>}
    </div>
    <section className="panel">
      <nav className="tabs" aria-label="İrsaliye görünümleri">
        <Link aria-current={drafts ? undefined : "page"} to="/irsaliyeler">Düzenlenen belgeler</Link>
        <Link aria-current={drafts ? "page" : undefined} to="/irsaliyeler?view=drafts">Taslak seferler</Link>
      </nav>
      <form className="filters" key={params.toString()} onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const next = new URLSearchParams(drafts ? { view: "drafts" } : {});
        const search = String(form.get("q") ?? "").trim();
        if (search) next.set("q", search);
        if (form.get("status")) next.set("status", String(form.get("status")));
        setParams(next);
      }}>
        <Input name="q" type="search" label={drafts ? "Sefer no, yük veya referans" : "Belge no, firma veya plaka"} defaultValue={q} maxLength={100} />
        {!drafts && <SelectField name="status" label="Durum" defaultValue={status}>
          <option value="">Tümü</option><option value="ISSUED">Düzenlendi</option><option value="CANCELLED">İptal</option>
        </SelectField>}
        <button className="button">Filtrele</button>
      </form>
      <Problem error={query.error} retry={() => void query.refetch()} />
      {query.isPending ? <p className="empty" role="status">Kayıtlar yükleniyor…</p> : query.data && <>
        <div className="table-scroll" tabIndex={0} role="region" aria-label={drafts ? "Taslak sefer tablosu" : "İrsaliye tablosu"}>
          <table>
            <thead><tr>
              <th>{drafts ? "Sefer no" : "Belge no"}</th><th>{drafts ? "Planlanan tarih" : "Düzenleme tarihi"}</th>
              <th>{drafts ? "Müşteri" : "Gönderen / Alıcı"}</th><th>Plaka</th><th>Yük</th><th>Durum</th>
            </tr></thead>
            <tbody>{query.data.data.map(row => "document_number" in row ? <tr key={row.id}>
              <td><Link to={String(row.id)}>{row.document_number}</Link></td><td>{dateLabel(row.issue_date)}</td>
              <td>{row.shipper_title}<small>{row.receiver_title}</small></td><td>{row.vehicle_plate}</td>
              <td>{row.cargo_description}</td><td><span className={`status ${row.status === "CANCELLED" ? "cancelled" : "issued"}`}>{row.status === "ISSUED" ? "Düzenlendi" : "İptal"}</span></td>
            </tr> : <tr key={row.id}>
              <td>{canWrite ? <Link to={`taslak/${row.id}`}>{row.job_number}</Link> : row.job_number}</td>
              <td>{dateLabel(row.planned_date)}</td><td>{row.customer_name ?? "—"}</td><td>{row.vehicle_plate ?? "—"}</td>
              <td>{row.cargo_description ?? "—"}</td><td><span className="status">Taslak</span></td>
            </tr>)}</tbody>
          </table>
        </div>
        {!query.data.data.length && <div className="empty"><FileText size={20} />{q || status ? "Filtrelere uyan kayıt bulunamadı." : "Bu görünümde henüz kayıt yok."}</div>}
        <Pagination page={page} pageSize={pageSize} total={query.data.meta?.total ?? query.data.data.length}
          onPage={next => setParams({ ...Object.fromEntries(params), page: String(next) })} />
      </>}
    </section>
  </>;
}

export function NoteDetail() {
  const { token, canWrite, canManageTransport } = useOffice();
  const { id } = useParams();
  const note = useQuery({
    queryKey: ["note", id],
    enabled: /^\d+$/.test(id ?? ""),
    queryFn: ({ signal }) => api<Schema["NoteDetail"]>("/transport-notes/" + id, { token, signal }).then(r => r.data),
  });
  const record = note.data;
  const snapshot = record?.snapshot;
  return <>
    <Link className="back-link" to="/irsaliyeler"><ArrowLeft size={16} /> İrsaliyeler</Link>
    <div className="page-heading"><div><h1>{note.data?.document_number ?? "İrsaliye"}</h1>
      {note.data && <p>{dateLabel(note.data.issue_date)} · {note.data.status === "ISSUED" ? "Düzenlendi" : "İptal"}</p>}
    </div>
      {canWrite && record?.status === "ISSUED" && <Link className="button primary" to={`/print/notes/${id}`}><Printer size={16} /> Matbu baskı</Link>}
    </div>
    {!/^\d+$/.test(id ?? "") && <p>İrsaliye bulunamadı.</p>}
    {note.isFetching && !note.data && <p role="status">İrsaliye yükleniyor…</p>}
    <Problem error={note.error} retry={() => void note.refetch()} />
    {record && snapshot && <section className="panel form-section"><h2>Belge bilgileri</h2>
      <dl className="detail-grid">
        {([
          ["Sefer no", <Link className="inline-link" to={`/seferler/${record.job_id}`}>{record.job_number}</Link>], ["Günlük sıra", record.daily_sequence], ["Gönderen", snapshot.shipper_title],
          ["Alıcı", snapshot.receiver_title], ["Çıkış", snapshot.origin], ["Varış", snapshot.destination],
          ["Araç", snapshot.vehicle_plate], ["Şoför", snapshot.driver_name],
          ["Malın cinsi", snapshot.cargo_description], ["Miktar", `${snapshot.quantity} ${units[snapshot.unit]}`],
        ] as const).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
    </section>}
    {record && <section className="panel form-section note-history">
      <h2>İrsaliye geçmişi</h2>
      {record.events.length ? <ol>{record.events.map(event => <li key={event.id}>
        <strong>{eventTitles[event.event_type] ?? event.event_type}</strong>
        <span>{eventTime.format(new Date(event.occurred_at + "Z"))} · Kullanıcı {event.user_id}</span>
        {event.detail && <small>{event.event_type === "PRINT_CONFIRMED" ? `Baskı isteği ${event.detail}` : event.detail}</small>}
      </li>)}</ol> : <p>Olay kaydı bulunamadı.</p>}
    </section>}
    {record?.status === "ISSUED" && canManageTransport && <CancelNote key={record.id} record={record} token={token} />}
  </>;
}

const eventTitles: Record<string, string> = {
  ISSUED: "İrsaliye düzenlendi", PRINTED: "Baskı isteği", REPRINTED: "Yeniden baskı isteği",
  PRINT_CONFIRMED: "Fiziksel baskı onaylandı", CANCELLED: "İrsaliye iptal edildi",
};
const eventTime = new Intl.DateTimeFormat("tr-TR", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Istanbul",
});

function CancelNote({ record, token }: { record: Schema["NoteDetail"]; token: string }) {
  const [open, setOpen] = useState(false);
  const cache = useQueryClient();
  const navigate = useNavigate();
  const cancel = useMutation({
    mutationFn: (reason: string) => api<Schema["NoteOut"]>(`/transport-notes/${record.id}/cancel`, {
      method: "POST", token, body: { reason_code: "WRONG_DATA", reason_text: reason || null } satisfies Schema["CancelNoteRequest"],
    }),
    onSuccess: () => {
      for (const key of ["jobs", "job", "notes", "note", "dashboard", "invoice-ready"]) {
        void cache.invalidateQueries({ queryKey: [key] });
      }
      navigate(`/irsaliyeler/taslak/${record.job_id}`);
    },
  });
  return <section className="panel form-section note-history">
    <h2>Yanlış bilgiyle düzenlenen irsaliye</h2>
    {!open ? <button className="button" onClick={() => setOpen(true)}>İrsaliyeyi iptal et</button> :
      <form className="delivery-form" onSubmit={event => {
        event.preventDefault();
        if (!cancel.isPending) cancel.mutate(String(new FormData(event.currentTarget).get("reason") ?? "").trim());
      }}>
        <p>Belge numarası iptal edilir ve sefer taslağa döner.</p>
        <Input label="İptal açıklaması" name="reason" maxLength={500} disabled={cancel.isPending} />
        <Problem error={cancel.error} />
        <div className="form-actions">
          <button className="button" type="button" disabled={cancel.isPending} onClick={() => setOpen(false)}>Vazgeç</button>
          <button className="button danger" disabled={cancel.isPending}>İrsaliye iptalini onayla</button>
        </div>
      </form>}
  </section>;
}
