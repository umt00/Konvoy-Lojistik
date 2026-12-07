import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, BookOpen, Plus } from "lucide-react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";
import { api, queryString, type Schema } from "../api/client";
import { canReadInvoices, canReadLedger, useOffice } from "../api/office";
import { Pagination } from "../components/Pagination";
import { dateLabel, Input, moneyLabel, Problem } from "../components/ui";
import { EntryForm, type LedgerOperation } from "./EntryForm";
import { balanceLabel, entryLabels, paymentMethods } from "./ledger";

const validDate = /^\d{4}-\d{2}-\d{2}$/;
const validId = /^[1-9]\d*$/;

export function Statement() {
  const { id } = useParams();
  const { user } = useOffice();
  if (!canReadLedger(user.role)) return <Navigate to="/" replace />;
  if (!id || !validId.test(id)) return <p>Cari hesap bulunamadı.</p>;
  return <PartyStatement key={id} id={id} />;
}

function PartyStatement({ id }: { id: string }) {
  const { token, user, canWriteLedger } = useOffice();
  const [params, setParams] = useSearchParams();
  const [action, setAction] = useState<LedgerOperation>();
  const [notice, setNotice] = useState("");
  const from = params.get("from") ?? "";
  const to = params.get("to") ?? "";
  const invoiceParam = params.get("invoice") ?? "";
  const startingInvoice = validId.test(invoiceParam) ? invoiceParam : "";
  const page = Math.min(10_000, Math.max(1, Number.parseInt(params.get("page") ?? "", 10) || 1));
  const pageSize = 25;
  const filters = { from: validDate.test(from) ? from : "", to: validDate.test(to) ? to : "" };
  const query = useQuery({
    queryKey: ["statement", id, filters, page],
    queryFn: ({ signal }) => api<Schema["StatementOut"]>("/parties/" + id + "/statement" +
      queryString({ ...filters, page, page_size: pageSize }), { token, signal }),
  });
  const data = query.data?.data;
  const activeAction = action ?? (canWriteLedger && startingInvoice ? { kind: "payment" } as const : undefined);

  function close(message = "") {
    setAction(undefined);
    if (startingInvoice) {
      const next = new URLSearchParams(params);
      next.delete("invoice");
      setParams(next, { replace: true });
    }
    setNotice(message);
  }

  function open(next: LedgerOperation) {
    setNotice("");
    setAction(next);
  }

  return <>
    <Link className="back-link" to="/cariler"><ArrowLeft size={16} /> Cari hesaplar</Link>
    <div className="page-heading">
      <div><h1>{data?.party_name ?? "Cari ekstre"}</h1>{data && <p>Cari ekstre</p>}</div>
      {data && canWriteLedger && <div className="heading-actions">
        {user.role === "ADMIN" && <button className="button" disabled={!!activeAction} onClick={() => open({ kind: "opening" })}>Açılış bakiyesi</button>}
        <button className="button primary" disabled={!!activeAction} onClick={() => open({ kind: "payment" })}><Plus size={16} /> Tahsilat kaydet</button>
      </div>}
    </div>
    {notice && <p className="ledger-notice" role="status">{notice}</p>}
    <Problem error={query.error} retry={() => void query.refetch()} />
    {query.isPending && <p role="status">Ekstre yükleniyor…</p>}
    {data && <>
      <dl className="metrics">
        <div><dt>Dönem başı devir</dt><dd>{moneyLabel(data.opening_balance)}</dd></div>
        <div><dt>Dönem borcu</dt><dd>{moneyLabel(data.total_debit)}</dd></div>
        <div><dt>Dönem alacağı</dt><dd>{moneyLabel(data.total_credit)}</dd></div>
        <div><dt>Dönem sonu bakiye</dt><dd>{moneyLabel(data.closing_balance)}</dd><span className="muted">{balanceLabel(data.closing_balance)}</span></div>
      </dl>
      {activeAction && <EntryForm key={activeAction.kind === "reverse" ? activeAction.entry.id : activeAction.kind}
        action={activeAction} partyId={data.party_id} token={token} initialInvoice={startingInvoice}
        onComplete={close} />}
      <section className="panel">
        <form className="filters ledger-filters" key={from + to} onSubmit={event => {
          event.preventDefault();
          if (activeAction) return;
          const form = new FormData(event.currentTarget);
          setParams(queryString({ from: String(form.get("from") ?? ""), to: String(form.get("to") ?? ""), invoice: startingInvoice }));
        }}>
          <Input label="Dönem başlangıcı" type="date" name="from" defaultValue={filters.from} disabled={!!activeAction} />
          <Input label="Dönem sonu" type="date" name="to" defaultValue={filters.to} disabled={!!activeAction} />
          <button className="button" disabled={!!activeAction}>Filtrele</button>
          {(filters.from || filters.to) && <button className="text-button" type="button" disabled={!!activeAction}
            onClick={() => setParams(queryString({ invoice: startingInvoice }))}>Tüm dönem</button>}
        </form>
        <div className="table-scroll" role="region" tabIndex={0} aria-label="Cari hareketler tablosu">
          <table>
            <thead><tr><th>Tarih</th><th>Hareket</th><th>Belge / açıklama</th><th>Borç</th><th>Alacak</th>
              <th>Yürüyen bakiye</th>{canWriteLedger && <th>İşlem</th>}</tr></thead>
            <tbody>{data.entries.map(entry => {
              const canReverse = !entry.reversed && entry.entry_type !== "INVOICE" &&
                entry.entry_type !== "REVERSAL" && canWriteLedger;
              return <tr key={entry.id}>
                <td>{dateLabel(entry.entry_date)}</td>
                <td>{entryLabels[entry.entry_type]}
                  {entry.payment_method && <small>{paymentMethods[entry.payment_method]}</small>}
                  {entry.reversed && <small>Ters kayıt oluşturuldu</small>}
                </td>
                <td>
                  {entry.invoice_id && canReadInvoices(user.role)
                    ? <Link to={`/faturalar/${entry.invoice_id}`}>{entry.invoice_number ?? "Fatura detayı"}</Link>
                    : entry.invoice_number ?? null}
                  {entry.document_reference && <small>{entry.document_reference}</small>}
                  {entry.description && <small>{entry.description}</small>}
                  {!entry.invoice_id && !entry.document_reference && !entry.description && "—"}
                </td>
                <td>{/[1-9]/.test(entry.debit) ? moneyLabel(entry.debit) : "—"}</td>
                <td>{/[1-9]/.test(entry.credit) ? moneyLabel(entry.credit) : "—"}</td>
                <td>{moneyLabel(entry.balance)}</td>
                {canWriteLedger && <td>{canReverse && <button className="text-button" type="button" disabled={!!activeAction}
                  onClick={() => open({ kind: "reverse", entry })}>Ters kayıt</button>}</td>}
              </tr>;
            })}</tbody>
          </table>
        </div>
        {!data.entries.length && <p className="empty"><BookOpen size={20} />Bu dönemde cari hareket yok.</p>}
        <Pagination disabled={!!activeAction} page={page} pageSize={pageSize} total={query.data?.meta?.total ?? data.entries.length}
          onPage={next => setParams(queryString({ ...filters, invoice: startingInvoice, page: next }))} />
      </section>
    </>}
  </>;
}
