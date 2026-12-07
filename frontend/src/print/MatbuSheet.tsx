import type { CSSProperties, Ref } from "react";
import type { Schema } from "../api/client";

export const templateVersion = "matbu-v1";
function printDate(date: string | null) {
  return date?.split("-").reverse().join(".") ?? null;
}

const printUnits = { TON: "Ton", KG: "kg", PIECE: "Adet", PALLET: "Palet", M3: "m³" };

export function MatbuSheet({ snapshot, issueDate, sequence, x, y, sheetRef }: {
  snapshot: Schema["NoteSnapshot"];
  issueDate: string;
  sequence: number;
  x: number;
  y: number;
  sheetRef?: Ref<HTMLDivElement>;
}) {
  function cell(label: string, value: string | number | null, left: number, top: number, width: number, height: number, small = false) {
    if (value === null || value === "") return null;
    return <div className={`matbu-value ${small ? "matbu-small" : ""}`} data-print-field={label}
      style={{ left: left + "mm", top: top + "mm", width: width + "mm", height: height + "mm" }}>{value}</div>;
  }

  // Positions are in millimeters from the top left of the repository's A4 reference form.
  return <div className="matbu-sheet" ref={sheetRef}
    style={{ "--offset-x": x + "mm", "--offset-y": y + "mm" } as CSSProperties}>
    <div className="matbu-offset">
      {cell("Taşıyıcı", snapshot.carrier_title, 133, 27, 65, 7)}
      {cell("Taşıyıcı adresi ve vergi bilgileri", [snapshot.carrier_address, [snapshot.carrier_tax_office, snapshot.carrier_tax_number].filter(Boolean).join(" · ")].filter(Boolean).join("\n"), 133, 35, 65, 16, true)}
      {cell("Alıcı", snapshot.receiver_title, 36, 48.4, 66, 4.7)}
      {cell("Alıcı vergi dairesi", snapshot.receiver_tax_office, 36, 53.2, 66, 4.7)}
      {cell("Alıcı vergi numarası", snapshot.receiver_tax_number, 36, 58, 66, 4.7)}
      {cell("Alıcı e-posta", snapshot.receiver_email, 36, 62.8, 66, 4.7, true)}
      {cell("Alıcı telefon", snapshot.receiver_phone, 36, 67.6, 66, 4.7)}
      {cell("Alıcı adresi", snapshot.receiver_address, 25, 72.4, 77, 17, true)}
      {cell("Gönderen", snapshot.shipper_title, 36, 102.1, 66, 4.7)}
      {cell("Gönderen vergi dairesi", snapshot.shipper_tax_office, 36, 106.9, 66, 4.7)}
      {cell("Gönderen vergi numarası", snapshot.shipper_tax_number, 36, 111.7, 66, 4.7)}
      {cell("Gönderen e-posta", snapshot.shipper_email, 36, 116.5, 66, 4.7, true)}
      {cell("Gönderen telefon", snapshot.shipper_phone, 36, 121.3, 66, 4.7)}
      {cell("Gönderen adresi", snapshot.shipper_address, 25, 126.1, 77, 15, true)}
      {cell("Günlük sıra", sequence, 124, 97.3, 74, 5)}
      {cell("Düzenleme tarihi", printDate(issueDate), 147, 103.4, 51, 5)}
      {cell("Fiili sevk tarihi", printDate(snapshot.dispatch_date), 145, 109.8, 53, 5)}
      {cell("Teslimat adresi", snapshot.destination, 110, 120.5, 90, 20, true)}
      {cell("Ürün kodu", snapshot.product_code, 12, 174.2, 15, 59, true)}
      {cell("Açıklama", snapshot.cargo_description, 30, 174.2, 42, 59)}
      {cell("Miktar", snapshot.quantity.replace(".", ","), 76, 174.2, 28, 12)}
      {cell("Birim", printUnits[snapshot.unit], 108, 174.2, 17, 12)}
      {cell("Notlar", snapshot.notes, 13, 249, 89, 11, true)}
      {cell("Şoför", snapshot.driver_name, 118, 247.5, 80, 4)}
      {cell("Araç plakası ve sahibi", [snapshot.vehicle_plate, snapshot.vehicle_owner_title].filter(Boolean).join(" · "), 124, 251.8, 74, 8, true)}
    </div>
  </div>;
}
