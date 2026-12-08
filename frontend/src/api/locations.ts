import { useQuery } from "@tanstack/react-query";
import { api, type Schema } from "./client";

/** 81 il ve ilçeleri. Liste yalnızca migration ile değişir: oturum boyunca bir kez yüklenir. */
export function useLocations(token: string) {
  return useQuery({
    queryKey: ["locations"],
    queryFn: ({ signal }) => api<Schema["ProvinceOut"][]>("/locations", { token, signal }).then(response => response.data),
    staleTime: Infinity,
    gcTime: Infinity,
  });
}

/** Listelerde ve kartta gösterilen yer: "Gebze / Kocaeli" (ilçe yoksa yalnızca il). */
export function placeLabel(card: { province_name: string | null; district_name: string | null }) {
  if (!card.province_name) return null;
  return card.district_name ? `${card.district_name} / ${card.province_name}` : card.province_name;
}
