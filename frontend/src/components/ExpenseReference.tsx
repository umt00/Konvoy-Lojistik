import { useDeferredValue, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, queryString, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { Input, Problem, SelectField } from "./ui";

export function ExpenseReference({ kind, value, onChange, required }: {
  kind: "vehicle" | "job";
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
}) {
  const { token } = useOffice();
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const path = kind === "vehicle" ? "/vehicles" : "/transport-jobs";
  const label = kind === "vehicle" ? "Araç plakası" : "İlgili sefer";
  type Reference = Schema["VehicleOut"] | Schema["JobOut"];
  const displayName = (item: Reference) => "plate_number" in item ? item.plate_number : item.job_number;
  const choices = useQuery({
    queryKey: ["expense-reference", path, q],
    queryFn: ({ signal }) => api<Reference[]>(path + queryString({ q, page_size: 25 }), { token, signal }),
  });
  const current = useQuery({
    queryKey: ["expense-reference", path, "selected", value],
    enabled: !!value && !choices.data?.data.some(row => String(row.id) === value),
    queryFn: ({ signal }) => api<Reference>(path + "/" + value, { token, signal }).then(response => response.data),
  });
  const items = choices.data?.data ?? [];
  const missingSelection = value && !items.some(row => String(row.id) === value);

  return <div className="expense-reference">
    <Input label={kind === "vehicle" ? "Plakayla ara" : "Sefer numarasıyla ara"} type="search" value={search}
      onChange={event => setSearch(event.target.value)} maxLength={100} />
    <SelectField label={label} required={required} value={value} onChange={event => onChange(event.target.value)}>
      <option value="">{choices.isPending ? "Yükleniyor…" : required ? "Seçin" : "Seçilmedi"}</option>
      {missingSelection && <option value={value}>{current.data ? displayName(current.data) : "Seçili kayıt"}</option>}
      {items.map(item => <option key={item.id} value={item.id}>{displayName(item)}</option>)}
    </SelectField>
    {choices.data && (choices.data.meta?.total ?? 0) > items.length && <small className="muted">Daha fazla sonuç için aramayı daraltın.</small>}
    <Problem error={choices.error ?? current.error} retry={() => { void choices.refetch(); if (current.error) void current.refetch(); }} />
  </div>;
}
