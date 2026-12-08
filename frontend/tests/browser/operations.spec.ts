import { expect, test } from "@playwright/test";
import type { Schema } from "../../src/api/client";

const user = { id: 1, tenant_id: 1, full_name: "Demo Yönetici", role: "ADMIN", email: "demo@example.com" };
const dashboard = {
  date_from: "2026-07-01", date_to: "2026-12-31", months: 6,
  jobs: { draft: 1, dispatched: 1, open_total: 2, delivered_in_period: 3 },
  unbilled: { ready_count: 2, ready_total: "850.00", incomplete_count: 1 },
};
const event = {
  id: 1, event_type: "PRINT_CONFIRMED", user_id: 1, occurred_at: "2026-12-07T09:00:00", detail: "1",
};
const snapshot = {
  carrier_title: "Demo Nakliyat", carrier_address: "Tuzla", carrier_tax_number: "1234567890", carrier_tax_office: "Tuzla",
  shipper_title: "Gönderen", shipper_address: "Tuzla", receiver_title: "Alıcı", receiver_address: "Nilüfer",
  origin: "Tuzla", destination: "Nilüfer", driver_name: "Demo Şoför", vehicle_plate: "34ABC12",
  cargo_description: "Palet", quantity: "2.000", unit: "TON", dispatch_date: "2026-12-07",
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("konvoy.session", JSON.stringify({
    access_token: "browser-test", expiresAt: Date.now() + 7_200_000,
  })));
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    const data = path === "/api/v1/auth/me" ? user : path === "/api/v1/dashboard/summary" ? dashboard : [];
    await route.fulfill({ json: { success: true, data, meta: { total: 0 } } });
  });
});

test("pano bağlantıları dönem ve eksik filtresini korur", async ({ page }) => {
  await page.goto("/");
  const delivered = page.waitForRequest(request => request.url().includes("/api/v1/transport-jobs?"));
  await page.getByRole("link", { name: "Dönemde teslim edilen", exact: true }).click();
  const deliveredParams = new URL((await delivered).url()).searchParams;
  expect(deliveredParams.get("status")).toBe("DELIVERED");
  expect(deliveredParams.get("delivered_from")).toBe("2026-07-01");
  expect(deliveredParams.get("delivered_to")).toBe("2026-12-31");

  await page.getByRole("link", { name: "Konvoy panosu" }).click();
  const incomplete = page.waitForRequest(request => request.url().includes("/api/v1/invoices/ready-items?"));
  await page.getByRole("link", { name: /Eksik fatura bilgileri/ }).click();
  expect(new URL((await incomplete).url()).searchParams.get("only_incomplete")).toBe("true");
  await expect(page.getByLabel("Yalnız eksik bilgili seferler")).toBeChecked();
});

test("mobil fatura havuzunda seçim ve kesin tutar görünür", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 850 });
  await page.route(/\/api\/v1\/invoices\/ready-items\?/, route => route.fulfill({ json: {
    success: true,
    data: ["0.10", "0.20"].map((preview_total, i) => ({
      job_id: i + 1, note_id: i + 1, document_number: `A-00000${i + 1}`, job_number: `SF-${i + 1}`,
      cargo_description: "Palet", preview_total, customer_id: 1, customer_name: "Marmara Gıda",
      delivered_at: "2026-12-07T09:00:00", vehicle_plate: "34ABC12", ready: true, missing_fields: [],
    })),
    meta: { total: 2 },
  } }));
  await page.goto("/faturalar");
  await page.getByRole("checkbox", { name: "A-000001 seç" }).check();
  await page.getByRole("checkbox", { name: "A-000002 seç" }).check();
  await expect(page.getByText(/2 irsaliye seçildi.*₺0,30/)).toBeVisible();
  expect(await page.locator(".table-scroll").evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("kaydedilmemiş irsaliye korunur", async ({ page }) => {
  await page.goto("/irsaliyeler/yeni");
  await page.getByLabel("Malın cinsi", { exact: true }).fill("Kaydedilmemiş yük");
  page.once("dialog", dialog => dialog.dismiss());
  await page.getByRole("link", { name: "Konvoy panosu" }).click();
  await expect(page.getByLabel("Malın cinsi", { exact: true })).toHaveValue("Kaydedilmemiş yük");
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("link", { name: "Konvoy panosu" }).click();
  await expect(page.getByRole("heading", { name: "Operasyon Panosu" })).toBeVisible();
});

test("baskı onayı son isteğe yazılır ve yeniden yüklemede görülür", async ({ page }) => {
  let confirmed = false;
  await page.route("**/api/v1/transport-notes/9**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/confirm-print")) {
      expect(route.request().postDataJSON()).toEqual({ print_count: 1 } satisfies Schema["ConfirmPrintRequest"]);
      confirmed = true;
      await route.fulfill({ json: { success: true, data: event } });
      return;
    }
    await route.fulfill({ json: { success: true, data: {
      id: 9, job_id: 10, job_number: "SF-10", document_number: "A-000009", daily_sequence: 1,
      issue_date: "2026-12-07", status: "ISSUED", print_count: 1, template_version: "matbu-v1",
      snapshot, events: confirmed ? [event] : [],
    } } });
  });
  await page.goto("/print/notes/9");
  await page.getByRole("button", { name: "Form doğru basıldı" }).click();
  await expect(page.getByText("Son baskı onaylandı", { exact: false })).toBeVisible();
  await page.reload();
  await expect(page.getByText("Son baskı onaylandı", { exact: false })).toBeVisible();
  await page.getByRole("link", { name: "İrsaliye detayı" }).click();
  await expect(page.getByText("Fiziksel baskı onaylandı", { exact: true })).toBeVisible();
});

