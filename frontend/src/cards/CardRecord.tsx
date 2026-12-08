import { useState, type FormEvent, type InputHTMLAttributes } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, type Schema } from "../api/client";
import { placeLabel, useLocations } from "../api/locations";
import { useOffice } from "../api/office";
import { Autocomplete } from "../components/Autocomplete";
import { Input, Problem, SelectField } from "../components/ui";
import { CardStatus } from "./CardList";
import { cardKinds, cardName, ownershipTypes, partyRoles, refreshCards, vehicleTypes, type Card, type CardKind } from "./cards";

export function CardRecord() {
  const { kind, id } = useParams();
  if (!kind || !Object.hasOwn(cardKinds, kind)) return <Navigate to="/kartlar/firmalar" replace />;
  if (id !== "yeni" && !/^[1-9]\d*$/.test(id ?? "")) return <p className="form-section">Kart bulunamadı.</p>;
  return <CardPage key={kind + id} kind={kind as CardKind} id={id === "yeni" ? undefined : id} />;
}

function CardPage({ kind, id }: { kind: CardKind; id?: string }) {
  const { token, canWriteCards } = useOffice();
  const [editing, setEditing] = useState(false);
  const config = cardKinds[kind];
  const query = useQuery({
    queryKey: ["card", kind, id],
    enabled: !!id,
    queryFn: ({ signal }) => api<Card>(config.route + "/" + id, { token, signal }).then(response => response.data),
  });

  if (!id && !canWriteCards) return <Navigate to={`/kartlar/${kind}`} replace />;
  const card = query.data;

  return <div className="form-section card-page">
    <Link className="back-link" to={`/kartlar/${kind}`}><ArrowLeft size={16} /> {config.tab}</Link>
    <div className="page-heading">
      <div><h2>{card ? cardName(card) : id ? config.title : `Yeni ${config.singular}`}</h2>
        {card && <p role="status"><CardStatus active={card.is_active} /></p>}</div>
      {card && canWriteCards && !editing && <button className="button primary" onClick={() => setEditing(true)}>Kartı düzenle</button>}
    </div>
    {id && query.isPending && <p role="status">Kart yükleniyor…</p>}
    <Problem error={query.error} retry={() => void query.refetch()} />
    {canWriteCards && (!id || (card && editing)) ?
      <Editor kind={kind} record={card} token={token} onClose={() => setEditing(false)} /> :
      card && <CardInformation card={card} />}
  </div>;
}

function CardInformation({ card }: { card: Card }) {
  const fields: [string, string | null][] = "name" in card ? [
    ["Roller", partyRoles(card) || null], ["Vergi dairesi", card.tax_office], ["Vergi numarası", card.tax_number],
    ["İl / ilçe", placeLabel(card)], ["Açık adres", card.address], ["Telefon", card.phone], ["E-posta", card.email],
    ["Tevkifat uygulanır", card.withholding_applies ? "Evet" : "Hayır"],
  ] : "plate_number" in card ? [
    ["Araç tipi", vehicleTypes[card.vehicle_type]], ["Mülkiyet", ownershipTypes[card.ownership_type]],
    ["Varsayılan dorse plakası", card.default_trailer_plate], ["Araç sahibi", card.owner_title],
  ] : [["T.C. kimlik no", card.identity_number_masked], ["Telefon", card.phone]];
  return <dl className="detail-grid card-detail">
    {fields.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value ?? "—"}</dd></div>)}
  </dl>;
}

