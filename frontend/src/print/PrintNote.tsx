import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal, flushSync } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Printer } from "lucide-react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { api, type Schema } from "../api/client";
import { useOffice } from "../api/office";
import { Input, Problem } from "../components/ui";
import { MatbuSheet, templateVersion } from "./MatbuSheet";
import "./print.css";

type Offset = { x: number; y: number };
const zero: Offset = { x: 0, y: 0 };
const defaultPrinter = "Ofis yazıcısı";

function printerOffset(printer: string): Offset {
  try {
    const value = JSON.parse(localStorage.getItem("konvoy.print." + printer) ?? "null");
    if (value && [value.x, value.y].every(n => Number.isFinite(n) && Math.abs(n) <= 10)) return value;
  } catch {
    // Printing can still use the default when the browser blocks local storage.
  }
  return zero;
}

function overflowFields(sheet: HTMLDivElement | null) {
  return [...(sheet?.querySelectorAll<HTMLElement>("[data-print-field]") ?? [])]
    .filter(field => field.scrollHeight > field.clientHeight + 1 || field.scrollWidth > field.clientWidth + 1)
    .map(field => field.dataset.printField);
}

export function PrintNote() {
  const { token, canWrite, user } = useOffice();
  const { id } = useParams();
  const validId = /^\d+$/.test(id ?? "");
  const note = useQuery({
    queryKey: ["note", id],
    enabled: validId && canWrite,
    queryFn: ({ signal }) => api<Schema["NoteDetail"]>("/transport-notes/" + id, { token, signal }).then(r => r.data),
  });
  if (!canWrite || !validId) return <Navigate to="/irsaliyeler" replace />;

  return <>
    <Link className="back-link" to={`/irsaliyeler/${id}`}><ArrowLeft size={16} /> İrsaliye detayı</Link>
    <div className="page-heading"><div>
      <h1>Matbu baskı</h1>
      {note.data && <p>{note.data.document_number}</p>}
    </div></div>
    {note.isPending && <p role="status">İrsaliye yükleniyor…</p>}
    <Problem error={note.error} retry={() => void note.refetch()} />
    {note.data?.status === "CANCELLED" && <p>İptal edilmiş irsaliye yazdırılamaz.</p>}
    {note.data?.status === "ISSUED" && note.data.template_version !== templateVersion &&
      <p role="alert">Bu belgenin baskı şablonu desteklenmiyor.</p>}
    {note.data?.status === "ISSUED" && note.data.template_version === templateVersion &&
      <PrintWorkspace key={id} note={note.data} token={token} canCancel={user.role === "ADMIN" || user.role === "OPERATOR"} />}
  </>;
}

