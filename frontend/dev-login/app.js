// Giriş ekranının davranışı (2 adımlı doğrulama). Derleme gerektirmez; tarayıcı doğrudan çalıştırır.
//
// Akış:   [e-posta + parola] --login--> (kod gerekli) [6 haneli kod] --verify--> [giriş tamam]
//
// Güvenlik notları (geçici şablon olsa da bunlara uyuyoruz):
//  * Sunucudan gelen hiçbir metin innerHTML'e yazılmaz (yalnızca textContent): XSS yolu yok.
//  * Parola, giriş denemesinden hemen sonra alandan silinir; hiçbir yerde saklanmaz.
//  * Erişim token'ı yalnızca BELLEKTE tutulur (localStorage/cookie yok); sayfa yenilenince oturum biter.
//    Gerçek ön yüzde token saklama yöntemi ayrıca tasarlanmalıdır.
//  * Token adres satırına ve log'a yazılmaz.

import {
  checkCode,
  checkCredentials,
  createApiClient,
  errorText,
  formatDuration,
} from "./api.js";

// Sunucudaki MFA_MAX_ATTEMPTS (5) ile aynı: yanlış denemeler yanınca kod ölür, yeniden giriş gerekir.
const MAX_CODE_ATTEMPTS = 5;
// Sunucudaki MFA_RESEND_COOLDOWN_SECONDS (60) ile aynı; ilk bekleme için tahmin, sonrası sunucudan gelir.
const RESEND_WAIT_SECONDS = 60;
const ROLE_LABELS = { ADMIN: "Yönetici", OPERATOR: "Operatör", FINANCE: "Finans" };

const $ = (id) => document.getElementById(id);

// API adresi: ekranla AYNI makinede olduğu varsayılır, böylece ekibin sunucuya kendi bilgisayarından
// (ör. http://10.1.2.3:5173) girdiğinde ekran da http://10.1.2.3:8000 adresine bağlanır.
//  * Sayfa standart portta (80/443) açıldıysa (ters vekilin arkasında, ör. https://ornek.com) API
//    AYNI kökendedir ve /api/... yoluyla ulaşılır.
//  * `?api=` ile adres elle verilebilir, ama YALNIZCA bu sayfayla aynı makine adına (ya da localhost'a):
//    kötü niyetli bir bağlantı giriş bilgilerinizi başka bir sunucuya yönlendiremesin.
function resolveApiBase() {
  const sameHost =
    location.port === ""
      ? location.origin
      : `${location.protocol}//${location.hostname}:8000`;
  const raw = new URLSearchParams(location.search).get("api");
  if (!raw) return sameHost;
  try {
    const url = new URL(raw);
    if (["localhost", "127.0.0.1", location.hostname].includes(url.hostname)) return url.origin;
  } catch {
    // geçersiz adres: varsayılana dön
  }
  return sameHost;
}

const api = createApiClient({ baseUrl: resolveApiBase() });

function freshState() {
  return {
    view: "credentials",
    busy: false,
    challengeToken: null, // 1. adımın sonunda gelen "doğrulama bileti"
    deadline: 0, // bilet/oturum bitiş zamanı (ms)
    resendAt: 0, // "tekrar gönder" en erken ne zaman (ms)
    attempts: 0, // yanlış kod sayısı
    accessToken: null,
    timer: null,
  };
}
const state = freshState();

// ---------------------------------------------------------------- küçük yardımcılar

function showNotice(text, kind) {
  const el = $("notice");
  el.textContent = text;
  el.className = kind;
  el.hidden = false;
}

function clearNotice() {
  $("notice").hidden = true;
}

function showView(name) {
  state.view = name;
  $("view-credentials").hidden = name !== "credentials";
  $("view-code").hidden = name !== "code";
  $("view-done").hidden = name !== "done";
  // Geri sayım yalnızca kod ekranında çalışır.
  clearInterval(state.timer);
  state.timer = name === "code" ? setInterval(tick, 1000) : null;
}

// Bir işlem sürerken düğmeyi kilitler (çift tıklama koruması) ve bitince geri açar.
async function guarded(buttonId, work) {
  const button = $(buttonId);
  const label = button.textContent;
  state.busy = true;
  button.disabled = true;
  button.textContent = "Bekleyin…";
  try {
    await work();
  } finally {
    state.busy = false;
    button.textContent = label;
    button.disabled = false;
    if (state.view === "code") tick();
  }
}

// Başa dön: her şeyi sıfırla, isteğe bağlı mesaj göster.
function backToStart(message, kind) {
  Object.assign(state, freshState(), { timer: state.timer });
  $("password").value = "";
  $("code").value = "";
  showView("credentials");
  clearNotice();
  if (message) showNotice(message, kind);
  $("email").focus();
}

// Saniyede bir: kalan oturum süresini ve "tekrar gönder" sayacını günceller.
function tick() {
  const now = Date.now();
  const secondsLeft = (state.deadline - now) / 1000;
  $("deadline").textContent = formatDuration(secondsLeft);
  if (secondsLeft <= 0) {
    backToStart("Giriş oturumunun süresi doldu. Lütfen yeniden giriş yapın.", "info");
    return;
  }
  if (state.busy) return;
  const wait = Math.ceil((state.resendAt - now) / 1000);
  const resend = $("btn-resend");
  resend.disabled = wait > 0;
  resend.textContent = wait > 0 ? `Tekrar gönder (${formatDuration(wait)})` : "Kodu tekrar gönder";
}

