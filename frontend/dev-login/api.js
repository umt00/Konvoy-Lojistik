// API istemcisi: backend'in /api/v1/auth uç noktalarıyla konuşur.
//
// Bu dosya EKRANDAN BAĞIMSIZDIR (document/window kullanmaz). Böylece hem tarayıcıda hem Node
// testlerinde çalışır ve ileride React ekranına olduğu gibi taşınabilir.
//
// Her çağrı HİÇ HATA FIRLATMAZ; şu biçimde bir sonuç döndürür:
//   { ok: true,  status, data, requestId }
//   { ok: false, status, error: { code, message, details? }, requestId }
// `error.message` sunucudan gelen Türkçe mesajdır (arayüze doğrudan gösterilebilir).

export const DEFAULT_API = "http://localhost:8000";

// Ağ hatası (sunucu kapalı, CORS engeli vb.) için yerel hata kodu.
const NETWORK_ERROR = {
  code: "NETWORK",
  message: "Sunucuya ulaşılamadı. Backend açık mı? (backend/scripts/dev.sh)",
};

export function createApiClient({ baseUrl = DEFAULT_API, fetchImpl = globalThis.fetch } = {}) {
  async function call(path, { method = "GET", body, token } = {}) {
    const headers = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    // Token YALNIZCA Authorization başlığında gider (adres satırına/log'a düşmesin).
    if (token) headers.Authorization = `Bearer ${token}`;

    let response;
    try {
      response = await fetchImpl(`${baseUrl}/api/v1${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      return { ok: false, status: 0, error: NETWORK_ERROR, requestId: null };
    }

    let payload = null;
    try {
      payload = await response.json();
    } catch {
      // JSON olmayan yanıt (ör. bir ara sunucunun hata sayfası)
    }
    const requestId = payload?.meta?.request_id ?? null;

    if (response.ok && payload?.success === true) {
      return { ok: true, status: response.status, data: payload.data, requestId };
    }
    const error = payload?.error ?? {
      code: "UNKNOWN",
      message: `Beklenmeyen yanıt (HTTP ${response.status}).`,
    };
    return { ok: false, status: response.status, error, requestId };
  }

  return {
    // 1. adım: e-posta + parola. Yanıtta data.status "mfa_required" ya da "authenticated" olur.
    login: (email, password) => call("/auth/login", { method: "POST", body: { email, password } }),
    // 2. adım: giriş yanıtındaki bilet + e-postaya gelen 6 haneli kod.
    verifyMfa: (challengeToken, code) =>
      call("/auth/mfa/verify", {
        method: "POST",
        body: { challenge_token: challengeToken, code },
      }),
    // Kod gelmediyse yenisini iste. Yanıt: { sent, retry_after_seconds }.
    resendMfa: (challengeToken) =>
      call("/auth/mfa/resend", { method: "POST", body: { challenge_token: challengeToken } }),
    // Erişim token'ının çalıştığını sunucuya sorar.
    me: (accessToken) => call("/auth/me", { token: accessToken }),
    // Davet e-postasındaki bağlantıdan gelen anahtarla KENDİ parolanı belirle (hesap etkinleşir).
    acceptInvite: (token, password) =>
      call("/auth/accept-invite", { method: "POST", body: { token, password } }),
    // "Parolamı unuttum": hesap olsun olmasın sunucu HER ZAMAN aynı yanıtı verir.
    forgotPassword: (email) => call("/auth/forgot-password", { method: "POST", body: { email } }),
    // Sıfırlama e-postasındaki bağlantıdan gelen anahtarla yeni parola belirle.
    resetPassword: (token, password) =>
      call("/auth/reset-password", { method: "POST", body: { token, password } }),
  };
}

// 422 (doğrulama) hatasını kullanıcıya anlaşılır tek cümleye çevirir. Diğer hatalarda sunucu mesajı.
export function errorText(error) {
  if (error.code !== "VALIDATION_ERROR") return error.message;
  const details = error.details ?? [];
  // Parola kuralı ihlalinde sunucunun mesajı zaten açıklayıcıdır ("en az 10 karakter", "çok yaygın"...).
  if (details.some((detail) => detail.rule === "password_policy")) return error.message;
  const fields = details.map((detail) => detail.field);
  if (fields.includes("code")) return "Kod 6 haneli rakamlardan oluşmalı.";
  if (fields.includes("email")) return "Geçerli bir e-posta adresi girin.";
  if (fields.includes("password")) return "Parola boş olamaz (en fazla 128 karakter).";
  return error.message;
}

// Parola adımının, kodu yazmadan yakalanabilecek hatalarını önceden kontrol eder (boş alan vb.).
export function checkCredentials(email, password) {
  if (!email.trim() || !email.includes("@")) return "Geçerli bir e-posta adresi girin.";
  if (!password) return "Parolanızı girin.";
  return null;
}

// Yeni parola formunun, sunucuya gitmeden yakalanabilecek hataları (asıl kural sunucudadır).
export const MIN_PASSWORD_LENGTH = 10;
export function checkNewPassword(password, confirmation) {
  if (password.length < MIN_PASSWORD_LENGTH) {
    return `Parola en az ${MIN_PASSWORD_LENGTH} karakter olmalı.`;
  }
  if (password.length > 128) return "Parola en fazla 128 karakter olabilir.";
  if (password !== confirmation) return "Parolalar aynı değil.";
  return null;
}

// Adres çubuğundaki parçadan (#invite=ANAHTAR ya da #reset=ANAHTAR) bağlantı türünü ve anahtarı çıkarır.
// Anahtar parçada taşınır: tarayıcı bunu sunucuya GÖNDERMEZ (günlüklere ve Referer'a düşmez).
export function parseLinkFragment(hash) {
  const match = /^#(invite|reset)=([A-Za-z0-9_-]{20,200})$/.exec(hash);
  return match ? { kind: match[1], token: match[2] } : null;
}

export function checkCode(code) {
  return /^\d{6}$/.test(code) ? null : "Kod 6 haneli rakamlardan oluşmalı.";
}

// Saniyeyi "09:41" biçimine çevirir.
export function formatDuration(totalSeconds) {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  const minutes = String(Math.floor(seconds / 60)).padStart(2, "0");
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}
