// Demo verisiyle çalışan gerçek sistemden ekran görüntüsü alır.
//
// Önkoşul: API (demo seed + demo_users.py) ve arayüz çalışıyor olmalı.
//   BASE_URL=http://127.0.0.1:5173 DEMO_PASSWORD=... node scripts/ekran-goruntuleri.mjs
// Çıktı: docs/ekran-goruntuleri/*.png (repo köküne göre).

import { chromium } from "@playwright/test";
import { mkdir } from "node:fs/promises";

const BASE = process.env.BASE_URL ?? "http://127.0.0.1:5173";
const OUT = process.env.OUT_DIR ?? "../docs/ekran-goruntuleri";
const PASSWORD = process.env.DEMO_PASSWORD;
if (!PASSWORD) throw new Error("DEMO_PASSWORD gerekli");

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch();
const failures = [];

async function newPage(viewport = { width: 1440, height: 900 }) {
  const context = await browser.newContext({
    viewport, deviceScaleFactor: 1.5, locale: "tr-TR", timezoneId: "Europe/Istanbul",
  });
  return context.newPage();
}

async function login(page, email) {
  await page.goto(BASE + "/giris");
  await page.getByLabel("E-posta").fill(email);
  await page.getByLabel("Parola").fill(PASSWORD);
  await page.getByRole("button", { name: /Giriş yap/ }).click();
  await page.waitForURL(url => !url.pathname.startsWith("/giris"), { timeout: 20_000 });
  await page.waitForLoadState("networkidle");
  const token = await page.evaluate(() => JSON.parse(sessionStorage.getItem("konvoy.session")).access_token);
  return async path => {
    const response = await page.request.get(BASE + "/api/v1" + path, { headers: { Authorization: "Bearer " + token } });
    const body = await response.json();
    if (!body.success) throw new Error(path + ": " + JSON.stringify(body.error));
    return body.data;
  };
}

async function shot(page, path, name, { fullPage = false } = {}) {
  try {
    if (path) await page.goto(BASE + path);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(600);
    await page.screenshot({ path: `${OUT}/${name}.png`, fullPage });
    console.log("ok   ", name, path ?? "");
  } catch (error) {
    failures.push(name);
    console.log("HATA ", name, path, String(error).slice(0, 200));
  }
}

const pick = (list, test) => list.find(test) ?? list[0];

// ------------------------------------------------------------------ giriş ekranı
{
  const page = await newPage();
  await shot(page, "/giris", "01-giris");
  await page.context().close();
}

// ------------------------------------------------------------------ ANADOLU yönetici
{
  const page = await newPage();
  const get = await login(page, "demo.admin@anadolu.example");
  await shot(page, "/", "02-pano", { fullPage: true });

  const jobs = await get("/transport-jobs");
  await shot(page, "/seferler", "03-seferler", { fullPage: true });
  const delivered = pick(jobs, job => job.execution_status === "DELIVERED");
  await shot(page, `/seferler/${delivered.id}`, "04-sefer-detay", { fullPage: true });
  const draft = jobs.find(job => job.execution_status === "DRAFT");
  if (draft) await shot(page, `/irsaliyeler/taslak/${draft.id}`, "05-irsaliye-taslagi", { fullPage: true });

  const notes = await get("/transport-notes");
  await shot(page, "/irsaliyeler", "06-irsaliyeler", { fullPage: true });
  const note = pick(notes, item => !item.cancelled_at && item.print_count > 1);
  await shot(page, `/irsaliyeler/${note.id}`, "07-irsaliye-detay", { fullPage: true });
  const cancelled = notes.find(item => item.cancelled_at);
  if (cancelled) await shot(page, `/irsaliyeler/${cancelled.id}`, "08-iptal-edilen-irsaliye", { fullPage: true });
  await shot(page, `/print/notes/${note.id}`, "09-irsaliye-baski", { fullPage: true });

  const invoices = await get("/invoices");
  await shot(page, "/faturalar", "10-faturalar", { fullPage: true });
  const issued = pick(invoices, invoice => invoice.status === "ISSUED");
  await shot(page, `/faturalar/${issued.id}`, "11-fatura-detay", { fullPage: true });
  const cancelledInvoice = invoices.find(invoice => invoice.status === "CANCELLED");
  if (cancelledInvoice) await shot(page, `/faturalar/${cancelledInvoice.id}`, "12-iptal-edilen-fatura", { fullPage: true });

  await shot(page, "/cariler", "13-cariler", { fullPage: true });
  const balances = await get("/parties/balances");
  const busiest = [...balances].sort((a, b) => Math.abs(Number(b.balance ?? 0)) - Math.abs(Number(a.balance ?? 0)))[0];
  const partyId = busiest?.party_id ?? busiest?.id;
  if (partyId) await shot(page, `/cariler/${partyId}`, "14-cari-ekstre", { fullPage: true });

  await shot(page, "/giderler", "15-giderler", { fullPage: true });
  await shot(page, "/kartlar/firmalar", "16-firmalar", { fullPage: true });
  await shot(page, "/kartlar/araclar", "17-araclar", { fullPage: true });
  await shot(page, "/kartlar/soforler", "18-soforler", { fullPage: true });
  await shot(page, "/kartlar/kocanlar", "19-irsaliye-kocanlari", { fullPage: true });
  await shot(page, "/kullanicilar", "20-kullanicilar", { fullPage: true });
  await shot(page, "/denetim", "21-denetim-kaydi", { fullPage: true });
  await shot(page, "/sirket-profili", "22-sirket-profili", { fullPage: true });
  await page.context().close();
}

// ------------------------------------------------------------------ operatör: yeni sefer formu
{
  const page = await newPage();
  await login(page, "demo.operator@anadolu.example");
  await shot(page, "/irsaliyeler/yeni", "23-yeni-sefer-formu", { fullPage: true });
  await page.context().close();
}

// ------------------------------------------------------------------ EGE: kiracı izolasyonu
{
  const page = await newPage();
  await login(page, "demo.admin@ege.example");
  await shot(page, "/", "24-ikinci-sirket-panosu", { fullPage: true });
  await page.context().close();
}

// ------------------------------------------------------------------ telefon görünümü
{
  const page = await newPage({ width: 390, height: 844 });
  await login(page, "demo.admin@anadolu.example");
  await shot(page, "/", "25-mobil-pano", { fullPage: true });
  await shot(page, "/irsaliyeler", "26-mobil-irsaliyeler");
  await page.context().close();
}

await browser.close();
if (failures.length) {
  console.log("Alınamayanlar:", failures.join(", "));
  process.exitCode = 1;
}