// ---------------------------------------------------------------- adımlar

function enterCodeStep(data) {
  state.challengeToken = data.challenge_token;
  state.deadline = Date.now() + data.expires_in * 1000;
  state.resendAt = Date.now() + RESEND_WAIT_SECONDS * 1000;
  state.attempts = 0;
  $("masked-email").textContent = data.masked_email;
  $("code").value = "";
  showView("code");
  tick();
  showNotice("Kod e-postanıza gönderildi. Gelmezse spam klasörüne bakın.", "info");
  $("code").focus();
}

function finish(data) {
  state.accessToken = data.access_token;
  state.challengeToken = null;
  const sessionEnd = new Date(Date.now() + data.expires_in * 1000);
  $("who-name").textContent = data.user.full_name;
  $("who-email").textContent = data.user.email;
  $("who-role").textContent = ROLE_LABELS[data.user.role] ?? data.user.role;
  $("who-tenant").textContent = String(data.user.tenant_id);
  $("who-expires").textContent =
    sessionEnd.toLocaleTimeString("tr-TR", { hour: "2-digit", minute: "2-digit" }) +
    ` (yaklaşık ${Math.round(data.expires_in / 3600)} saat sonra)`;
  $("me-result").textContent = "";
  showView("done");
  showNotice("Giriş başarılı.", "success");
}

async function onCredentials(event) {
  event.preventDefault();
  clearNotice();
  const email = $("email").value.trim();
  const password = $("password").value;
  const problem = checkCredentials(email, password);
  if (problem) return showNotice(problem, "error");

  await guarded("btn-login", async () => {
    const result = await api.login(email, password);
    $("password").value = ""; // parola ekranda/bellekte kalmasın
    if (!result.ok) return showNotice(errorText(result.error), "error");
    if (result.data.status === "mfa_required") return enterCodeStep(result.data);
    finish(result.data); // 2 adımlı doğrulama kapalıysa doğrudan giriş
  });
}

async function onCode(event) {
  event.preventDefault();
  clearNotice();
  const code = $("code").value.trim();
  const problem = checkCode(code);
  if (problem) return showNotice(problem, "error");

  await guarded("btn-verify", async () => {
    const result = await api.verifyMfa(state.challengeToken, code);
    if (result.ok) return finish(result.data);

    // Yalnızca gerçekten reddedilen kodlar sayılır (ağ kopması ya da biçim hatası sayılmaz).
    if (result.status === 401) state.attempts += 1;
    if (state.attempts >= MAX_CODE_ATTEMPTS) {
      return backToStart("Çok fazla yanlış deneme: kod geçersiz oldu. Lütfen yeniden giriş yapın.", "error");
    }
    const left = MAX_CODE_ATTEMPTS - state.attempts;
    const suffix = result.status === 401 ? ` Kalan deneme: ${left}.` : "";
    showNotice(errorText(result.error) + suffix, "error");
    $("code").value = "";
    $("code").focus();
  });
}

async function onResend() {
  if (Date.now() < state.resendAt) return;
  clearNotice();
  await guarded("btn-resend", async () => {
    const result = await api.resendMfa(state.challengeToken);
    if (!result.ok) {
      if (result.status === 401) {
        return backToStart("Giriş oturumu sona erdi. Lütfen yeniden giriş yapın.", "info");
      }
      return showNotice(errorText(result.error), "error");
    }
    const { sent, retry_after_seconds: retryAfter } = result.data;
    state.resendAt = Date.now() + retryAfter * 1000;
    if (sent) {
      state.attempts = 0; // yeni kod: deneme hakkı yenilenir
      showNotice("Yeni kod gönderildi. Önceki kod artık geçersiz.", "success");
    } else {
      showNotice(`Çok sık istediniz. ${formatDuration(retryAfter)} sonra tekrar deneyin.`, "info");
    }
  });
}

async function onMe() {
  await guarded("btn-me", async () => {
    const result = await api.me(state.accessToken);
    $("me-result").textContent = result.ok
      ? `Sunucu seni tanıdı: ${result.data.full_name} (${ROLE_LABELS[result.data.role] ?? result.data.role})`
      : `Sunucu reddetti: ${errorText(result.error)}`;
  });
}

async function onCopy() {
  try {
    await navigator.clipboard.writeText(state.accessToken);
    showNotice("Token kopyalandı. Swagger'da Authorize'a yapıştırabilirsiniz.", "success");
  } catch {
    showNotice("Kopyalanamadı. Tarayıcı izin vermedi.", "error");
  }
}

// ---------------------------------------------------------------- başlangıç

$("api-base").textContent = resolveApiBase();
$("form-credentials").addEventListener("submit", onCredentials);
$("form-code").addEventListener("submit", onCode);
$("btn-resend").addEventListener("click", onResend);
$("btn-back").addEventListener("click", () => backToStart());
$("btn-me").addEventListener("click", onMe);
$("btn-copy").addEventListener("click", onCopy);
$("btn-logout").addEventListener("click", () => backToStart("Çıkış yaptınız.", "info"));
showView("credentials");
