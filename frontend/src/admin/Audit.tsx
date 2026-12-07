import { useQuery } from "@tanstack/react-query";
import { History } from "lucide-react";
import { Navigate, useSearchParams } from "react-router-dom";
import { api, queryString, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { Input, Problem, SelectField } from "../components/ui";

const actions: Record<string, string> = {
  USER_INVITED: "Kullanıcı davet edildi", USER_CREATED: "Kullanıcı oluşturuldu",
  USER_INVITE_RESENT: "Davet yeniden gönderildi", USER_ACTIVATED: "Hesap etkinleştirildi", USER_DEACTIVATED: "Hesap pasifleştirildi",
  USER_ROLE_CHANGED: "Rol değiştirildi", INVITE_ACCEPTED: "Davet kabul edildi", PASSWORD_RESET_REQUESTED: "Parola sıfırlama istendi",
  PASSWORD_RESET_COMPLETED: "Parola sıfırlandı", LOGIN_SUCCEEDED: "Oturum açıldı", LOGIN_FAILED: "Giriş başarısız",
  LOGIN_LOCKED: "Giriş geçici kilitlendi", MFA_FAILED: "Doğrulama kodu hatası", LOGOUT: "Oturum kapatıldı", SESSIONS_REVOKED: "Oturumlar iptal edildi",
  TENANT_PROFILE_UPDATED: "Şirket profili güncellendi", TENANT_LOGO_CHANGED: "Şirket logosu değişti", TENANT_LIMITS_CHANGED: "Şirket sınırları değişti",
  TENANT_DEACTIVATED: "Şirket pasifleştirildi", TENANT_ACTIVATED: "Şirket etkinleştirildi",
  PARTY_CREATED: "Firma kartı açıldı", PARTY_UPDATED: "Firma kartı güncellendi",
  VEHICLE_CREATED: "Araç kartı açıldı", VEHICLE_UPDATED: "Araç kartı güncellendi",
  DRIVER_CREATED: "Şoför kartı açıldı", DRIVER_UPDATED: "Şoför kartı güncellendi",
  SERIES_CREATED: "Koçan tanımlandı", SERIES_DEACTIVATED: "Koçan pasifleştirildi",
  JOB_CREATED: "Sefer açıldı", JOB_UPDATED: "Sefer güncellendi", JOB_DUPLICATED: "Sefer çoğaltıldı", JOB_PRICING_UPDATED: "Sefer fiyatı güncellendi",
  JOB_DELIVERED: "Sefer teslim edildi", JOB_CANCELLED: "Sefer iptal edildi",
  NOTE_ISSUED: "İrsaliye düzenlendi", NOTE_PRINTED: "İrsaliye baskı isteği", NOTE_PRINT_CONFIRMED: "Fiziksel baskı onaylandı", NOTE_CANCELLED: "İrsaliye iptal edildi",
  INVOICE_CREATED: "Fatura taslağı oluşturuldu", INVOICE_ISSUED: "Fatura düzenlendi", INVOICE_CANCELLED: "Fatura iptal edildi",
  INVOICE_EXTERNAL_NUMBER_SET: "Resmî fatura numarası kaydedildi", LEDGER_PAYMENT_RECORDED: "Tahsilat kaydedildi",
  LEDGER_ENTRY_REVERSED: "Cari ters kayıt oluşturuldu", LEDGER_OPENING_RECORDED: "Cari açılış bakiyesi kaydedildi",
  EXPENSE_RECORDED: "Gider kaydedildi", EXPENSE_CANCELLED: "Gider iptal edildi",
};

const entities: Record<string, string> = {
  user: "Kullanıcı", tenant: "Şirket", party: "Firma", vehicle: "Araç", driver: "Şoför",
  note_series: "Koçan", transport_job: "Sefer", transport_note: "İrsaliye", invoice: "Fatura", ledger_entry: "Cari hareket", expense: "Gider",
};
const timestamp = new Intl.DateTimeFormat("tr-TR", {
  dateStyle: "medium", timeStyle: "medium", timeZone: "Europe/Istanbul",
});
const timeOffset = new Intl.DateTimeFormat("en", { timeZone: "Europe/Istanbul", timeZoneName: "longOffset" });

function dayStart(date: string, nextDay = false) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return "";
  const midnight = new Date(date + "T00:00:00Z");
  if (!Number.isFinite(midnight.getTime())) return "";
  if (nextDay) midnight.setUTCDate(midnight.getUTCDate() + 1);
  const offset = timeOffset.formatToParts(midnight).find(part => part.type === "timeZoneName")?.value.slice(3) || "Z";
  return midnight.toISOString().slice(0, 19) + offset;
}