function Editor({ kind, record, token, onClose }: { kind: CardKind; record?: Card; token: string; onClose: () => void }) {
  // Keep the edit baseline stable if another tab refreshes the detail while the form is open.
  const [original] = useState(record);
  const [removeIdentity, setRemoveIdentity] = useState(false);
  const [place, setPlace] = useState(() => {
    const card = record && "name" in record ? record : undefined;
    return { province_code: card?.province_code ?? null, district_id: card?.district_id ?? null };
  });
  const [placeTyped, setPlaceTyped] = useState({ province: false, district: false });
  const cache = useQueryClient();
  const navigate = useNavigate();
  const config = cardKinds[kind];
  const save = useMutation({
    mutationFn: (body: Schema["PartyUpdate"] | Schema["VehicleUpdate"] | Schema["DriverUpdate"]) =>
      api<Card>(config.route + (original ? "/" + original.id : ""), { method: original ? "PATCH" : "POST", body, token }),
    onSuccess: async ({ data }) => {
      const key = ["card", kind, String(data.id)];
      await cache.cancelQueries({ queryKey: key });
      cache.setQueryData(key, data);
      refreshCards(cache);
      onClose();
      if (!original) navigate(`/kartlar/${kind}/${data.id}`, { replace: true });
    },
  });

  const party = original && "name" in original ? original : undefined;
  const vehicle = original && "plate_number" in original ? original : undefined;
  const driver = original && "full_name" in original ? original : undefined;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (save.isPending) return;
    const form = new FormData(event.currentTarget);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    const value = (key: string) => text(key) || null;
    let body: Schema["PartyUpdate"] | Schema["VehicleUpdate"] | Schema["DriverUpdate"];

    if (kind === "firmalar") {
      if (placeTyped.province || placeTyped.district) return; // listede olmayan metin: kutu hatayı gösteriyor
      body = {
        name: text("name"), tax_office: value("tax_office"), tax_number: value("tax_number"),
        address: value("address"), province_code: place.province_code, district_id: place.district_id,
        phone: value("phone"), email: value("email"),
        is_customer: form.has("is_customer"), is_shipper: form.has("is_shipper"), is_receiver: form.has("is_receiver"),
        withholding_applies: form.has("withholding_applies"),
      } satisfies Schema["PartyCreate"];
    } else if (kind === "araclar") {
      body = {
        plate_number: text("plate_number"), vehicle_type: text("vehicle_type") === "TRACTOR" ? "TRACTOR" : "TRUCK",
        ownership_type: text("ownership_type") === "LEASED" ? "LEASED" : "OWNED",
        default_trailer_plate: value("default_trailer_plate"), owner_title: value("owner_title"),
      } satisfies Schema["VehicleCreate"];
    } else {
      body = {
        full_name: text("full_name"), phone: value("phone"),
        ...(removeIdentity ? { identity_number: null } : text("identity_number") ? { identity_number: text("identity_number") } : {}),
      } satisfies Schema["DriverCreate"];
    }

    if (original) {
      body.is_active = form.has("is_active");
      const changes = Object.fromEntries(Object.entries(body).filter(([key, next]) => next !== original[key as keyof Card]));
      if (!Object.keys(changes).length) { onClose(); return; }
      save.mutate(changes);
    } else {
      save.mutate(body);
    }
  }

  function fieldError(name: string) {
    if (!(save.error instanceof ApiError)) return undefined;
    const detail = save.error.details.find(item => item.field === name);
    if (!detail) return undefined;
    // İl/ilçe kuralları anlaşılır bir mesaj taşır ("Seçilen ilçe, seçilen ile ait değil.").
    return /^(province|district)_/.test(detail.rule) ? save.error.message : "Bu alanı kontrol edin.";
  }

  function input(name: string, label: string, props: InputHTMLAttributes<HTMLInputElement> = {}) {
    const error = fieldError(name);
    return <Input name={name} label={label} error={error} {...props} />;
  }

  return <form className="card-editor" onSubmit={submit}>
    <Problem error={save.error} />
    <fieldset className="form-grid" disabled={save.isPending}>
      {kind === "firmalar" && <>
        <div className="card-wide">{input("name", "Firma unvanı", { defaultValue: party?.name, maxLength: 200, required: true })}</div>
        {input("tax_office", "Vergi dairesi", { defaultValue: party?.tax_office ?? "", maxLength: 100 })}
        {input("tax_number", "Vergi numarası", { defaultValue: party?.tax_number ?? "", maxLength: 11, inputMode: "numeric", pattern: "[0-9]{10,11}" })}
        {input("phone", "Telefon", { defaultValue: party?.phone ?? "", maxLength: 30, type: "tel" })}
        {input("email", "E-posta", { defaultValue: party?.email ?? "", type: "email" })}
        <PlacePicker token={token} place={place} serverError={fieldError}
          onChange={(next, typed) => { setPlace(next); setPlaceTyped(typed); }} />
        <div className="card-wide">{input("address", "Açık adres (mahalle, cadde, sokak, no)", { defaultValue: party?.address ?? "", maxLength: 500 })}</div>
        <fieldset className="card-wide card-checks">
          <legend>Firma rolleri</legend>
          <Check name="is_customer" label="Müşteri" checked={party?.is_customer} />
          <Check name="is_shipper" label="Gönderen" checked={party?.is_shipper} />
          <Check name="is_receiver" label="Alıcı" checked={party?.is_receiver} />
          <Check name="withholding_applies" label="Tevkifat uygulanır" checked={party?.withholding_applies ?? true} />
        </fieldset>
      </>}
      {kind === "araclar" && <>
        {input("plate_number", "Plaka", { defaultValue: vehicle?.plate_number, maxLength: 32, required: true })}
        {input("default_trailer_plate", "Varsayılan dorse plakası", { defaultValue: vehicle?.default_trailer_plate ?? "", maxLength: 32 })}
        <SelectField name="vehicle_type" label="Araç tipi" defaultValue={vehicle?.vehicle_type ?? "TRUCK"}>
          {Object.entries(vehicleTypes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </SelectField>
        <SelectField name="ownership_type" label="Mülkiyet" defaultValue={vehicle?.ownership_type ?? "OWNED"}>
          {Object.entries(ownershipTypes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </SelectField>
        {input("owner_title", "Araç sahibi", { defaultValue: vehicle?.owner_title ?? "", maxLength: 200 })}
      </>}
      {kind === "soforler" && <>
        {input("full_name", "Ad soyad", { defaultValue: driver?.full_name, maxLength: 150, required: true })}
        {input("phone", "Telefon", { defaultValue: driver?.phone ?? "", maxLength: 30, type: "tel" })}
        {input("identity_number", driver ? "Yeni T.C. kimlik no" : "T.C. kimlik no", {
          type: "password", autoComplete: "off", inputMode: "numeric", pattern: "[0-9]{11}", maxLength: 11, disabled: removeIdentity,
        })}
        {driver?.identity_number_masked && <label className="checkbox-label">
          <input type="checkbox" checked={removeIdentity} onChange={event => setRemoveIdentity(event.target.checked)} />
          Kayıtlı kimlik numarasını kaldır
        </label>}
      </>}
      {original && <Check name="is_active" label="Kart aktif" checked={original.is_active} />}
    </fieldset>
    <div className="form-actions">
      {original ? <button className="button" type="button" onClick={onClose} disabled={save.isPending}>Vazgeç</button> :
        <Link className="button" to={`/kartlar/${kind}`}>Vazgeç</Link>}
      <button className="button primary" disabled={save.isPending}>{save.isPending ? "Kaydediliyor…" : "Kartı kaydet"}</button>
    </div>
  </form>;
}

function Check({ name, label, checked }: { name: string; label: string; checked?: boolean }) {
  return <label className="checkbox-label"><input type="checkbox" name={name} defaultChecked={checked} /> {label}</label>;
}

type Place = { province_code: number | null; district_id: number | null };

/** İl ve ilçe: yazdıkça öneri çıkar, yalnızca listeden seçilir. İl değişince ilçe sıfırlanır. */
function PlacePicker({ token, place, serverError, onChange }: {
  token: string;
  place: Place;
  serverError: (field: string) => string | undefined;
  onChange: (next: Place, unmatched: { province: boolean; district: boolean }) => void;
}) {
  const locations = useLocations(token);
  const [unmatched, setUnmatched] = useState({ province: false, district: false });
  if (locations.isPending) return <p className="card-wide" role="status">İl ve ilçe listesi yükleniyor…</p>;
  if (locations.error) return <div className="card-wide"><Problem error={locations.error} retry={() => void locations.refetch()} /></div>;

  const provinces = locations.data.map(province => ({ value: province.code, label: province.name }));
  const districts = (locations.data.find(province => province.code === place.province_code)?.districts ?? [])
    .map(district => ({ value: district.id, label: district.name }));

  function update(next: Place, flags: typeof unmatched) {
    setUnmatched(flags);
    onChange(next, flags);
  }

  return <>
    <Autocomplete label="İl" options={provinces} value={place.province_code} error={serverError("province_code")}
      onChange={(code, typed) => {
        const same = code === place.province_code;
        update({ province_code: code, district_id: same ? place.district_id : null },
          { province: typed, district: same && unmatched.district });
      }} />
    <Autocomplete key={place.province_code ?? "none"} label="İlçe" options={districts} value={place.district_id}
      disabled={place.province_code === null} hint={place.province_code === null ? "Önce il seçin." : undefined}
      error={serverError("district_id")}
      onChange={(id, typed) => update({ ...place, district_id: id }, { ...unmatched, district: typed })} />
  </>;
}
