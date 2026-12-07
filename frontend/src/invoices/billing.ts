import type { QueryClient } from "@tanstack/react-query";
import type { Schema } from "../api/client";

export const invoiceStatuses = { DRAFT: "Taslak", ISSUED: "Düzenlendi", CANCELLED: "İptal" } satisfies Record<Schema["InvoiceSummary"]["status"], string>;

export const billingUnits: Record<string, string> = {
  TRIP: "Sefer", TON: "Ton", KG: "kg", PIECE: "Adet", PALLET: "Palet", M3: "m³",
};

export function refreshBilling(cache: QueryClient) {
  for (const key of ["invoices", "invoice-ready", "dashboard", "jobs", "job"]) {
    void cache.invalidateQueries({ queryKey: [key] });
  }
}
