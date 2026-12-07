import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ArrowLeft, ArrowRight, Save } from "lucide-react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, queryString, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { useUnsavedChanges } from "../components/useUnsavedChanges";
import { Input, Problem, SelectField } from "../components/ui";

const parties = ["customer_id", "shipper_id", "receiver_id"] as const;
const fields = {
  customer_id: "Müşteri", shipper_id: "Gönderen", receiver_id: "Alıcı",
  vehicle_id: "Araç plakası", driver_id: "Şoför", origin_address: "Yükleme adresi",
  destination_address: "Teslimat adresi", planned_date: "Planlanan sevk tarihi", trailer_plate: "Dorse plakası",
  cargo_description: "Malın cinsi", actual_quantity: "Miktar", unit: "Birim", product_code: "Ürün kodu",
  shipper_waybill_ref: "Fabrika irsaliye referansı", notes: "Açıklama",
} as const;

const reference = z.string().regex(/^\d*$/);
const draftSchema = z.object({
  customer_id: reference, shipper_id: reference, receiver_id: reference, vehicle_id: reference, driver_id: reference,
  origin_address: z.string().trim().max(500), destination_address: z.string().trim().max(500),
  planned_date: z.string(), trailer_plate: z.string().trim().max(32),
  cargo_description: z.string().trim().max(500), product_code: z.string().trim().max(50),
  shipper_waybill_ref: z.string().trim().max(100), notes: z.string().trim().max(1000),
  actual_quantity: z.string().trim().refine(
    value => !value || /^\d{1,15}([.,]\d{1,3})?$/.test(value),
    "En fazla üç ondalık haneyle miktar girin.",
  ).transform(value => value.replace(",", ".")),
  unit: z.enum(["", "TON", "KG", "PIECE", "PALLET", "M3"]),
});

type Values = z.infer<typeof draftSchema>;
type Option = { id: number; label: string; roles?: string[] };
type Lookup = Schema["PartyOut"] | Schema["VehicleOut"] | Schema["DriverOut"];

async function loadCards(path: string, token: string, signal: AbortSignal) {
  const options: Option[] = [];
  for (let page = 1; page <= 10_000; page += 1) {
    const response = await api<Lookup[]>(path + queryString({ is_active: "true", page, page_size: 100 }), { token, signal });
    for (const item of response.data) {
      options.push({ id: item.id, label: "name" in item ? item.name : "plate_number" in item ? item.plate_number : item.full_name, roles: "name" in item ? parties.filter(role => item[`is_${role.replace("_id", "")}` as "is_customer" | "is_shipper" | "is_receiver"]) : undefined });
    }
    if (options.length >= (response.meta?.total ?? 0) || response.data.length < 100) break;
  }
  return options;
}

export function JobForm() {
  const { canWrite, token } = useOffice();
  const { id } = useParams();
  const validId = id === undefined || /^\d+$/.test(id);
  const draft = useQuery({
    queryKey: ["job", id],
    enabled: !!id && canWrite && validId,
    queryFn: ({ signal }) => api<Schema["JobOut"]>("/transport-jobs/" + id, { token, signal }).then(r => r.data),
  });
  if (!canWrite) return <Navigate to="/irsaliyeler" replace />;
  return <>
    <Link className="back-link" to="/irsaliyeler?view=drafts"><ArrowLeft size={16} /> Taslak seferler</Link>
    <div className="page-heading"><div>
      <h1>{draft.data ? "Taslağı düzenle" : id ? "Taslak sefer" : "Yeni irsaliye"}</h1>
      {draft.data && <p>{draft.data.job_number}</p>}
      {!id && <p>İrsaliye düzenlemek için önce sefer taslağını oluşturun.</p>}
    </div></div>
    {!validId && <p>Taslak bulunamadı.</p>}
    {validId && id && draft.isPending && <p role="status">Taslak yükleniyor…</p>}
    <Problem error={draft.error} retry={() => void draft.refetch()} />
    {draft.data && draft.data.execution_status !== "DRAFT" && <p>Bu sefer artık taslak durumunda değil. <Link to="/irsaliyeler">İrsaliyeleri aç</Link></p>}
    {(!id || draft.data?.execution_status === "DRAFT") && <DraftEditor
      key={draft.data?.row_version ?? "new"} job={draft.data} token={token} refresh={() => void draft.refetch()}
    />}
  </>;
}

