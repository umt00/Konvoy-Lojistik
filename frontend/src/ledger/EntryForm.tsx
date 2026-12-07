import { useDeferredValue, useEffect, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, queryString, type Schema } from "../api/client";
import { Input, moneyLabel, Problem, SelectField, todayInIstanbul } from "../components/ui";
import { entryLabels, paymentMethods, refreshLedger } from "./ledger";

export type LedgerOperation =
  | { kind: "payment" }
  | { kind: "opening" }
  | { kind: "reverse"; entry: Schema["StatementLine"] };

export function EntryForm({ action, partyId, token, initialInvoice, onComplete }: {
  action: LedgerOperation;
  partyId: number;
  token: string;
  initialInvoice: string;
  onComplete: (message?: string) => void;
}) {
  const cache = useQueryClient();
  const panel = useRef<HTMLFormElement>(null);
  const [amountError, setAmountError] = useState("");
  const [invoiceId, setInvoiceId] = useState(initialInvoice);
  const title = { payment: "Tahsilat kaydı", opening: "Açılış bakiyesi", reverse: "Ters kayıt oluştur" }[action.kind];
  const today = todayInIstanbul();
  useEffect(() => {
    panel.current?.focus();
  }, []);

  const mutation = useMutation({
    mutationFn: ({ path, body }: {
      path: string;
      body: Schema["PaymentCreate"] | Schema["OpeningCreate"] | Schema["ReverseRequest"];
    }) => api<Schema["LedgerEntryOut"]>(path, { method: "POST", body, token }),
    onSuccess: ({ data }) => {
      refreshLedger(cache, partyId);
      onComplete(`${entryLabels[data.entry_type]} kaydedildi.`);
    },
    onError: error => {
      if (!(error instanceof ApiError) || error.status === 409 || error.status >= 500) refreshLedger(cache, partyId);
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (mutation.isPending) return;
    const fields = new FormData(event.currentTarget);
    const field = (name: string) => String(fields.get(name) ?? "").trim();
    if (action.kind === "reverse") {
      const reason = field("reason");
      if (reason) mutation.mutate({ path: `/ledger/entries/${action.entry.id}/reverse`, body: { reason } });
      return;
    }

    const amount = field("amount").replace(",", ".");
    if (!/^\d{1,16}(\.\d{1,2})?$/.test(amount) || !/[1-9]/.test(amount)) {
      setAmountError("Sıfırdan büyük bir tutar girin. En fazla iki ondalık hane kullanın.");
      return;
    }
    setAmountError("");
    if (action.kind === "payment") {
      const body: Schema["PaymentCreate"] = {
        party_id: partyId, amount, payment_date: field("date"),
        payment_method: field("payment_method") as Schema["PaymentCreate"]["payment_method"],
        document_reference: field("document_reference") || null, description: field("description") || null,
        invoice_id: invoiceId ? Number(invoiceId) : null,
      };
      mutation.mutate({ path: "/ledger/payments", body });
    } else {
      const body: Schema["OpeningCreate"] = {
        party_id: partyId, amount, entry_date: field("date"),
        direction: field("direction") === "CREDIT" ? "CREDIT" : "DEBIT", description: field("description") || null,
      };
      mutation.mutate({ path: "/ledger/opening", body });
    }
  }

  return <form ref={panel} tabIndex={-1} className="panel form-section ledger-entry" aria-label={title} onSubmit={submit}>
    <h2>{title}</h2>
    <Problem error={mutation.error} />
    {action.kind === "reverse" ? <>
      <p className="muted">{entryLabels[action.entry.entry_type]} · {moneyLabel(/[1-9]/.test(action.entry.debit) ? action.entry.debit : action.entry.credit)}. Asıl hareket ekstrede kalır, tutar karşı tarafa yazılır.</p>
      <Input label="Ters kayıt gerekçesi" name="reason" required maxLength={480} disabled={mutation.isPending} />
    </> : <fieldset className="form-grid" disabled={mutation.isPending}>
      <Input label="Tutar (TL)" name="amount" inputMode="decimal" maxLength={19} required error={amountError}
        onChange={() => { if (amountError) setAmountError(""); }} />
      <Input label={action.kind === "payment" ? "Tahsilat tarihi" : "Açılış tarihi"} name="date" type="date"
        defaultValue={today} max={today} required />
      {action.kind === "payment" ? <>
        <SelectField label="Tahsilat yöntemi" name="payment_method" defaultValue="" required>
          <option value="">Seçin</option>
          {Object.entries(paymentMethods).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </SelectField>
        <Input label="Dekont / çek no" name="document_reference" maxLength={100} />
        <InvoiceReference partyId={partyId} token={token} value={invoiceId} onChange={setInvoiceId} />
      </> : <SelectField label="Bakiye yönü" name="direction" defaultValue="DEBIT">
        <option value="DEBIT">Borç · müşteri bize borçlu</option>
        <option value="CREDIT">Alacak · müşteri avansı</option>
      </SelectField>}
      <Input label="Açıklama" name="description" maxLength={500} />
    </fieldset>}
    <div className="form-actions">
      <button className="button" type="button" disabled={mutation.isPending} onClick={() => onComplete()}>Vazgeç</button>
      <button className="button primary" disabled={mutation.isPending}>{mutation.isPending ? "Kaydediliyor…" :
        action.kind === "reverse" ? "Ters kaydı onayla" : action.kind === "payment" ? "Tahsilatı kaydet" : "Açılışı kaydet"}</button>
    </div>
  </form>;
}

function InvoiceReference({ partyId, token, value, onChange }: {
  partyId: number; token: string; value: string; onChange: (value: string) => void;
}) {
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const options = useQuery({
    queryKey: ["invoices", "ledger-reference", partyId, q],
    queryFn: ({ signal }) => api<Schema["InvoiceSummary"][]>("/invoices" +
      queryString({ status: "ISSUED", customer_id: partyId, q, page_size: 25 }), { token, signal }),
  });
  const selected = useQuery({
    queryKey: ["invoice", value],
    enabled: !!value && !options.data?.data.some(row => String(row.id) === value),
    queryFn: ({ signal }) => api<Schema["InvoiceDetail"]>("/invoices/" + value, { token, signal }).then(result => result.data),
  });
  const rows = options.data?.data ?? [];
  const selectedInList = rows.some(row => String(row.id) === value);
  const selectedMatches = selected.data?.customer_id === partyId && selected.data.status === "ISSUED";
  return <div className="expense-reference">
    <Input label="Fatura numarasıyla ara" type="search" maxLength={100} value={search} onChange={event => setSearch(event.target.value)} />
    <SelectField label="İlgili fatura" value={value} onChange={event => onChange(event.target.value)}>
      <option value="">Bağlantı yok</option>
      {value && !selectedInList && <option value={value}>{selectedMatches ? selected.data?.invoice_number : "Seçili fatura"}</option>}
      {rows.map(row => <option key={row.id} value={row.id}>{row.invoice_number}</option>)}
    </SelectField>
    <small className="muted">Fatura bağlantısı bilgi amaçlıdır.</small>
    {options.data && (options.data.meta?.total ?? 0) > rows.length && <small className="muted">Diğer faturalar için aramayı daraltın.</small>}
    <Problem error={options.error ?? selected.error} retry={() => {
      void options.refetch();
      if (selected.error) void selected.refetch();
    }} />
    {value && !selectedInList && selected.data && !selectedMatches && <small className="problem" role="alert">
      Fatura düzenlenmiş olmalı ve bu müşteriye ait olmalı.
    </small>}
  </div>;
}
