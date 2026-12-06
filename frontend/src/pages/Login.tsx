import { useEffect, useState, type FormEvent } from "react";
import { ArrowRight } from "lucide-react";
import { Link, Navigate, useLocation } from "react-router-dom";
import { api, type Schema } from "../api/client";
import { useSession } from "../api/session";
import { LoginPanel } from "../components/LoginPanel";
import { Input, Problem } from "../components/ui";

export function Login() {
  const { state } = useLocation();
  const { session, signIn } = useSession();
  const [challenge, setChallenge] = useState<Schema["MfaRequired"]>();
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [nextResend, setNextResend] = useState(0);
  const [clock, setClock] = useState(0);

  if (session) return <Navigate to="/" replace />;

  function cooldown(seconds: number) {
    const start = Date.now();
    setClock(start);
    setNextResend(start + seconds * 1000);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(undefined);
    try {
      const result = challenge
        ? await api<Schema["LoginAuthenticated"]>("/auth/mfa/verify", {
          method: "POST", body: { challenge_token: challenge.challenge_token, code: form.get("code") },
        })
        : await api<Schema["LoginAuthenticated"] | Schema["MfaRequired"]>("/auth/login", {
          method: "POST", body: { email: String(form.get("email")).trim(), password: form.get("password") },
        });
      if (result.data.status === "mfa_required") {
        setChallenge(result.data);
        cooldown(60);
      } else {
        signIn(result.data);
      }
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    if (!challenge) return;
    setBusy(true);
    setError(undefined);
    try {
      const { data } = await api<Schema["MfaResendData"]>("/auth/mfa/resend", {
        method: "POST", body: { challenge_token: challenge.challenge_token },
      });
      setNotice(data.sent ? "Yeni doğrulama kodu gönderildi." : "Yeni kod için biraz bekleyin.");
      cooldown(Math.max(data.retry_after_seconds, data.sent ? 60 : 1));
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  return <LoginPanel>
      <h1>{challenge ? "E-postanızı doğrulayın" : "Oturum açın"}</h1>
      {challenge && <p className="muted">{challenge.masked_email} adresine gelen 6 haneli kodu girin.</p>}
      {!challenge && state?.passwordSet && <p className="muted" role="status">Parolanız belirlendi. Şimdi giriş yapabilirsiniz.</p>}
      <Problem error={error} />
      <form className="form-stack" onSubmit={submit} key={challenge ? "code" : "credentials"}>
        {challenge
          ? <Input label="Doğrulama kodu" name="code" inputMode="numeric" autoComplete="one-time-code" required pattern="[0-9]{6}" maxLength={6} autoFocus />
          : <>
            <Input label="E-posta" name="email" type="email" autoComplete="username" required />
            <Input label="Parola" name="password" type="password" autoComplete="current-password" required maxLength={128} />
          </>}
        <button className="button primary" disabled={busy}>{busy ? "Bekleyin…" : challenge ? "Doğrula" : "Giriş yap"}<ArrowRight size={16} /></button>
      </form>
      {challenge && <div className="login-actions">
        <button className="text-button" onClick={() => { setChallenge(undefined); setError(undefined); setNotice(""); }} disabled={busy}>Girişe dön</button>
        <ResendButton clock={clock} nextResend={nextResend} onTick={setClock} busy={busy} resend={resend} />
      </div>}
      {notice && <p className="muted" role="status">{notice}</p>}
      {!challenge && <div className="login-actions"><Link className="text-button" to="/parolami-unuttum">Parolamı unuttum</Link></div>}
  </LoginPanel>;
}

function ResendButton({ clock, nextResend, onTick, busy, resend }: {
  clock: number; nextResend: number; onTick: (value: number) => void; busy: boolean; resend: () => void;
}) {
  const seconds = Math.max(0, Math.ceil((nextResend - clock) / 1000));
  useEffect(() => {
    if (!seconds) return;
    const timer = setInterval(() => onTick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [seconds, onTick]);
  return <button className="text-button" onClick={resend} disabled={busy || seconds > 0}>
    {seconds > 0 ? `Tekrar gönder (${seconds} sn)` : "Kodu tekrar gönder"}
  </button>;
}