function PrintWorkspace({ note, token, canCancel }: { note: Schema["NoteDetail"]; token: string; canCancel: boolean }) {
  const cache = useQueryClient();
  const navigate = useNavigate();
  const sheet = useRef<HTMLDivElement>(null);
  const [printer, setPrinter] = useState(defaultPrinter);
  const [offset, setOffset] = useState<Offset>(() => printerOffset(defaultPrinter));
  const [calibration, setCalibration] = useState(() => {
    const initial = printerOffset(defaultPrinter);
    return { x: String(initial.x), y: String(initial.y) };
  });
  const [calibrationSaved, setCalibrationSaved] = useState("");
  const [attemptCount, setAttemptCount] = useState<number>();
  const [prepared, setPrepared] = useState<Schema["PrintData"]>();
  const [outcome, setOutcome] = useState<"pending" | "confirmed" | "spoiled">();
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [problem, setProblem] = useState<unknown>();
  const [printWarning, setPrintWarning] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);

  useEffect(() => {
    function finishPrintDialog() {
      setPrepared(undefined);
      setDialogOpen(false);
    }
    window.addEventListener("afterprint", finishPrintDialog);
    return () => window.removeEventListener("afterprint", finishPrintDialog);
  }, []);

  async function updateLists() {
    await Promise.all([
      cache.invalidateQueries({ queryKey: ["note", String(note.id)] }),
      cache.invalidateQueries({ queryKey: ["notes"] }),
      cache.invalidateQueries({ queryKey: ["jobs"] }),
      cache.invalidateQueries({ queryKey: ["dashboard"] }),
    ]);
  }

  async function print() {
    if (inFlight.current || dialogOpen) return;
    setProblem(undefined);
    setPrintWarning("");
    const tooLong = overflowFields(sheet.current);
    if (tooLong.length) {
      setPrintWarning(`Şablona sığmayan alanlar: ${tooLong.join(", ")}. Formu yazıcıya göndermeden önce bu bilgileri kontrol edin.`);
      return;
    }
    inFlight.current = true;
    setBusy(true);
    try {
      // BR-PRINT-02: each explicit request records one print attempt on the server.
      const { data } = await api<Schema["PrintData"]>(`/transport-notes/${note.id}/print`, { method: "POST", token });
      if (data.template_version !== templateVersion) {
        setPrintWarning("Baskı şablonu değişti. Belgeyi yeniden açın.");
        return;
      }
      flushSync(() => {
        setPrepared(data);
        setAttemptCount(data.print_count);
        setDialogOpen(true);
        setOutcome("pending");
      });
      window.print();
    } catch (error) {
      setPrepared(undefined);
      setDialogOpen(false);
      setProblem(error);
    } finally {
      await updateLists();
      inFlight.current = false;
      setBusy(false);
    }
  }

  async function cancelSpoiled() {
    if (!canCancel || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setProblem(undefined);
    try {
      await api<Schema["NoteOut"]>(`/transport-notes/${note.id}/cancel`, {
        method: "POST", token, body: { reason_code: "SPOILED_FORM" } satisfies Schema["CancelNoteRequest"],
      });
      navigate(`/irsaliyeler/taslak/${note.job_id}`, { replace: true });
    } catch (error) {
      setProblem(error);
    } finally {
      await updateLists();
      void cache.invalidateQueries({ queryKey: ["job", String(note.job_id)] });
      inFlight.current = false;
      setBusy(false);
    }
  }

  function saveCalibration(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const name = String(data.get("printer")).trim();
    if (!name) return;
    const next = { x: Number(data.get("x")), y: Number(data.get("y")) };
    try {
      localStorage.setItem("konvoy.print." + name, JSON.stringify(next));
      setCalibrationSaved("Yazıcı ayarı kaydedildi.");
    } catch {
      setCalibrationSaved("Ayar bu ekran için uygulandı. Tarayıcı ayarı kaydedemedi.");
    }
    setOffset(next);
    setPrinter(name);
  }

  async function confirmPrint() {
    if (inFlight.current || dialogOpen) return;
    inFlight.current = true;
    setBusy(true);
    setProblem(undefined);
    try {
      await api<Schema["NoteEventOut"]>(`/transport-notes/${note.id}/confirm-print`, {
        method: "POST", token, body: { print_count: attemptCount ?? note.print_count } satisfies Schema["ConfirmPrintRequest"],
      });
      setOutcome("confirmed");
    } catch (error) {
      setProblem(error);
      setOutcome(undefined);
      setAttemptCount(undefined);
    } finally {
      await updateLists();
      inFlight.current = false;
      setBusy(false);
    }
  }

  const knownCount = Math.max(note.print_count, prepared?.print_count ?? 0);
  const latestConfirmed = note.events.some(event =>
    event.event_type === "PRINT_CONFIRMED" && event.detail === String(knownCount),
  );
  const outstanding = knownCount > 0 && !latestConfirmed;
  const actionsDisabled = busy || dialogOpen;
  return <div className="print-workspace">
    <section className="panel form-section print-controls">
      <h2>Yazdırmadan önce</h2>
      <p>Yazıcıya <strong>{note.document_number}</strong> numaralı formu yerleştirin.</p>
      <p className="muted">A4 dikey, %100 ölçek. Yazdırma penceresinde kenar boşluklarını ve üstbilgi/altbilgiyi kapatın.</p>
      <p className="muted">Baskı isteği: {knownCount} · {latestConfirmed ? "Son baskı onaylandı" : "Baskı onayı yok"}</p>
      <Problem error={problem} />
      {printWarning && <p className="problem" role="alert">{printWarning}</p>}
      {(outcome === "pending" || (!outcome && outstanding)) ? <div className="print-outcome">
        <h2>Baskı sonucu</h2>
        <button className="button primary" onClick={() => void confirmPrint()} disabled={actionsDisabled}>Form doğru basıldı</button>
        <button className="button" onClick={() => void print()} disabled={actionsDisabled}>Kâğıt boş kaldı, tekrar bas</button>
        <button className="button" onClick={() => setOutcome("spoiled")} disabled={actionsDisabled}>Form bozuldu</button>
      </div> : outcome === "spoiled" ? <div className="print-outcome">
        <p>{canCancel
          ? "İptal onaylanırsa belge numarası iptal edilir ve sefer taslağa döner."
          : "Bu formu yeniden kullanmayın. İrsaliyenin iptali için yetkili bir kullanıcıya bildirin."}</p>
        {canCancel && <button className="button danger" onClick={() => void cancelSpoiled()} disabled={actionsDisabled}>Bozuk formu iptal et</button>}
        <button className="button" onClick={() => setOutcome("pending")} disabled={actionsDisabled}>Baskı sonucuna dön</button>
      </div> : outcome === "confirmed" ? <p role="status">Baskı tamamlandı. <Link className="back-link" to={`/irsaliyeler/${note.id}`}>İrsaliyeye dön</Link></p> :
        <button className="button primary print-button" onClick={() => void print()} disabled={actionsDisabled}><Printer size={16} />
          {busy ? "Baskı hazırlanıyor…" : knownCount ? "Yeniden yazdır" : "Yazdır"}
        </button>}
    </section>
    <details className="panel form-section">
      <summary>Yazıcı kalibrasyonu</summary>
      <p className="muted">Pozitif değer baskıyı sağa veya aşağı kaydırır. Ofsetler bu tarayıcıda yazıcı adına göre saklanır.</p>
      <form onSubmit={saveCalibration}><fieldset className="calibration-form" disabled={actionsDisabled}>
        <Input label="Yazıcı adı" name="printer" value={printer} maxLength={80} required onChange={event => {
          setPrinter(event.target.value);
          const next = printerOffset(event.target.value.trim());
          setOffset(next);
          setCalibration({ x: String(next.x), y: String(next.y) });
          setCalibrationSaved("");
        }} />
        <Input label="Yatay ofset (mm)" name="x" type="number" min={-10} max={10} step="0.1" required value={calibration.x}
          onChange={event => { setCalibration({ ...calibration, x: event.target.value }); setCalibrationSaved(""); }} />
        <Input label="Dikey ofset (mm)" name="y" type="number" min={-10} max={10} step="0.1" required value={calibration.y}
          onChange={event => { setCalibration({ ...calibration, y: event.target.value }); setCalibrationSaved(""); }} />
        <button className="button">Ayarı kaydet</button>
      </fieldset></form>
      {calibrationSaved && <p className="muted" role="status">{calibrationSaved}</p>}
    </details>
    <section className="panel print-preview" aria-label="Matbu baskı önizlemesi">
      <h2>Basılacak alanlar</h2>
      <div className="print-preview-scroll" tabIndex={0} role="region" aria-label="A4 baskı önizlemesi">
        <MatbuSheet snapshot={note.snapshot} issueDate={note.issue_date} sequence={note.daily_sequence} {...offset} sheetRef={sheet} />
      </div>
    </section>
    {prepared && createPortal(<div id="matbu-print-root"><MatbuSheet snapshot={prepared.snapshot}
      issueDate={note.issue_date} sequence={prepared.daily_sequence} {...offset} /></div>, document.body)}
  </div>;
}
