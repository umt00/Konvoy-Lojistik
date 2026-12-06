import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Link, Navigate, useParams } from "react-router-dom";
import { api, ApiError, type Schema } from "../api/client";
import { canReadInvoices, canReadLedger, useOffice } from "../api/office";
import { dateLabel, Input, moneyLabel, Problem } from "../components/ui";
import { billingUnits, refreshBilling } from "./billing";
import { refreshLedger } from "../ledger/ledger";
import { InvoiceStatus } from "./Invoices";

type Record = Schema["InvoiceDetail"];

export function InvoiceDetail() {
  const { user, token, canWriteInvoices, canWriteLedger } = useOffice();
  const { id } = useParams();
  const valid = /^[1-9]\d*$/.test(id ?? "");
  const query = useQuery({
    queryKey: ["invoice", id],
    enabled: valid && canReadInvoices(user.role),
    queryFn: ({ signal }) => api<Record>("/invoices/" + id, { token, signal }).then(response => response.data),
  });
  if (!canReadInvoices(user.role)) return <Navigate to="/" replace />;
  const invoice = query.data;

  return <>
    <Link className="back-link" to="/faturalar?view=records"><ArrowLeft size={16} /> Faturalar</Link>
    <div className="page-heading"><div><h1>{invoice?.invoice_number ?? "Fatura detayı"}</h1>
      {invoice && <p role="status">{invoice.customer_name ?? "Müşteri"} · {dateLabel(invoice.invoice_date)} · <InvoiceStatus status={invoice.status} /></p>}
    </div>
      {invoice && canReadLedger(user.role) && <div className="heading-actions">
        <Link className="button" to={`/cariler/${invoice.customer_id}`}>Cari ekstre</Link>
        {invoice.status === "ISSUED" && canWriteLedger &&
          <Link className="button primary" to={`/cariler/${invoice.customer_id}?invoice=${invoice.id}`}>Tahsilat kaydet</Link>}
      </div>}
    </div>
    {!valid && <p>Fatura bulunamadı.</p>}
    {valid && query.isPending && <p role="status">Fatura yükleniyor…</p>}
    <Problem error={query.error} retry={() => void query.refetch()} />
    {invoice && <>
      <dl className="metrics invoice-totals">
        <div><dt>Ara toplam</dt><dd>{moneyLabel(invoice.subtotal)}</dd></div>
        <div><dt>KDV</dt><dd>{moneyLabel(invoice.vat_amount)}</dd></div>
        <div><dt>Tevkifat</dt><dd>{moneyLabel(invoice.withholding_amount)}</dd></div>
        <div><dt>Genel toplam</dt><dd>{moneyLabel(invoice.grand_total)}</dd></div>
        <div><dt>Ödenecek tutar</dt><dd>{moneyLabel(invoice.payable_total)}</dd></div>
      </dl>
      <section className="panel">
        <div className="form-section invoice-info">
          <h2>Fatura kalemleri</h2>
          <dl className="detail-grid">
            <div><dt>Resmî fatura numarası</dt><dd>{invoice.external_invoice_number ?? "—"}</dd></div>
            <div><dt>Fatura dönemi</dt><dd>{dateLabel(invoice.period_start)} / {dateLabel(invoice.period_end)}</dd></div>
            {invoice.cancel_reason && <div><dt>İptal gerekçesi</dt><dd>{invoice.cancel_reason}</dd></div>}
          </dl>
        </div>
        <div className="table-scroll" role="region" aria-label="Fatura kalemleri tablosu" tabIndex={0}>
          <table>
            <thead><tr><th>İrsaliye</th><th>Açıklama</th><th>Miktar</th><th>Birim</th><th>Birim fiyat</th><th>Tutar</th></tr></thead>
            <tbody>{invoice.items.map(item => <tr key={item.id}>
              <td><Link to={`/irsaliyeler/${item.transport_note_id}`}>{item.document_number}</Link></td>
              <td>{item.description}</td><td>{item.quantity.replace(".", ",")}</td>
              <td>{billingUnits[item.unit] ?? item.unit}</td><td>{moneyLabel(item.unit_price)}</td><td>{moneyLabel(item.line_total)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </section>
      {canWriteInvoices && invoice.status !== "CANCELLED" && <InvoiceActions key={invoice.id} invoice={invoice} token={token} />}
    </>}
  </>;
}

function InvoiceActions({ invoice, token }: { invoice: Record; token: string }) {
  const cache = useQueryClient();
  const [action, setAction] = useState<"issue" | "cancel" | "external-number">();
  const operation = useMutation({
    mutationFn: ({ kind, value }: { kind: NonNullable<typeof action>; value: string }) => {
      const path = `/invoices/${invoice.id}/${kind}`;
      if (kind === "external-number") {
        return api<Record>(path, {
          method: "PATCH", token, body: { external_invoice_number: value } satisfies Schema["ExternalNumberRequest"],
        });
      }
      return api<Record>(path, {
        method: "POST", token, body: kind === "cancel" ? { reason: value } satisfies Schema["InvoiceCancelRequest"] : undefined,
      });
    },
    onSuccess: async ({ data }) => {
      const key = ["invoice", String(invoice.id)];
      await cache.cancelQueries({ queryKey: key });
      cache.setQueryData(key, data);
      refreshBilling(cache);
      refreshLedger(cache, data.customer_id);
      setAction(undefined);
    },
    onError: error => {
      if (!(error instanceof ApiError) || error.status === 409 || error.status >= 500) {
        void cache.invalidateQueries({ queryKey: ["invoice", String(invoice.id)] });
        refreshBilling(cache);
        refreshLedger(cache, invoice.customer_id);
      }
    },
  });
  const currentAction = invoice.status === "DRAFT" && action === "external-number" ||
    invoice.status === "ISSUED" && action === "issue" ? undefined : action;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!currentAction || operation.isPending) return;
    const value = String(new FormData(event.currentTarget).get("value") ?? "").trim();
    if (currentAction !== "issue" && !value) return;
    operation.mutate({ kind: currentAction, value });
  }

  function open(next: typeof action) {
    operation.reset();
    setAction(next);
  }

  return <section className="panel form-section invoice-actions">
    <h2>Fatura işlemleri</h2>
    <Problem error={operation.error} />
    {!currentAction ? <div className="heading-actions">
      {invoice.status === "DRAFT" && <button className="button primary" onClick={() => open("issue")}>Faturayı düzenle</button>}
      {invoice.status === "ISSUED" && <button className="button" onClick={() => open("external-number")}>Resmî numarayı kaydet</button>}
      <button className="button" onClick={() => open("cancel")}>Faturayı iptal et</button>
    </div> : <form className="delivery-form" key={currentAction} onSubmit={submit}>
      {currentAction === "issue" && <p>{moneyLabel(invoice.payable_total)} müşteri hesabına borç olarak işlenecek.</p>}
      {currentAction === "cancel" && <>
        <p>{invoice.status === "DRAFT" ? "İrsaliyeler faturalama listesine geri dönecek." :
          "İrsaliyeler faturalama listesine geri dönecek ve müşteri hesabına ters kayıt işlenecek."}</p>
        <Input label="İptal gerekçesi" name="value" required maxLength={500} disabled={operation.isPending} />
      </>}
      {currentAction === "external-number" &&
        <Input label="Resmî fatura no / ETTN" name="value" required maxLength={30} disabled={operation.isPending}
          defaultValue={invoice.external_invoice_number ?? ""} />}
      <div className="form-actions">
        <button className="button" type="button" disabled={operation.isPending} onClick={() => open(undefined)}>Vazgeç</button>
        <button className={`button ${currentAction === "cancel" ? "danger" : "primary"}`} disabled={operation.isPending}>
          {operation.isPending ? "Kaydediliyor…" : currentAction === "cancel" ? "İptali onayla" :
            currentAction === "issue" ? "Düzenlemeyi onayla" : "Numarayı kaydet"}
        </button>
      </div>
    </form>}
  </section>;
}
