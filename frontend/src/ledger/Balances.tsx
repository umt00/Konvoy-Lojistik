import { useQuery } from "@tanstack/react-query";
import { BookOpen } from "lucide-react";
import { Link, Navigate, useSearchParams } from "react-router-dom";
import { api, queryString, type Schema } from "../api/client";
import { placeLabel } from "../api/locations";
import { canReadLedger, useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { dateLabel, Input, moneyLabel, Problem } from "../components/ui";
import { balanceLabel } from "./ledger";

export function Balances() {
  const { token, user } = useOffice();
  const [params, setParams] = useSearchParams();
  const customers = params.get("view") === "customers";
  const q = (params.get("q") ?? "").trim().slice(0, 100);
  const includeZero = params.get("include_zero") === "true";
  const pageSize = 25;
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const filters = { q, include_zero: includeZero && !customers ? "true" : "", view: customers ? "customers" : "" };
  const query = useQuery({
    queryKey: ["balances", filters, page],
    enabled: canReadLedger(user.role),
    queryFn: ({ signal }) => api<(Schema["BalanceRow"] | Schema["PartyOut"])[]>(
      customers
        ? "/parties" + queryString({ role: "customer", q, page, page_size: pageSize })
        : "/parties/balances" + queryString({ q, include_zero: filters.include_zero, page, page_size: pageSize }),
      { token, signal },
    ),
  });

  if (!canReadLedger(user.role)) return <Navigate to="/" replace />;

  return <>
    <div className="page-heading"><h1>Cari hesaplar</h1></div>
    <section className="panel">
      <nav className="tabs" aria-label="Cari hesap görünümleri">
        <Link to="/cariler" aria-current={customers ? undefined : "page"}>Bakiyeler</Link>
        <Link to="/cariler?view=customers" aria-current={customers ? "page" : undefined}>Tüm müşteriler</Link>
      </nav>
      <form className="filters" key={params.toString()} onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setParams(queryString({ view: filters.view, q: String(form.get("q") ?? "").trim(), include_zero: form.has("zero") ? "true" : "" }));
      }}>
        <Input label="Müşteri adı" type="search" name="q" defaultValue={q} maxLength={100} />
        {!customers && <label className="checkbox-label"><input type="checkbox" name="zero" defaultChecked={includeZero} /> Sıfır bakiyelileri göster</label>}
        <button className="button">Filtrele</button>
      </form>
      <Problem error={query.error} retry={() => void query.refetch()} />
      {query.isPending && <p className="empty" role="status">Cari hesaplar yükleniyor…</p>}
      {query.data && <>
        <div className="table-scroll" role="region" tabIndex={0} aria-label={customers ? "Müşteriler tablosu" : "Cari bakiyeler tablosu"}>
          <table>
            <thead><tr><th>Müşteri</th>{customers ? <><th>İl / ilçe</th><th>Durum</th></> :
              <><th>Toplam borç</th><th>Toplam alacak</th><th>Bakiye</th><th>Son hareket</th></>}</tr></thead>
            <tbody>{query.data.data.map(row => "party_id" in row ? <tr key={row.party_id}>
              <td><Link to={String(row.party_id)}>{row.party_name}</Link></td>
              <td>{moneyLabel(row.total_debit)}</td><td>{moneyLabel(row.total_credit)}</td>
              <td>{moneyLabel(row.balance)}<small>{balanceLabel(row.balance)}</small></td>
              <td>{dateLabel(row.last_entry_date)}</td>
            </tr> : <tr key={row.id}>
              <td><Link to={String(row.id)}>{row.name}</Link></td><td>{placeLabel(row) ?? "—"}</td>
              <td><span className="status">{row.is_active ? "Aktif" : "Pasif"}</span></td>
            </tr>)}</tbody>
          </table>
        </div>
        {!query.data.data.length && <p className="empty"><BookOpen size={20} />Bu görünümde cari hesap bulunamadı.</p>}
        <Pagination page={page} pageSize={pageSize} total={query.data.meta?.total ?? query.data.data.length}
          onPage={next => setParams(queryString({ ...filters, page: next }))} />
      </>}
    </section>
  </>;
}
