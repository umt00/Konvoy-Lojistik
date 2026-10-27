// api.js testleri: tarayıcı ve backend olmadan, sahte fetch ile (node --test test/).
import assert from "node:assert/strict";
import test from "node:test";

import {
  checkCode,
  checkCredentials,
  checkNewPassword,
  createApiClient,
  errorText,
  formatDuration,
  parseLinkFragment,
} from "../api.js";

function envelope(data, status = 200) {
  return new Response(JSON.stringify({ success: true, data, error: null, meta: { request_id: "r1" } }), { status });
}
function failure(code, message, status, details = null) {
  const body = { success: false, data: null, error: { code, message, details }, meta: { request_id: "r2" } };
  return new Response(JSON.stringify(body), { status });
}
function recorder(responder) {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    return responder(url, options);
  };
  return { calls, client: createApiClient({ baseUrl: "http://localhost:8000", fetchImpl }) };
}

test("login: parola ve e-posta GÖVDEDE gider, adres satırında değil", async () => {
  const { calls, client } = recorder(() => envelope({ status: "mfa_required", challenge_token: "T", expires_in: 600 }));
  const result = await client.login("a@b.com", "gizli-parola");

  assert.equal(result.ok, true);
  assert.equal(result.data.status, "mfa_required");
  assert.equal(result.requestId, "r1");
  assert.equal(calls[0].url, "http://localhost:8000/api/v1/auth/login");
  assert.equal(calls[0].options.method, "POST");
  assert.deepEqual(JSON.parse(calls[0].options.body), { email: "a@b.com", password: "gizli-parola" });
  assert.ok(!calls[0].url.includes("gizli-parola"));
  assert.equal(calls[0].options.headers.Authorization, undefined);
});

test("verifyMfa: bilet ve kod doğru alan adlarıyla gider", async () => {
  const { calls, client } = recorder(() => envelope({ status: "authenticated", access_token: "A" }));
  await client.verifyMfa("BILET", "042917");
  assert.equal(calls[0].url, "http://localhost:8000/api/v1/auth/mfa/verify");
  assert.deepEqual(JSON.parse(calls[0].options.body), { challenge_token: "BILET", code: "042917" });
});

test("resendMfa: yalnızca bileti gönderir", async () => {
  const { calls, client } = recorder(() => envelope({ sent: true, retry_after_seconds: 60 }));
  const result = await client.resendMfa("BILET");
  assert.equal(result.data.sent, true);
  assert.deepEqual(JSON.parse(calls[0].options.body), { challenge_token: "BILET" });
});

test("me: token yalnızca Authorization başlığında gider", async () => {
  const { calls, client } = recorder(() => envelope({ email: "a@b.com" }));
  await client.me("ERISIM-TOKENI");
  assert.equal(calls[0].options.method, "GET");
  assert.equal(calls[0].options.headers.Authorization, "Bearer ERISIM-TOKENI");
  assert.ok(!calls[0].url.includes("ERISIM-TOKENI"));
  assert.equal(calls[0].options.body, undefined);
});

test("401: sunucunun Türkçe mesajı olduğu gibi döner", async () => {
  const { client } = recorder(() => failure("UNAUTHORIZED", "E-posta veya parola hatalı.", 401));
  const result = await client.login("a@b.com", "x");
  assert.equal(result.ok, false);
  assert.equal(result.status, 401);
  assert.equal(errorText(result.error), "E-posta veya parola hatalı.");
});

test("422: alan hatası anlaşılır cümleye çevrilir", () => {
  const error = { code: "VALIDATION_ERROR", message: "İstek geçersiz.", details: [{ field: "code", rule: "string_pattern_mismatch" }] };
  assert.equal(errorText(error), "Kod 6 haneli rakamlardan oluşmalı.");
  const email = { ...error, details: [{ field: "email", rule: "value_error" }] };
  assert.equal(errorText(email), "Geçerli bir e-posta adresi girin.");
  assert.equal(errorText({ ...error, details: [] }), "İstek geçersiz.");
});

test("ağ hatası: fırlatmaz, anlaşılır hata döner", async () => {
  const client = createApiClient({ fetchImpl: async () => { throw new TypeError("Failed to fetch"); } });
  const result = await client.login("a@b.com", "x");
  assert.equal(result.ok, false);
  assert.equal(result.status, 0);
  assert.equal(result.error.code, "NETWORK");
  assert.match(result.error.message, /Backend açık mı/);
});

