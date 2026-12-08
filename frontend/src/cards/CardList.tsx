import { useQuery } from "@tanstack/react-query";
import { FolderOpen, Plus } from "lucide-react";
import { Link, Navigate, Outlet, useOutletContext, useParams, useSearchParams } from "react-router-dom";
import { api, queryString } from "../api/client";
import { placeLabel } from "../api/locations";
import { useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { Input, Problem, SelectField } from "../components/ui";
import { cardKinds, cardName, ownershipTypes, partyRoles, vehicleTypes, type Card, type CardKind } from "./cards";
import { Series } from "./Series";

export function CardsLayout() {
  const office = useOutletContext();
  return <>
    <div className="page-heading"><h1>Kartlar</h1></div>
    <section className="panel">
      <Outlet context={office} />
    </section>
  </>;
}

export function CardTabs({ active }: { active: CardKind | "kocanlar" }) {
  return <nav className="tabs card-tabs" aria-label="Kart türleri">
    {Object.entries(cardKinds).map(([kind, config]) => <Link key={kind} to={`/kartlar/${kind}`}
      aria-current={active === kind ? "page" : undefined}>{config.tab}</Link>)}
    <Link to="/kartlar/kocanlar" aria-current={active === "kocanlar" ? "page" : undefined}>Koçanlar</Link>
  </nav>;
}

export function CardList() {
  const { kind } = useParams();
  if (kind === "kocanlar") return <><CardTabs active={kind} /><Series /></>;
  if (!kind || !Object.hasOwn(cardKinds, kind)) return <Navigate to="/kartlar/firmalar" replace />;
  const active = kind as CardKind;
  return <><CardTabs active={active} /><Cards key={active} kind={active} /></>;
}

function Cards({ kind }: { kind: CardKind }) {
  const { canWriteCards, token } = useOffice();
  const [params, setParams] = useSearchParams();
  const config = cardKinds[kind];
  const filter = params.get("active") ?? "";
  const active = ["true", "false"].includes(filter) ? filter : "";
  const q = (params.get("q") ?? "").trim().slice(0, 100);
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const pageSize = 25;
  const query = useQuery({
    queryKey: ["cards", kind, q, active, page],
    queryFn: ({ signal }) => api<Card[]>(config.route + queryString({ q, is_active: active, page, page_size: pageSize }), { token, signal }),
  });
  const columns = {
    firmalar: ["Firma", "İl / ilçe", "Roller"],
    araclar: ["Plaka", "Araç tipi", "Mülkiyet"],
    soforler: ["Şoför", "Kimlik no", "Telefon"],
  }[kind];

  return <>
    <form className="filters card-filters" key={q + active} onSubmit={event => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      setParams(queryString({ q: String(data.get("q") ?? "").trim(), active: String(data.get("active") ?? "") }));
    }}>
      <Input name="q" label={config.search} type="search" maxLength={100} defaultValue={q} />
      <SelectField name="active" label="Durum" defaultValue={active}>
        <option value="">Tümü</option><option value="true">Aktif</option><option value="false">Pasif</option>
      </SelectField>
      <button className="button">Filtrele</button>
      {canWriteCards && <Link className="button primary card-create" to="yeni"><Plus size={16} /> Yeni {config.singular}</Link>}
    </form>
    <Problem error={query.error} retry={() => void query.refetch()} />
    {query.isPending && <p className="empty" role="status">Kartlar yükleniyor…</p>}
    {query.data && <>
      <div className="table-scroll" role="region" tabIndex={0} aria-label={config.tab + " tablosu"}>
        <table>
          <thead><tr>{columns.map(label => <th key={label}>{label}</th>)}<th>Durum</th></tr></thead>
          <tbody>{query.data.data.map(card => <tr key={card.id}>
            <td><Link to={String(card.id)}>{cardName(card)}</Link></td>
            {"name" in card ? <><td>{placeLabel(card) ?? "—"}</td><td>{partyRoles(card) || "—"}</td></> :
              "plate_number" in card ? <><td>{vehicleTypes[card.vehicle_type]}</td><td>{ownershipTypes[card.ownership_type]}</td></> :
              <><td>{card.identity_number_masked ?? "—"}</td><td>{card.phone ? `•••• ${card.phone.replace(/\D/g, "").slice(-4)}` : "—"}</td></>}
            <td><CardStatus active={card.is_active} /></td>
          </tr>)}</tbody>
        </table>
      </div>
      {!query.data.data.length && <p className="empty"><FolderOpen size={20} />Bu görünümde kart bulunamadı.</p>}
      <Pagination page={page} pageSize={pageSize} total={query.data.meta?.total ?? query.data.data.length}
        onPage={next => setParams(queryString({ q, active, page: next }))} />
    </>}
  </>;
}

export function CardStatus({ active }: { active: boolean }) {
  return <span className={`status ${active ? "issued" : ""}`}>{active ? "Aktif" : "Pasif"}</span>;
}