function DraftEditor({ job, token, refresh }: { job?: Schema["JobOut"]; token: string; refresh: () => void }) {
  const navigate = useNavigate();
  const cache = useQueryClient();
  const [failure, setFailure] = useState<unknown>();
  const [seriesId, setSeriesId] = useState("");
  const [dispatchDate, setDispatchDate] = useState("");
  const issueAttempt = useRef<{ signature: string; key: string }>();
  const defaults = Object.fromEntries(Object.keys(fields).map(field => [field, String(job?.[field as keyof Values] ?? "")])) as Values;
  const { register, handleSubmit, setError, formState: { errors, isSubmitting, isDirty } } = useForm<Values>({
    resolver: zodResolver(draftSchema), defaultValues: defaults,
  });

  const allowNavigation = useUnsavedChanges(isDirty || !!seriesId || !!dispatchDate);

  const cards = useQuery({
    queryKey: ["draft-cards"],
    queryFn: async ({ signal }) => {
      const [companies, vehicles, drivers] = await Promise.all(["/parties", "/vehicles", "/drivers"].map(path => loadCards(path, token, signal)));
      return { companies, vehicles, drivers };
    },
  });
  const series = useQuery({
    queryKey: ["active-series"],
    enabled: !!job,
    queryFn: ({ signal }) => api<Schema["NoteSeriesOut"][]>("/note-series?is_active=true", { token, signal }).then(r => r.data.filter(row => !row.exhausted)),
  });

  function select(name: keyof Values, options?: Option[], fallback?: string | null) {
    const { ref, ...props } = register(name);
    return <SelectField {...props} inputRef={ref} label={fields[name]} aria-invalid={!!errors[name]}
      disabled={cards.isPending || !!cards.error}>
      <option value="">Seçin</option>
      {!!defaults[name] && !options?.some(option => String(option.id) === defaults[name]) &&
        <option value={defaults[name]}>{fallback ?? "Mevcut kayıt"}</option>}
      {options?.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
    </SelectField>;
  }

  function input(field: keyof Values, props: React.InputHTMLAttributes<HTMLInputElement> = {}) {
    return <Input label={fields[field]} error={errors[field]?.message} {...register(field)} {...props} />;
  }

  const savedDraft = useRef(job);

  async function save(values: Values, event?: React.BaseSyntheticEvent) {
    setFailure(undefined);
    const issue = (event?.nativeEvent as SubmitEvent | undefined)?.submitter?.getAttribute("value") === "issue";
    const saved = savedDraft.current;
    const differences = Object.entries(values)
      .filter(([field, value]) => saved ? value !== String(saved[field as keyof Values] ?? "") : value !== "")
      .map(([field, value]) => [field, value === "" ? null : field.endsWith("_id") ? Number(value) : value]);
    try {
      if (!job) {
        const { data } = await api<Schema["JobOut"]>("/transport-jobs", { method: "POST", token, body: Object.fromEntries(differences) });
        allowNavigation();
        navigate(`/irsaliyeler/taslak/${data.id}`, { replace: true });
      } else {
        if (differences.length) {
          const { data } = await api<Schema["JobOut"]>(`/transport-jobs/${job.id}`, {
            method: "PATCH", token, body: { ...Object.fromEntries(differences), row_version: saved?.row_version ?? job.row_version },
          });
          if (!issue) cache.setQueryData(["job", String(job.id)], data);
          else {
            // Keep the saved version if issuance fails so correcting the draft can be retried.
            savedDraft.current = data;
          }
        }
        if (issue) {
          const body: Schema["IssueNoteRequest"] = {
            series_id: selectedSeries ? Number(selectedSeries) : undefined,
            dispatch_date: dispatchDate || undefined,
          };
          const signature = JSON.stringify(body);
          if (issueAttempt.current?.signature !== signature) issueAttempt.current = { signature, key: crypto.randomUUID() };
          const { data } = await api<Schema["NoteOut"]>(`/transport-jobs/${job.id}/issue-note`, {
            method: "POST", token, body, headers: { "Idempotency-Key": issueAttempt.current.key },
          });
          allowNavigation();
          navigate(`/irsaliyeler/${data.id}`, { replace: true });
        } else {
          allowNavigation();
          navigate("/irsaliyeler?view=drafts");
        }
      }
    } catch (error) {
      setFailure(error);
      if (error instanceof ApiError) {
        for (const detail of error.details) {
          if (Object.hasOwn(fields, detail.field)) setError(detail.field as keyof Values, { message: "Bu alanı veya seçilen kaydı kontrol edin." });
        }
      }
    } finally {
      void cache.invalidateQueries({ queryKey: ["notes"] });
      void cache.invalidateQueries({ queryKey: ["jobs"] });
      void cache.invalidateQueries({ queryKey: ["dashboard"] });
      if (issue) void cache.invalidateQueries({ queryKey: ["active-series"] });
    }
  }

  const eligible = series.data ?? [];
  const selectedSeries = eligible.length === 1 ? String(eligible[0].id) : eligible.some(row => String(row.id) === seriesId) ? seriesId : "";
  const { ref: unitRef, ...unitProps } = register("unit");

  return <form className="editor" onSubmit={handleSubmit(save)}>
    <Problem error={cards.error} retry={() => void cards.refetch()} />
    <Problem error={failure} />
    {failure instanceof ApiError && failure.code === "CONCURRENT_MODIFICATION" &&
      <button type="button" className="button" onClick={refresh}>Güncel taslağı yükle</button>}
    <fieldset className="panel form-section" disabled={isSubmitting}>
      <h2>Firmalar ve güzergâh</h2>
      <div className="form-grid three">
        {parties.map(field => <div key={field}>{select(field, cards.data?.companies.filter(company => company.roles?.includes(field)), job?.[field.replace("_id", "_name") as "customer_name" | "shipper_name" | "receiver_name"])}</div>)}
        {input("origin_address", { maxLength: 500 })}
        {input("destination_address", { maxLength: 500 })}
        {input("planned_date", { type: "date" })}
      </div>
    </fieldset>
    <fieldset className="panel form-section" disabled={isSubmitting}>
      <h2>Araç ve yük</h2>
      <div className="form-grid three">
        {select("vehicle_id", cards.data?.vehicles, job?.vehicle_plate)}
        {select("driver_id", cards.data?.drivers, job?.driver_name)}
        {input("trailer_plate", { maxLength: 32 })}
        {input("cargo_description", { maxLength: 500 })}
        {input("actual_quantity", { inputMode: "decimal" })}
        <SelectField {...unitProps} inputRef={unitRef} label="Birim" aria-invalid={!!errors.unit}>
          <option value="">Seçin</option><option value="TON">Ton</option><option value="KG">Kilogram</option>
          <option value="PIECE">Adet</option><option value="PALLET">Palet</option><option value="M3">Metreküp</option>
        </SelectField>
        {input("product_code", { maxLength: 50 })}
        {input("shipper_waybill_ref", { maxLength: 100 })}
        {input("notes", { maxLength: 1000 })}
      </div>
    </fieldset>
    {job && <fieldset className="panel form-section" disabled={isSubmitting}>
      <h2>Belge düzenleme</h2>
      <Problem error={series.error} retry={() => void series.refetch()} />
      {series.isPending && <p className="muted">Koçanlar yükleniyor…</p>}
      {series.data && !eligible.length && <p className="muted">Kullanılabilir koçan yok. Yöneticinizden yeni bir koçan tanımlamasını isteyin.</p>}
      {!!eligible.length && <div className="form-grid">
        <SelectField label="Koçan" value={selectedSeries} onChange={e => setSeriesId(e.target.value)}>
          {eligible.length > 1 && <option value="">Koçan seçin</option>}
          {eligible.map(row => <option key={row.id} value={row.id}>{row.series_code} · Sıradaki {String(row.next_number).padStart(row.number_width, "0")}</option>)}
        </SelectField>
        <Input type="date" label="Fiili sevk tarihi" value={dispatchDate} onChange={e => setDispatchDate(e.target.value)} />
      </div>}
    </fieldset>}
    <div className="form-actions">
      <button className={`button ${job ? "" : "primary"}`} disabled={isSubmitting || cards.isPending || !!cards.error}><Save size={16} /> {isSubmitting ? "Kaydediliyor…" : "Taslağı kaydet"}</button>
      {job && <button className="button primary" value="issue" disabled={isSubmitting || !selectedSeries || cards.isPending || !!cards.error}>
        İrsaliye düzenle <ArrowRight size={16} />
      </button>}
    </div>
  </form>;
}
