import { useQuery } from "@tanstack/react-query";
import { FileCheck2 } from "lucide-react";
import { Link, Navigate, useSearchParams } from "react-router-dom";
import { api, queryString, type Schema } from "../api/client";
import { canReadInvoices, useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { dateLabel, Input, moneyLabel, Problem, SelectField } from "../components/ui";
import { invoiceStatuses } from "./billing";
import { ReadyItems } from "./ReadyItems";

export function InvoiceStatus({ status }: { status: Schema["InvoiceSummary"]["status"] }) {
  return <span className={`status ${status === "ISSUED" ? "issued" : status === "CANCELLED" ? "cancelled" : ""}`}>{invoiceStatuses[status]}</span>;
}

export function Invoices() {
  const { user } = useOffice();
  const [params] = useSearchParams();
  if (!canReadInvoices(user.role)) return <Navigate to="/" replace />;
  const ready = params.get("view") !== "records";

  return <>
    <div className="page-heading"><h1>Faturalama</h1></div>
    <section className="panel billing-workspace">
      <nav className="tabs" aria-label="Faturalama görünümleri">
        <Link to="/faturalar" aria-current={ready ? "page" : undefined}>Faturaya hazır seferler</Link>
        <Link to="/faturalar?view=records" aria-current={ready ? undefined : "page"}>Faturalar</Link>
      </nav>
      {ready ? <ReadyItems /> : <InvoiceList />}
    </section>
  </>;
}

function InvoiceList() {
  const { token } = useOffice();
  const [params, setParams] = useSearchParams();
  const filter = params.get("status") ?? "";
  const status = Object.hasOwn(invoiceStatuses, filter) ? filter : "";
  const q = (params.get("q") ?? "").trim().slice(0, 100);
  const pageSize = 25;
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const query = useQuery({
    queryKey: ["invoices", status, q, page],
    queryFn: ({ signal }) => api<Schema["InvoiceSummary"][]>("/invoices" + queryString({ status, q, page, page_size: pageSize }), { token, signal }),
  });

  return <>
    <form className="filters" key={status + q} onSubmit={event => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      setParams(queryString({ view: "records", q: String(form.get("q") ?? "").trim(), status: String(form.get("status") ?? "") }));
    }}>
      <Input label="Fatura no veya müşteri" name="q" type="search" defaultValue={q} maxLength={100} />
      <SelectField label="Durum" name="status" defaultValue={status}>
        <option value="">Tümü</option>
        {Object.entries(invoiceStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </SelectField>
      <button className="button">Filtrele</button>
    </form>
    <Problem error={query.error} retry={() => void query.refetch()} />
    {query.isPending && <p className="empty" role="status">Faturalar yükleniyor…</p>}
    {query.data && <>
      <div className="table-scroll" role="region" tabIndex={0} aria-label="Faturalar tablosu">
        <table>
          <thead><tr><th>Fatura no</th><th>Resmî fatura no</th><th>Müşteri</th><th>Tarih</th><th>Ödenecek tutar</th><th>Durum</th></tr></thead>
          <tbody>{query.data.data.map(record => <tr key={record.id}>
            <td><Link to={String(record.id)}>{record.invoice_number}</Link></td><td>{record.external_invoice_number ?? "—"}</td>
            <td>{record.customer_name ?? "—"}</td><td>{dateLabel(record.invoice_date)}</td>
            <td>{moneyLabel(record.payable_total)}</td><td><InvoiceStatus status={record.status} /></td>
          </tr>)}</tbody>
        </table>
      </div>
      {!query.data.data.length && <p className="empty"><FileCheck2 size={20} />Bu görünümde fatura bulunamadı.</p>}
      <Pagination page={page} pageSize={pageSize} total={query.data.meta?.total ?? query.data.data.length}
        onPage={next => setParams(queryString({ view: "records", status, q, page: next }))} />
    </>}
  </>;
}