export function Audit() {
  const { user, token } = useOffice();
  const [params, setParams] = useSearchParams();
  const filters = {
    entity: (params.get("entity") ?? "").slice(0, 50), action: (params.get("action") ?? "").slice(0, 50),
    actor: params.get("actor") ?? "", entity_id: params.get("entity_id") ?? "",
    from: params.get("from") ?? "", to: params.get("to") ?? "",
  };
  const pageSize = 25;
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const numeric = (value: string) => /^[1-9]\d{0,9}$/.test(value) ? value : "";
  const query = useQuery({
    queryKey: ["audit-log", filters, page],
    enabled: user.role === "ADMIN",
    queryFn: ({ signal }) => api<Schema["AuditEntryOut"][]>("/audit-log" + queryString({
      entity_type: filters.entity, action: filters.action, actor_user_id: numeric(filters.actor),
      entity_id: numeric(filters.entity_id), since: dayStart(filters.from), until: dayStart(filters.to, true),
      page, page_size: pageSize,
    }), { token, signal }),
  });

  if (user.role !== "ADMIN") return <Navigate to="/" replace />;

  return <>
    <div className="page-heading"><h1>Denetim kayıtları</h1></div>
    <section className="panel">
      <form className="filters audit-filters" key={params.toString()} onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setParams(queryString(Object.fromEntries([...form.entries()].map(([key, value]) => [key, String(value)]))));
      }}>
        <SelectField label="Kayıt türü" name="entity" defaultValue={filters.entity}>
          <option value="">Tümü</option>
          {Object.entries(entities).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </SelectField>
        <SelectField label="İşlem" name="action" defaultValue={filters.action}>
          <option value="">Tümü</option>
          {Object.entries(actions).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </SelectField>
        <Input label="Kullanıcı no" name="actor" inputMode="numeric" pattern="[1-9][0-9]{0,9}" defaultValue={filters.actor} />
        <Input label="Kayıt no" name="entity_id" inputMode="numeric" pattern="[1-9][0-9]{0,9}" defaultValue={filters.entity_id} />
        <Input label="Başlangıç günü" name="from" type="date" defaultValue={filters.from} />
        <Input label="Bitiş günü" name="to" type="date" defaultValue={filters.to} min={filters.from || undefined} />
        <button className="button">Filtrele</button>
      </form>
      <Problem error={query.error} retry={() => void query.refetch()} />
      {query.isPending && <p className="empty" role="status">Denetim kayıtları yükleniyor…</p>}
      {query.data && <>
        <div className="table-scroll" role="region" tabIndex={0} aria-label="Denetim kayıtları tablosu">
          <table>
            <thead><tr><th>Zaman (Türkiye)</th><th>İşlemi yapan</th><th>İşlem</th><th>Kayıt</th><th>Ayrıntı</th></tr></thead>
            <tbody>{query.data.data.map(entry => <tr key={entry.id}>
              <td>{timestamp.format(new Date(entry.occurred_at + "Z"))}</td>
              <td>{entry.actor_name ?? entry.actor_email ?? "Sistem"}{entry.actor_name && entry.actor_email && <small>{entry.actor_email}</small>}
                {entry.actor_user_id && <small>Kullanıcı no {entry.actor_user_id}</small>}</td>
              <td>{actions[entry.action] ?? entry.action}</td>
              <td>{entities[entry.entity_type] ?? entry.entity_type}{entry.entity_id && <small>Kayıt no {entry.entity_id}</small>}</td>
              <td><AuditDetails entry={entry} /></td>
            </tr>)}</tbody>
          </table>
        </div>
        {!query.data.data.length && <p className="empty"><History size={20} />Filtrelere uyan denetim kaydı bulunamadı.</p>}
        <Pagination page={page} pageSize={pageSize} total={query.data.meta?.total ?? query.data.data.length}
          onPage={next => setParams(queryString({ ...filters, page: next }))} />
      </>}
    </section>
  </>;
}

function AuditDetails({ entry }: { entry: Schema["AuditEntryOut"] }) {
  if (!entry.changes && !entry.request_id && !entry.ip) return "—";
  return <details className="audit-details">
    <summary className="text-button">Ayrıntıyı göster</summary>
    <dl>
      {entry.request_id && <div><dt>İstek kodu</dt><dd>{entry.request_id}</dd></div>}
      {entry.ip && <div><dt>IP adresi</dt><dd>{entry.ip}</dd></div>}
    </dl>
    {entry.changes && <pre aria-label="Değişiklik kaydı">{JSON.stringify(entry.changes, null, 2)}</pre>}
  </details>;
}
