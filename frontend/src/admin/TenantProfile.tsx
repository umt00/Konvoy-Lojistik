import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Navigate } from "react-router-dom";
import { api, ApiError, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { useUnsavedChanges } from "../components/useUnsavedChanges";
import { Input, Problem } from "../components/ui";

export function TenantProfile() {
  const { token, user } = useOffice();
  const profile = useQuery({
    queryKey: ["tenant"],
    enabled: user.role === "ADMIN",
    queryFn: ({ signal }) => api<Schema["TenantProfile"]>("/tenant", { token, signal }).then(result => result.data),
  });
  if (user.role !== "ADMIN") return <Navigate to="/" replace />;

  return <>
    <div className="page-heading"><h1>Şirket profili</h1></div>
    {profile.isPending && <p role="status">Şirket bilgileri yükleniyor…</p>}
    <Problem error={profile.error} retry={() => void profile.refetch()} />
    {profile.data && <div className="company-layout">
      <CompanyForm key={JSON.stringify([
        profile.data.title, profile.data.tax_office, profile.data.tax_number, profile.data.address, profile.data.phone,
        profile.data.default_vat_rate, profile.data.default_withholding_rate,
      ])} profile={profile.data} token={token} />
      <CompanyLogo profile={profile.data} token={token} />
    </div>}
  </>;
}

function CompanyForm({ profile, token }: { profile: Schema["TenantProfile"]; token: string }) {
  const cache = useQueryClient();
  const [dirty, setDirty] = useState(false);
  useUnsavedChanges(dirty);
  const mutation = useMutation({
    mutationFn: (body: Schema["TenantUpdate"]) => api<Schema["TenantProfile"]>("/tenant", { method: "PATCH", body, token }),
    onSuccess: ({ data }) => { setDirty(false); cache.setQueryData(["tenant"], data); },
  });
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (mutation.isPending) return;
    const form = new FormData(event.currentTarget);
    const value = (name: string) => String(form.get(name) ?? "").trim();
    const fields: Schema["TenantUpdate"] = {
      title: value("title"), tax_office: value("tax_office"), tax_number: value("tax_number"),
      address: value("address"), phone: value("phone") || null,
      default_vat_rate: value("default_vat_rate").replace(",", "."),
      default_withholding_rate: value("default_withholding_rate").replace(",", "."),
    };
    const changes = Object.fromEntries(Object.entries(fields).filter(([key, field]) => profile[key as keyof Schema["TenantUpdate"]] !== field));
    if (Object.keys(changes).length) mutation.mutate(changes);
    else setDirty(false);
  }
  return <form className="panel form-section" onSubmit={save} onChange={() => setDirty(true)}>
    <h2>Firma bilgileri</h2>
    <Problem error={mutation.error} />
    <fieldset className="form-grid" disabled={mutation.isPending}>
      <Input label="Şirket unvanı" name="title" defaultValue={profile.title} maxLength={200} required />
      <Input label="Telefon" name="phone" type="tel" defaultValue={profile.phone ?? ""} maxLength={30} />
      <Input label="Vergi dairesi" name="tax_office" defaultValue={profile.tax_office} maxLength={100} required />
      <Input label="Vergi numarası" name="tax_number" defaultValue={profile.tax_number} pattern="[0-9]{10,11}" maxLength={11} required />
      <Input label="Adres" name="address" defaultValue={profile.address} maxLength={500} required />
      <Input label="Varsayılan KDV oranı" name="default_vat_rate" inputMode="decimal" defaultValue={profile.default_vat_rate} required />
      <Input label="Varsayılan tevkifat oranı" name="default_withholding_rate" inputMode="decimal" defaultValue={profile.default_withholding_rate} required />
    </fieldset>
    <p className="muted">Oran örneği %20 için 0,20</p>
    <div className="form-actions"><button className="button primary" disabled={mutation.isPending}>Profili kaydet</button></div>
  </form>;
}

function CompanyLogo({ profile, token }: { profile: Schema["TenantProfile"]; token: string }) {
  const cache = useQueryClient();
  const [source, setSource] = useState("");
  const [invalid, setInvalid] = useState("");
  const [confirm, setConfirm] = useState(false);
  const logo = useQuery({
    queryKey: ["tenant-logo", profile.logo_updated_at],
    enabled: profile.has_logo,
    queryFn: async ({ signal }) => {
      const response = await fetch("/api/v1/tenant/logo", { signal, headers: { Authorization: "Bearer " + token } });
      if (response.status === 401) window.dispatchEvent(new CustomEvent("konvoy:unauthorized", { detail: token }));
      if (!response.ok) throw new ApiError(response.status, "", "Logo görüntülenemedi.");
      return response.blob();
    },
  });
  useEffect(() => {
    if (!logo.data) return;
    const url = URL.createObjectURL(logo.data);
    setSource(url);
    return () => URL.revokeObjectURL(url);
  }, [logo.data]);
  const upload = useMutation({
    mutationFn: (file: File | undefined) => api<Schema["TenantProfile"]>("/tenant/logo", {
      method: file ? "POST" : "DELETE", token, body: file,
    }),
    onSuccess: ({ data }) => {
      cache.setQueryData(["tenant"], data);
      void cache.invalidateQueries({ queryKey: ["tenant-logo"] });
      setConfirm(false);
    },
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const file = new FormData(event.currentTarget).get("logo");
    if (!(file instanceof File) || !file.size || file.size > 512 * 1024 || !["image/png", "image/jpeg", "image/svg+xml"].includes(file.type)) {
      setInvalid("PNG, JPEG veya SVG biçiminde en fazla 512 KB bir dosya seçin.");
      return;
    }
    setInvalid("");
    upload.mutate(file);
  }
  return <section className="panel form-section">
    <h2>Şirket logosu</h2>
    {profile.has_logo && logo.data && source && <img className="company-logo" src={source} alt="Şirket logosu" />}
    <Problem error={profile.has_logo ? logo.error : undefined} retry={() => void logo.refetch()} />
    <Problem error={upload.error} />
    {invalid && <p className="problem" role="alert">{invalid}</p>}
    <form className="company-upload" onSubmit={submit}>
      <label>Logo dosyası <input name="logo" type="file" accept="image/png,image/jpeg,image/svg+xml" required /></label>
      <button className="button primary" disabled={upload.isPending}>Logoyu yükle</button>
    </form>
    {profile.has_logo && (confirm ? <div className="heading-actions">
      <button className="button" disabled={upload.isPending} onClick={() => setConfirm(false)}>Vazgeç</button>
      <button className="button danger" disabled={upload.isPending} onClick={() => upload.mutate(undefined)}>Logoyu kaldırmayı onayla</button>
    </div> : <button className="button" disabled={upload.isPending} onClick={() => setConfirm(true)}>Logoyu kaldır</button>)}
  </section>;
}
