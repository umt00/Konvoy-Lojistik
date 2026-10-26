// Sayfa tutarlılığı: app.js'in kullandığı her kimlik (id) index.html'de var mı, tehlikeli kalıp yok mu?
// (Gerçek tarayıcı olmadan yakalanabilecek en sık hata: yazım hatalı kimlik.)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = (name) => readFileSync(new URL(`../${name}`, import.meta.url), "utf-8");
const html = read("index.html");
const app = read("app.js");
// Yasak kalıplar YALNIZCA kodda aranır; yorumlardaki açıklamalar ("innerHTML kullanılmaz") sayılmaz.
const appCode = app.replace(/\/\/.*$/gm, "");

test("app.js'teki her $('...') kimliği index.html'de tanımlı", () => {
  const used = [...app.matchAll(/\$\("([^"]+)"\)/g)].map((m) => m[1]);
  assert.ok(used.length > 15);
  const defined = new Set([...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]));
  const missing = [...new Set(used)].filter((id) => !defined.has(id));
  assert.deepEqual(missing, []);
});

test("kimlikler benzersiz", () => {
  const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
  assert.equal(ids.length, new Set(ids).size);
});

test("sunucu metni asla innerHTML ile yazılmaz (XSS)", () => {
  assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(/.test(appCode));
});

test("token ve parola depolamaya/konsola yazılmaz", () => {
  assert.ok(!/localStorage|sessionStorage|document\.cookie|console\./.test(appCode));
});

test("sayfa harici (CDN) kaynak yüklemez", () => {
  assert.ok(!/(src|href)="https?:\/\//.test(html));
});

test("giriş alanları doğru autocomplete değerlerini taşır", () => {
  assert.match(html, /id="email"[^>]*autocomplete="username"/);
  assert.match(html, /id="password"[^>]*autocomplete="current-password"/);
  assert.match(html, /id="code"[^>]*autocomplete="one-time-code"/);
});

test("API adresi sayfanın geldiği makineden türetilir, sabit dış sunucu yoktur", () => {
  assert.match(appCode, /location\.hostname/);
  assert.ok(!/https?:\/\/(?!localhost|127\.0\.0\.1)[a-z0-9.-]+\.[a-z]{2,}/i.test(appCode));
});
