import { useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError, type Schema } from "../api/client";
import { useSession } from "../api/session";
import { LoginPanel } from "../components/LoginPanel";
import { Input, Problem } from "../components/ui";

export type AccountLink = { id: number; kind: "invite" | "reset"; token: string };
let linkId = 0;

export function consumeAccountLink(): AccountLink | undefined {
  const fragments = new URLSearchParams(window.location.hash.slice(1));
  const kind = fragments.has("invite") ? "invite" : fragments.has("reset") ? "reset" : undefined;
  if (!kind) return undefined;
  const token = fragments.get(kind) ?? "";
  window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
  return { id: ++linkId, kind, token };
}

export function ForgotPassword() {
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<unknown>();
  const pending = useRef(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current) return;
    const body = { email: String(new FormData(event.currentTarget).get("email") ?? "").trim() };
    pending.current = true;
    setBusy(true);
    setFailure(undefined);
    try {
      await api<Schema["MessageData"]>("/auth/forgot-password", { method: "POST", body });
      setSent(true);
    } catch (error) {
      setFailure(error);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return <LoginPanel>
    <h1>Parola sıfırlama</h1>
    <Problem error={failure} />
    {sent ? <p className="muted" role="status">E-posta adresi kayıtlıysa parola sıfırlama bağlantısı gönderildi.</p> :
      <form className="form-stack" onSubmit={submit}>
        <Input name="email" label="E-posta" type="email" autoComplete="email" required />
        <button className="button primary" disabled={busy}>{busy ? "Gönderiliyor…" : "Sıfırlama bağlantısı iste"}</button>
      </form>}
    <div className="login-actions"><Link className="text-button" to="/giris">Girişe dön</Link></div>
  </LoginPanel>;
}

export function SetAccountPassword({ link, onClose }: { link: AccountLink; onClose: () => void }) {
  const { clearLocalSession } = useSession();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<unknown>();
  const [mismatch, setMismatch] = useState(false);
  const [invalid, setInvalid] = useState(link.token.length < 20 || link.token.length > 200);
  const pending = useRef(false);
  const invite = link.kind === "invite";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || invalid) return;
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password") ?? "");
    if (password !== form.get("confirmation")) {
      setMismatch(true);
      return;
    }
    pending.current = true;
    setBusy(true);
    setMismatch(false);
    setFailure(undefined);
    try {
      await api<Schema["PasswordSetData"]>(invite ? "/auth/accept-invite" : "/auth/reset-password", {
        method: "POST", body: { token: link.token, password },
      });
      clearLocalSession();
      navigate("/giris", { replace: true, state: { passwordSet: true } });
      onClose();
    } catch (error) {
      if (error instanceof ApiError && error.status === 422 && !error.details.some(detail => detail.field === "password")) {
        setInvalid(true);
      } else {
        setFailure(error);
      }
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return <LoginPanel>
    <h1>{invite ? "Daveti kabul et" : "Yeni parola belirle"}</h1>
    {invalid ? <p className="muted" role="alert">{invite
      ? "Davet bağlantısı geçersiz veya süresi dolmuş. Yöneticinizden yeni davet isteyin."
      : "Sıfırlama bağlantısı geçersiz veya süresi dolmuş. Yeni bir bağlantı isteyin."}</p> : <>
      <p className="muted">Parolanız en az 10 karakter olmalı.</p>
      <Problem error={failure} />
      <form className="form-stack" onSubmit={submit}>
        <Input label="Yeni parola" name="password" type="password" autoComplete="new-password" minLength={10} maxLength={128} required />
        <Input label="Yeni parola tekrar" name="confirmation" type="password" autoComplete="new-password" minLength={10} maxLength={128} required
          error={mismatch ? "Parolalar aynı olmalı." : undefined} onChange={() => setMismatch(false)} />
        <button className="button primary" disabled={busy}>{busy ? "Kaydediliyor…" : "Parolayı kaydet"}</button>
      </form>
    </>}
    <div className="login-actions">
      <Link className="text-button" to="/giris" replace onClick={onClose}>Girişe dön</Link>
      {invalid && !invite && <Link className="text-button" to="/parolami-unuttum" replace onClick={onClose}>Yeni bağlantı iste</Link>}
    </div>
  </LoginPanel>;
}
