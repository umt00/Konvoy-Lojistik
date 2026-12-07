import type { InputHTMLAttributes, ReactNode, Ref } from "react";
import { forwardRef, useId } from "react";
import { AlertCircle } from "lucide-react";
import { ApiError } from "../api/client";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement> & {
  label: string;
  error?: string;
}>(function Input({ label, error, id: suppliedId, ...props }, ref) {
  const generatedId = useId();
  const id = suppliedId ?? generatedId;
  return (
    <div className={`field ${error ? "invalid" : ""}`}>
      <input {...props} id={id} ref={ref} placeholder=" " aria-invalid={!!error}
        aria-describedby={error ? id + "-error" : props["aria-describedby"]} />
      <label htmlFor={id}>{label}</label>
      {error && <small id={id + "-error"}>{error}</small>}
    </div>
  );
});

export function SelectField({ label, children, inputRef, id: suppliedId, ...props }: React.SelectHTMLAttributes<HTMLSelectElement> & {
  label: string;
  children: ReactNode;
  inputRef?: Ref<HTMLSelectElement>;
}) {
  const generatedId = useId();
  const id = suppliedId ?? generatedId;
  return <div className="field always-float">
    <select {...props} ref={inputRef} id={id}>{children}</select>
    <label htmlFor={id}>{label}</label>
  </div>;
}

export function Problem({ error, retry }: { error: unknown; retry?: () => void }) {
  if (!error) return null;
  return <div className="problem" role="alert">
    <AlertCircle size={17} />
    <div>{error instanceof ApiError ? error.message : "Bağlantı kurulamadı. Lütfen tekrar deneyin."}
      {error instanceof ApiError && error.requestId && <small>Destek kodu {error.requestId}</small>}
    </div>
    {retry && <button type="button" className="button" onClick={retry}>Tekrar dene</button>}
  </div>;
}

const dateFormatter = new Intl.DateTimeFormat("tr-TR", { dateStyle: "medium", timeZone: "UTC" });
const currencyFormatter = new Intl.NumberFormat("tr-TR", { style: "currency", currency: "TRY" });
export const dateLabel = (date: string | null) => date ? dateFormatter.format(new Date(date.slice(0, 10) + "T00:00:00Z")) : "—";
export const moneyLabel = (amount: string) => currencyFormatter.format(amount as `${number}`);


const istanbulDate = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Europe/Istanbul", year: "numeric", month: "2-digit", day: "2-digit",
});

export function todayInIstanbul() {
  const parts = istanbulDate.formatToParts(new Date());
  return ["year", "month", "day"].map(type => parts.find(part => part.type === type)?.value).join("-");
}
