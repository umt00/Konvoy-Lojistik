import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, UsersRound } from "lucide-react";
import { Navigate } from "react-router-dom";
import { api, ApiError, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { Input, Problem, SelectField } from "../components/ui";
import { roles } from "./roles";

type User = Schema["UserSummary"];
type UserAction = { kind: "invite" } | { kind: "role" | "activate" | "deactivate"; member: User };
const statuses = { active: "Aktif", invited: "Davet bekliyor", inactive: "Pasif" };
const titles = { invite: "Çalışan davet et", role: "Rolü değiştir", activate: "Kullanıcıyı etkinleştir", deactivate: "Kullanıcıyı pasifleştir" };

export function Users() {
  const { user, token } = useOffice();
  const cache = useQueryClient();
  const [action, setAction] = useState<UserAction>();
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("");
  const [deadlines, setDeadlines] = useState<Record<number, number>>({});
  const [clock, setClock] = useState(0);
  const query = useQuery({
    queryKey: ["users"],
    enabled: user.role === "ADMIN",
    queryFn: ({ signal }) => api<User[]>("/users", { token, signal }).then(response => response.data),
  });

  function setCooldown(id: number, seconds: number) {
    const now = Date.now();
    setClock(now);
    setDeadlines(current => ({ ...current, [id]: now + seconds * 1000 }));
  }

  const activeCooldown = Object.values(deadlines).some(deadline => deadline > clock);
  useEffect(() => {
    if (!activeCooldown) return;
    const timer = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [activeCooldown]);

  function refresh() {
    void cache.invalidateQueries({ queryKey: ["users"] });
    void cache.invalidateQueries({ queryKey: ["audit-log"] });
  }

  const resend = useMutation({
    mutationFn: (id: number) => api<Schema["InviteResultData"]>(`/users/${id}/resend-invite`, { method: "POST", token }),
    onSuccess: ({ data }) => {
      const seconds = Math.max(data.sent ? 60 : 0, data.retry_after_seconds);
      setCooldown(data.user.id, seconds);
      setNotice(data.sent ? "Yeni davet e-postası gönderim için sıraya alındı." : `Yeni davet için ${seconds} saniye bekleyin.`);
      refresh();
    },
    onError: refresh,
  });

  const save = useMutation({
    mutationFn: async (fields: FormData) => {
      if (!action) return;
      if (action.kind === "invite") {
        const role = String(fields.get("role")) as Schema["Role"];
        const body: Schema["UserInviteRequest"] = {
          full_name: String(fields.get("name") ?? "").trim(),
          email: String(fields.get("email") ?? "").trim(), role,
        };
        const { data } = await api<Schema["InviteResultData"]>("/users", { method: "POST", body, token });
        setCooldown(data.user.id, Math.max(data.sent ? 60 : 0, data.retry_after_seconds));
        return data.sent ? "Kullanıcı daveti e-posta gönderim sırasına alındı." : "Davet kaydedildi. Gönderim durumunu kontrol edin.";
      }
      const base = `/users/${action.member.id}`;
      if (action.kind === "role") {
        const role = String(fields.get("role")) as Schema["Role"];
        if (role === action.member.role) return "Kullanıcının rolü zaten bu şekilde ayarlı.";
        await api<User>(base + "/role", { method: "PATCH", body: { role }, token });
        return "Kullanıcının rolü güncellendi.";
      }
      await api<User>(base + "/" + action.kind, { method: "POST", token });
      return action.kind === "activate" ? "Kullanıcı etkinleştirildi." :
        action.member.status === "invited" ? "Bekleyen davet iptal edildi." : "Kullanıcı pasifleştirildi.";
    },
    onSuccess: message => {
      setNotice(message ?? "");
      setAction(undefined);
      refresh();
    },
    onError: error => {
      if (!(error instanceof ApiError) || error.status === 409 || error.status >= 500) refresh();
    },
  });

  if (user.role !== "ADMIN") return <Navigate to="/" replace />;
  const needle = search.trim().toLocaleLowerCase("tr-TR");
  const visible = (query.data ?? []).filter(member =>
    (!filter || member.status === filter) && (!needle ||
      member.full_name.toLocaleLowerCase("tr-TR").includes(needle) || member.email.toLowerCase().includes(search.trim().toLowerCase())),
  );

  function open(next?: UserAction) {
    setNotice("");
    save.reset();
    resend.reset();
    setAction(next);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!save.isPending && action) save.mutate(new FormData(event.currentTarget));
  }

  return <>
    <div className="page-heading">
      <h1>Kullanıcılar</h1>
      <button className="button primary" disabled={!!action || resend.isPending} onClick={() => open({ kind: "invite" })}>
        <Plus size={16} /> Çalışan davet et
      </button>
    </div>
    {notice && <p className="ledger-notice" role="status">{notice}</p>}
    {action && <form className="panel form-section admin-form" onSubmit={submit}>
      <h2>{titles[action.kind]}</h2>
      {"member" in action && <p className="muted">{action.member.full_name} · {action.member.email}</p>}
      <Problem error={save.error} />
      {action.kind === "deactivate" && <p>
        {action.member.status === "invited" ? "Bekleyen davet bağlantısı geçersiz olur." : "Kullanıcının mevcut oturumları kapanır."}
      </p>}
      {action.kind === "role" && <p>Rol değişirse kullanıcı yeniden giriş yapar.</p>}
      <fieldset className="form-grid" disabled={save.isPending}>
        {action.kind === "invite" && <>
          <Input label="Ad soyad" name="name" required maxLength={150} />
          <Input label="E-posta" name="email" type="email" required />
        </>}
        {(action.kind === "invite" || action.kind === "role") && <SelectField label="Rol" name="role"
          defaultValue={action.kind === "role" ? action.member.role : "VIEWER"}>
          {Object.entries(roles).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </SelectField>}
      </fieldset>
      <div className="form-actions">
        <button className="button" type="button" disabled={save.isPending} onClick={() => open()}>Vazgeç</button>
        <button className="button primary" disabled={save.isPending}>{save.isPending ? "Kaydediliyor…" :
          action.kind === "invite" ? "Daveti gönder" : "İşlemi onayla"}</button>
      </div>
    </form>}
    <section className="panel">
      <div className="filters">
        <Input label="Ad veya e-posta" type="search" value={search} onChange={event => setSearch(event.target.value)} />
        <SelectField label="Durum" value={filter} onChange={event => setFilter(event.target.value)}>
          <option value="">Tümü</option>
          {Object.entries(statuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </SelectField>
      </div>
      <Problem error={query.error} retry={() => void query.refetch()} />
      <Problem error={resend.error} />
      {query.isPending && <p className="empty" role="status">Kullanıcılar yükleniyor…</p>}
      {query.data && <>
        <div className="table-scroll" role="region" tabIndex={0} aria-label="Kullanıcı tablosu">
          <table>
            <thead><tr><th>Kullanıcı</th><th>Rol</th><th>Durum</th><th>İşlemler</th></tr></thead>
            <tbody>{visible.map(member => {
              const seconds = Math.max(0, Math.ceil(((deadlines[member.id] ?? 0) - clock) / 1000));
              const disabled = !!action || resend.isPending;
              return <tr key={member.id}>
                <td>{member.full_name}<small>{member.email}</small></td>
                <td>{roles[member.role]}</td><td><span className={`status ${member.status === "active" ? "issued" : member.status === "invited" ? "pending-info" : ""}`}>
                  {statuses[member.status]}</span></td>
                <td>{member.id === user.id ? <span className="muted">Sizin hesabınız</span> : <div className="admin-row-actions">
                  <button className="text-button" disabled={disabled} onClick={() => open({ kind: "role", member })}>Rolü değiştir</button>
                  {member.status === "invited" && <button className="text-button" disabled={disabled || seconds > 0}
                    onClick={() => { setNotice(""); resend.mutate(member.id); }}>
                    {seconds ? `Yeniden gönder (${seconds} sn)` : "Daveti yeniden gönder"}
                  </button>}
                  {member.status === "inactive" ?
                    <button className="text-button" disabled={disabled} onClick={() => open({ kind: "activate", member })}>Etkinleştir</button> :
                    <button className="text-button" disabled={disabled} onClick={() => open({ kind: "deactivate", member })}>
                      {member.status === "invited" ? "Daveti iptal et" : "Pasifleştir"}
                    </button>}
                </div>}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>
        {!visible.length && <p className="empty"><UsersRound size={20} />Kullanıcı bulunamadı.</p>}
      </>}
    </section>
  </>;
}
