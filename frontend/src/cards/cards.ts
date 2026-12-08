import type { QueryClient } from "@tanstack/react-query";
import type { Schema } from "../api/client";

export const cardKinds = {
  firmalar: { route: "/parties", tab: "Firmalar", title: "Firma kartı", singular: "firma", search: "Firma adı, vergi no, il veya ilçe" },
  araclar: { route: "/vehicles", tab: "Araçlar", title: "Araç kartı", singular: "araç", search: "Plaka veya araç sahibi" },
  soforler: { route: "/drivers", tab: "Şoförler", title: "Şoför kartı", singular: "şoför", search: "Şoför adı veya telefon" },
} as const;

export type CardKind = keyof typeof cardKinds;
export type Card = Schema["PartyOut"] | Schema["VehicleOut"] | Schema["DriverOut"];

export function cardName(card: Card) {
  if ("name" in card) return card.name;
  if ("plate_number" in card) return card.plate_number;
  return card.full_name;
}

export function partyRoles(card: Schema["PartyOut"]) {
  return [card.is_customer && "Müşteri", card.is_shipper && "Gönderen", card.is_receiver && "Alıcı"].filter(Boolean).join(" · ");
}

export const vehicleTypes = { TRUCK: "Kamyon", TRACTOR: "Çekici" };
export const ownershipTypes = { OWNED: "Özmal", LEASED: "Kiralık" };

export function refreshCards(cache: QueryClient) {
  for (const key of ["cards", "card", "draft-cards", "expense-reference", "balances", "statement", "jobs", "job", "notes", "dashboard", "invoice-ready"]) {
    void cache.invalidateQueries({ queryKey: [key] });
  }
}
