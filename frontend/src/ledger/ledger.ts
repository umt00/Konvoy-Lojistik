import type { QueryClient } from "@tanstack/react-query";
import type { Schema } from "../api/client";

export const paymentMethods = {
  CASH: "Nakit", BANK_TRANSFER: "Havale / EFT", CHEQUE: "Çek", CARD: "Kart", OTHER: "Diğer",
} satisfies Record<NonNullable<Schema["LedgerEntryOut"]["payment_method"]>, string>;

export const entryLabels = {
  OPENING: "Açılış bakiyesi", INVOICE: "Fatura borcu", PAYMENT: "Tahsilat", REVERSAL: "Ters kayıt", ADJUSTMENT: "Düzeltme",
} satisfies Record<Schema["LedgerEntryOut"]["entry_type"], string>;

export function balanceLabel(amount: string) {
  if (!/[1-9]/.test(amount)) return "Bakiye kapalı";
  return amount.startsWith("-") ? "Müşteri avansı" : "Müşteri borçlu";
}

export function refreshLedger(cache: QueryClient, partyId?: number) {
  void cache.invalidateQueries({ queryKey: ["balances"] });
  void cache.invalidateQueries({ queryKey: partyId ? ["statement", String(partyId)] : ["statement"] });
  void cache.invalidateQueries({ queryKey: ["dashboard"] });
}