test("JSON olmayan yanıt: fırlatmaz, bilinmeyen hata döner", async () => {
  const { client } = recorder(() => new Response("<html>Bad gateway</html>", { status: 502 }));
  const result = await client.me("T");
  assert.equal(result.ok, false);
  assert.equal(result.error.code, "UNKNOWN");
  assert.match(result.error.message, /502/);
});

test("başarılı HTTP ama zarf başarısız ise hata sayılır", async () => {
  const { client } = recorder(() => failure("INTERNAL_ERROR", "Beklenmeyen bir hata oluştu.", 200));
  assert.equal((await client.me("T")).ok, false);
});

test("önceden kontroller", () => {
  assert.equal(checkCredentials("", "x"), "Geçerli bir e-posta adresi girin.");
  assert.equal(checkCredentials("bu-eposta-degil", "x"), "Geçerli bir e-posta adresi girin.");
  assert.equal(checkCredentials("a@b.com", ""), "Parolanızı girin.");
  assert.equal(checkCredentials("a@b.com", "x"), null);
  for (const bad of ["", "12345", "1234567", "abcdef", "12 456"]) assert.notEqual(checkCode(bad), null, bad);
  assert.equal(checkCode("042917"), null);
});

test("süre biçimi", () => {
  assert.equal(formatDuration(0), "00:00");
  assert.equal(formatDuration(65), "01:05");
  assert.equal(formatDuration(600), "10:00");
  assert.equal(formatDuration(-5), "00:00");
  assert.equal(formatDuration(3000.7), "50:00");
});

test("checkNewPassword: kısa, uzun ve uyuşmayan parolayı yakalar", () => {
  assert.match(checkNewPassword("kisa", "kisa"), /en az 10/);
  assert.match(checkNewPassword("a".repeat(129), "a".repeat(129)), /en fazla 128/);
  assert.match(checkNewPassword("uzun-parola-1", "uzun-parola-2"), /aynı değil/);
  assert.equal(checkNewPassword("uzun-parola-1", "uzun-parola-1"), null);
});

test("parseLinkFragment: yalnızca geçerli davet/sıfırlama parçasını kabul eder", () => {
  const key = "A".repeat(43);
  assert.deepEqual(parseLinkFragment(`#invite=${key}`), { kind: "invite", token: key });
  assert.deepEqual(parseLinkFragment(`#reset=${key}`), { kind: "reset", token: key });
  for (const bad of ["", "#", "#invite=", "#invite=kisa", `#other=${key}`, `#invite=${key}&x=1`, `#invite=${key}<`]) {
    assert.equal(parseLinkFragment(bad), null, bad);
  }
});

test("acceptInvite / resetPassword / forgotPassword doğru uç noktaya JSON gönderir", async () => {
  const { calls, client } = recorder(() => envelope({ status: "password_set" }));
  await client.acceptInvite("tok", "parola-12345");
  await client.resetPassword("tok2", "parola-12345");
  await client.forgotPassword("a@b.com");
  assert.deepEqual(
    calls.map((c) => [new URL(c.url).pathname, c.options.method, JSON.parse(c.options.body)]),
    [
      ["/api/v1/auth/accept-invite", "POST", { token: "tok", password: "parola-12345" }],
      ["/api/v1/auth/reset-password", "POST", { token: "tok2", password: "parola-12345" }],
      ["/api/v1/auth/forgot-password", "POST", { email: "a@b.com" }],
    ],
  );
});

test("errorText: parola kuralı ihlalinde sunucu mesajını gösterir", () => {
  const error = {
    code: "VALIDATION_ERROR",
    message: "Parola çok yaygın.",
    details: [{ field: "password", rule: "password_policy" }],
  };
  assert.equal(errorText(error), "Parola çok yaygın.");
});

test("429: kilit mesajı sunucudan olduğu gibi gösterilir", async () => {
  const { client } = recorder(() =>
    failure("RATE_LIMITED", "Çok fazla hatalı giriş denemesi. 15 dakika sonra tekrar deneyin.", 429),
  );
  const result = await client.login("a@b.com", "x");
  assert.equal(result.ok, false);
  assert.equal(result.status, 429);
  assert.equal(errorText(result.error), "Çok fazla hatalı giriş denemesi. 15 dakika sonra tekrar deneyin.");
});
