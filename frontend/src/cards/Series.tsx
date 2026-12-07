import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { api, ApiError, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { Input, Problem, SelectField } from "../components/ui";

const maxNumber = 2_147_483_646;
type Range = Schema["NoteSeriesOut"];
type Action = { kind: "create" } | { kind: "deactivate"; range: Range };

function sequence(value: number, width: number) {
  return String(value).padStart(width, "0");
}

export function Series() {
  const { token, user } = useOffice();
  const admin = user.role === "ADMIN";
  const cache = useQueryClient();
  const [active, setActive] = useState("");
  const [action, setAction] = useState<Action>();
  const [validation, setValidation] = useState("");
  const query = useQuery({
    queryKey: ["note-series"],
    queryFn: ({ signal }) => api<Range[]>("/note-series", { token, signal }).then(response => response.data),
  });
  const form = useMutation({
    mutationFn: (request: { path: string; body?: Schema["NoteSeriesCreate"] }) =>
      api<Range>(request.path, { method: "POST", token, body: request.body }),
    onSuccess: () => {
      refresh();
      setAction(undefined);
    },
    onError: error => {
      if (!(error instanceof ApiError) || error.status === 409 || error.status >= 500) refresh();
    },
  });

  function refresh() {
    void cache.invalidateQueries({ queryKey: ["note-series"] });
    void cache.invalidateQueries({ queryKey: ["active-series"] });
  }

  function open(next?: Action) {
    setValidation("");
    form.reset();
    setAction(next);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || !admin || form.isPending) return;
    if (action.kind === "deactivate") {
      form.mutate({ path: `/note-series/${action.range.id}/deactivate` });
      return;
    }
    const fields = new FormData(event.currentTarget);
    const start = Number(fields.get("start_number"));
    const end = Number(fields.get("end_number"));
    if (end < start) {
      setValidation("Bitiş numarası başlangıç numarasından küçük olamaz.");
      return;
    }
    setValidation("");
    form.mutate({
      path: "/note-series",
      body: {
        series_code: String(fields.get("series_code")).trim().toUpperCase(),
        start_number: start, end_number: end, number_width: Number(fields.get("number_width")),
        description: String(fields.get("description")).trim() || null,
      },
    });
  }

  const rows = (query.data ?? []).filter(range => !active || String(range.is_active) === active);

  return <>
    <div className="filters card-filters">
      <SelectField label="Durum" value={active} onChange={event => setActive(event.target.value)}>
        <option value="">Tümü</option><option value="true">Aktif</option><option value="false">Pasif</option>
      </SelectField>
      {admin && <button className="button primary card-create" disabled={!!action} onClick={() => open({ kind: "create" })}><Plus size={16} /> Yeni koçan</button>}
    </div>
    {admin && action && <form className="billing-inline-form" onSubmit={submit}>
      <h2>{action.kind === "create" ? "Koçan tanımla" : "Koçanı pasifleştir"}</h2>
      <Problem error={form.error} />
      {validation && <p className="problem" role="alert">{validation}</p>}
      {action.kind === "create" ? <fieldset className="form-grid three" disabled={form.isPending}>
        <Input name="series_code" label="Seri kodu" required maxLength={10} pattern="[A-Za-z0-9]+" />
        <Input name="start_number" label="Başlangıç numarası" type="number" required min={1} max={maxNumber} step={1} />
        <Input name="end_number" label="Bitiş numarası" type="number" required min={1} max={maxNumber} step={1} />
        <Input name="number_width" label="Numara hane sayısı" type="number" required min={1} max={12} step={1} defaultValue={6} />
        <Input name="description" label="Açıklama" maxLength={200} />
      </fieldset> : <p className="muted">
        {action.range.series_code} · {sequence(action.range.start_number, action.range.number_width)}–{sequence(action.range.end_number, action.range.number_width)}
        {" aralığından yeni numara verilmeyecek."}
      </p>}
      <div className="form-actions">
        <button className="button" type="button" onClick={() => open()} disabled={form.isPending}>Vazgeç</button>
        <button className="button primary" disabled={form.isPending}>{form.isPending ? "Kaydediliyor…" :
          action.kind === "create" ? "Koçanı kaydet" : "Pasifleştirmeyi onayla"}</button>
      </div>
    </form>}
    <Problem error={query.error} retry={() => void query.refetch()} />
    {query.isPending && <p className="empty" role="status">Koçanlar yükleniyor…</p>}
    {query.data && <>
      <div className="table-scroll" role="region" tabIndex={0} aria-label="Koçan tablosu">
        <table>
          <thead><tr><th>Seri</th><th>Matbu aralık</th><th>Sıradaki no</th><th>Kalan</th><th>Durum</th>{admin && <th>İşlem</th>}</tr></thead>
          <tbody>{rows.map(range => <tr key={range.id}>
            <td>{range.series_code}{range.description && <small>{range.description}</small>}</td>
            <td>{sequence(range.start_number, range.number_width)}–{sequence(range.end_number, range.number_width)}</td>
            <td>{range.is_active && !range.exhausted ? sequence(range.next_number, range.number_width) : "—"}</td>
            <td>{range.remaining}</td><td><span className={`status ${range.is_active && !range.exhausted ? "issued" : ""}`}>
              {!range.is_active ? "Pasif" : range.exhausted ? "Tükendi" : "Aktif"}</span></td>
            {admin && <td>{range.is_active && <button className="text-button" type="button" disabled={!!action}
              onClick={() => open({ kind: "deactivate", range })}>Pasifleştir</button>}</td>}
          </tr>)}</tbody>
        </table>
      </div>
      {!rows.length && <p className="empty">Bu görünümde koçan bulunamadı.</p>}
    </>}
  </>;
}