test("şirket profili ve logo ham dosya olarak kaydedilir", async ({ page }) => {
  let company = {
    code: "DEMO", title: "Demo Lojistik", tax_office: "Tuzla", tax_number: "1234567890", address: "Tuzla",
    phone: null, default_vat_rate: "0.2000", default_withholding_rate: "0.2000",
    has_logo: false, logo_updated_at: null as string | null,
  };
  await page.route("**/api/v1/tenant", async route => {
    if (route.request().method() === "PATCH") {
      expect(route.request().postDataJSON()).toEqual({ title: "Test Lojistik" });
      company = { ...company, title: "Test Lojistik" };
    }
    await route.fulfill({ json: { success: true, data: company } });
  });
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB/yoEMe8AAAAASUVORK5CYII=", "base64");
  await page.route("**/api/v1/tenant/logo", async route => {
    if (route.request().method() === "GET") {
      await route.fulfill({ contentType: "image/png", body: png });
      return;
    }
    expect(route.request().headers()["content-type"]).toBe("image/png");
    expect(route.request().postDataBuffer()).toEqual(png);
    company = { ...company, has_logo: true, logo_updated_at: "2026-12-07T09:00:00Z" };
    await route.fulfill({ json: { success: true, data: company } });
  });
  await page.goto("/sirket-profili");
  await page.getByLabel("Şirket unvanı").fill("Test Lojistik");
  const saved = page.waitForResponse(response => response.request().method() === "PATCH" && response.url().endsWith("/tenant"));
  await page.getByRole("button", { name: "Profili kaydet" }).click();
  await saved;
  await page.getByLabel("Logo dosyası").setInputFiles({ name: "logo.png", mimeType: "image/png", buffer: png });
  await page.getByRole("button", { name: "Logoyu yükle" }).click();
  await expect(page.getByRole("img", { name: "Şirket logosu" })).toBeVisible();
});

test("sefer önizlemesi güncel baskı adımını gösterir ve sefer çoğaltılabilir", async ({ page }) => {
  const record = {
    id: 10, job_number: "SF-10", customer_name: "Marmara Gıda", vehicle_plate: "34ABC12",
    cargo_description: "Palet", planned_date: "2026-12-07", execution_status: "DISPATCHED",
    invoicing_status: "UNBILLED", row_version: "v1",
  };
  await page.route("**/api/v1/transport-jobs/**", async route => {
    if (route.request().url().endsWith("/duplicate")) {
      expect(route.request().method()).toBe("POST");
      await route.fulfill({ json: { success: true, data: { ...record, id: 11, job_number: "SF-11", execution_status: "DRAFT" } } });
      return;
    }
    const draft = route.request().url().endsWith("/11");
    await route.fulfill({ json: { success: true, data: draft ? { ...record, id: 11, job_number: "SF-11", execution_status: "DRAFT" } : record } });
  });
  await page.route(/\/api\/v1\/transport-jobs\?/, route =>
    route.fulfill({ json: { success: true, data: [record], meta: { total: 1 } } }));
  await page.route(/\/api\/v1\/transport-notes\?/, async route => {
    expect(new URL(route.request().url()).searchParams.get("job_id")).toBe("10");
    await route.fulfill({ json: { success: true, data: [{ id: 9, document_number: "A-000009" }] } });
  });
  await page.route("**/api/v1/transport-notes/9", route =>
    route.fulfill({ json: { success: true, data: { id: 9, print_count: 1, events: [] } } }));
  await page.goto("/seferler");
  await page.getByRole("button", { name: "SF-10 önizleme" }).click();
  const preview = page.getByRole("complementary", { name: "Seçili sefer" });
  await expect(preview.getByRole("link", { name: "Matbu baskıya geç" })).toHaveAttribute("href", "/print/notes/9");
  await page.getByRole("link", { name: "SF-10", exact: true }).click();
  await page.getByRole("button", { name: "Taslak olarak çoğalt" }).click();
  await expect(page).toHaveURL(/\/irsaliyeler\/taslak\/11$/);
  await expect(page.getByRole("heading", { name: "Taslağı düzenle" })).toBeVisible();
});

test("firma kartında il ve ilçe yazdıkça önerilir ve yalnızca listeden seçilir", async ({ page }) => {
  const locations = [
    { code: 34, name: "İstanbul", districts: [{ id: 1421, name: "Kadıköy" }] },
    { code: 41, name: "Kocaeli", districts: [{ id: 1338, name: "Gebze" }, { id: 1355, name: "Gölcük" }] },
    { code: 76, name: "Iğdır", districts: [{ id: 1398, name: "Merkez" }] },
  ];
  const posted: unknown[] = [];
  await page.route("**/api/v1/locations", route => route.fulfill({ json: { success: true, data: locations, meta: {} } }));
  await page.route("**/api/v1/parties", async route => {
    if (route.request().method() !== "POST") return route.fallback();
    posted.push(route.request().postDataJSON());
    await route.fulfill({ status: 422, json: { success: false, data: null, meta: {},
      error: { code: "VALIDATION_ERROR", message: "Denetim", details: [] } } });
  });

  await page.goto("/kartlar/firmalar/yeni");
  const province = page.getByRole("combobox", { name: "İl", exact: true });
  const district = page.getByRole("combobox", { name: "İlçe" });
  await expect(page.getByRole("listbox", { name: "İl", exact: true })).toBeHidden(); // liste baştan görünmez
  await expect(district).toBeDisabled();

  await province.fill("IGDIR"); // büyük harf, Türkçe karaktersiz
  await expect(page.getByRole("option", { name: "Iğdır" })).toBeVisible();
  await province.fill("kocae");
  await expect(page.getByRole("option")).toHaveText(["Kocaeli"]);
  await province.press("Enter");
  await expect(province).toHaveValue("Kocaeli");

  await expect(district).toBeEnabled();
  await district.fill("g");
  await expect(page.getByRole("option")).toHaveText(["Gebze", "Gölcük"]);
  await page.getByRole("option", { name: "Gebze" }).click();
  await expect(district).toHaveValue("Gebze");

  await page.getByLabel("Firma unvanı").fill("Gebze Kum A.Ş.");
  await page.getByLabel("Gönderen").check();

  // Listede olmayan il: kayıt gönderilmez, kutu uyarır.
  await province.fill("Kocaeliii");
  await page.getByRole("button", { name: "Kartı kaydet" }).click();
  await expect(page.getByText("Listeden bir il seçin.")).toBeVisible();
  expect(posted).toHaveLength(0);

  // İl değişince eski ilçe taşınmaz; doğru seçimle yalnızca kodlar gönderilir.
  await province.fill("istanbul");
  await province.press("Enter");
  await expect(district).toHaveValue("");
  await district.fill("kadik");
  await district.press("Enter");
  await page.getByRole("button", { name: "Kartı kaydet" }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]).toMatchObject({ province_code: 34, district_id: 1421 });
  expect(posted[0]).not.toHaveProperty("city");
});
