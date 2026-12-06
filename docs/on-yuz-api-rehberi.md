# Ön Yüz İçin API Rehberi

> Kimin için: Konvoy ön yüzünü (web arayüzü) yazan ekip.
> Sözleşmenin tam hâli: [`docs/api/openapi.json`](api/openapi.json). Tip ve istemci üretmek için
> bunu kullanın (ör. `npx openapi-typescript docs/api/openapi.json -o src/api/schema.d.ts`).
> Yerelde Swagger: `http://127.0.0.1:8000/docs` (canlıda kapalıdır).
> Bu belge, sözleşmede görünmeyen **davranışları** anlatır. Çelişki görürseniz `openapi.json` ve
> backend ekibi esastır; bize yazın.

Tüm uç noktalar `/api/v1` altındadır. Sağlık kontrolleri: `GET /health/live` (yalnız süreç),
`GET /health` (veritabanı dahil).

---

## 1. Yanıt zarfı

Her yanıt (başarılı ya da hatalı) aynı biçimdedir:

```json
{ "success": true,  "data": { ... }, "error": null, "meta": { "request_id": "9f1c..." } }
```

```json
{ "success": false, "data": null,
  "error": { "code": "VALIDATION_ERROR", "message": "İstek geçersiz.",
             "details": [ { "field": "email", "rule": "value_error" } ] },
  "meta": { "request_id": "9f1c..." } }
```

- **Ekrandaki metni `error.code`'a göre seçin.** `message` Türkçe ve gösterilebilir, ama değişebilir.
  Kod listesi sabittir (aşağıda, §4).
- `details` yalnız doğrulama hatalarında gelir: hangi alan (`field`, ör. `items.0.quantity`) ve
  hangi kural (`rule`). Girilen değer **geri yazılmaz** (parola sızmasın diye).
- **`request_id`**: her yanıtın `X-Request-ID` başlığında ve `meta.request_id`'de döner. Hata
  ekranında kullanıcıya küçük harfle gösterin ("Destek kodu: 9f1c…"); sunucu günlüğünde o isteği
  bulmamızı sağlar. İsterseniz kendiniz de `X-Request-ID` gönderebilirsiniz (harf, rakam, `.`, `-`, `_`;
  8–64 karakter), aynısı döner; uymayan değer yerine yenisi üretilir.
- Liste yanıtlarında `meta` ayrıca `page`, `page_size`, `total` taşır.

## 2. Giriş, oturum ve çıkış

Giriş iki adımlıdır: parola, sonra e-postaya gelen 6 haneli kod (canlıda kapatılamaz).

```mermaid
sequenceDiagram
  participant UI as Ön yüz
  participant API as Backend
  participant Mail as E-posta
  UI->>API: POST /auth/login {email, password}
  API-->>Mail: 6 haneli kod
  API-->>UI: 200 status=mfa_required, challenge_token, masked_email
  UI->>API: POST /auth/mfa/verify {challenge_token, code}
  API-->>UI: 200 status=authenticated, access_token, expires_in, user
  loop ekran açıkken, süre bitmeden
    UI->>API: POST /auth/refresh (Bearer eski token)
    API-->>UI: 200 yeni access_token, expires_in
  end
  UI->>API: POST /auth/logout (Bearer)
  API-->>UI: 200 (tüm cihazlarda oturum düşer)
```

**Adım adım**

1. `POST /auth/login` → `data.status`'a bakın:
   - `mfa_required`: `challenge_token`'ı (yalnız bellekte) saklayın, kod ekranına geçin.
     `masked_email` ("k***@gmail.com") kodun nereye gittiğini göstermek içindir.
   - `authenticated`: yalnız geliştirmede, MFA kapalıyken gelir. Ön yüz iki durumu da desteklemeli.
2. `POST /auth/mfa/verify` `{challenge_token, code}` → `access_token`. Kod 10 dk geçerli, tek
   kullanımlık; **5 yanlış denemede kod yanar**, kullanıcı yeniden parola girer.
3. Kod gelmediyse `POST /auth/mfa/resend` `{challenge_token}`. İki kod arası 60 sn, saatte en çok 5
   kod. Sınırda `sent=false` ve `retry_after_seconds` döner (hata değil, 200): düğmeyi o kadar
   süre kapalı tutun ve geri sayım gösterin.
4. Her korumalı istekte: `Authorization: Bearer <access_token>`.

**Token ömrü ve sessiz yenileme**

- `expires_in` (saniye) en çok 2 saattir. Ekran açıkken, **kalan süre 10 dakikanın altına inince**
  `POST /auth/refresh` çağırın (gövde yok, mevcut token Bearer olarak). Yeni token eskisinin yerine
  geçer; kullanıcı kod girmez.
- Bir girişin yenilemeyle uzayabileceği **mutlak üst sınır 10 saattir** (iş günü). Dolunca refresh
  `401` verir: giriş ekranına yönlendirin.
- **Süresi dolmuş token yenilenemez.** Bilgisayar uykudan uyanınca token ölmüşse 401 → giriş ekranı.
- Token'ı **bellekte** ya da `sessionStorage`'da tutun; `localStorage` önerilmez (XSS ile çalınırsa
  uzun süre geçerli kalır). Çerez kullanılmaz, CSRF koruması gerekmez.

**Token'ı geçersiz kılan durumlar (anında 401):** çıkış; parola değişimi; kullanıcının rolünün
değişmesi; kullanıcının ya da şirketin pasifleştirilmesi; yöneticinin oturumları düşürmesi.
Hepsinde yapılacak aynı: token'ı silin, giriş ekranına gidin.

**Çıkış:** `POST /auth/logout`, kullanıcının **tüm cihazlardaki** oturumlarını düşürür (tek cihaz
çıkışı yoktur, bilinçli karar). Yanıttan sonra token'ı kendi tarafınızda da silin.

`GET /auth/me`: giriş yapmış kullanıcı (`id`, `tenant_id`, `email`, `full_name`, `role`). Sayfa
yenilendiğinde token hâlâ geçerli mi diye bakmak için kullanın.

## 3. Davet ve parola sıfırlama bağlantıları

E-postadaki bağlantılar ön yüzün adresine gelir; anahtar adresin `#` kısmındadır (tarayıcı bu kısmı
sunucuya göndermez, günlüklere düşmez):

| Bağlantı | Ön yüz ne yapar |
|---|---|
| `https://<ön-yüz>/#invite=<anahtar>` | Parola belirleme ekranı → `POST /auth/accept-invite {token, password}` |
| `https://<ön-yüz>/#reset=<anahtar>` | Yeni parola ekranı → `POST /auth/reset-password {token, password}` |

- Ön yüz adresini backend `APP_PUBLIC_URL` ayarından bilir (yerelde `http://localhost:5173`).
- Anahtarı okuduktan sonra `history.replaceState` ile adresten silin (ekran görüntüsü, geçmiş).
- Başarıda `status=password_set` döner; sonraki adım **normal giriş** (parola + kod). Otomatik
  giriş yoktur.
- Geçersiz, süresi dolmuş ya da kullanılmış bağlantıların hepsi **aynı** 422 hatasını verir.
  Davet 48 saat, sıfırlama 30 dakika geçerlidir. "Yöneticinizden yeni davet isteyin" / "Yeniden
  sıfırlama isteyin" gösterin.
- Parola kuralı: 10–128 karakter, çok bilinen parolalar ve e-postanın kendisinden türetilmiş
  parolalar reddedilir. Kural ihlali: 422, `details[0] = {field: "password", rule: "password_policy"}`;
  `message` kullanıcıya gösterilecek açıklamadır. Bu durumda bağlantı **tükenmez**, kullanıcı tekrar
  deneyebilir. Büyük harf/sembol zorunluluğu yoktur; ön yüzde fazladan kural koymayın.
- `POST /auth/forgot-password {email}` her zaman aynı yanıtı verir (e-posta kayıtlı olsun ya da
  olmasın). "Kayıtlıysa bağlantı gönderildi" gösterin.

## 4. Hata kodları ve ön yüzün tepkisi

| HTTP | `error.code` | Anlamı | Ön yüz ne yapmalı |
|---|---|---|---|
| 401 | `UNAUTHORIZED` | Token yok/geçersiz/düşürülmüş, ya da giriş bilgisi yanlış | Girişteyse mesajı göster. Diğer her yerde token'ı sil, giriş ekranına git. Yeniden denemeyin. |
| 403 | `FORBIDDEN` | Giriş var, bu işlem için izin yok | "Yetkiniz yok" göster. Çıkış yaptırmayın. |
| 404 | `NOT_FOUND` | Kayıt yok **ya da başka şirkete ait** | "Bulunamadı" göster. |
| 409 | `CONCURRENT_MODIFICATION` | Kaydı siz okuduktan sonra başkası değiştirdi | Kaydı yeniden yükleyin, kullanıcıya "başkası değiştirdi" deyin. |
| 409 | `INVALID_STATE_TRANSITION`, `NOTE_ALREADY_ISSUED`, `NOTE_ALREADY_INVOICED`, `SERIES_EXHAUSTED`, `IDEMPOTENCY_KEY_REUSED`, `USER_LIMIT_REACHED`, `ADMIN_LIMIT_REACHED` | İş kuralı bu durumda izin vermiyor | `message`'ı gösterin, ekranı yenileyin. |
| 413 | `PAYLOAD_TOO_LARGE` | İstek gövdesi 1 MB'ı (logoda 512 KB) aştı | "Dosya çok büyük". Gövde okunmadan reddedilir. |
| 422 | `VALIDATION_ERROR`, `SERIES_NOT_SELECTED`, `CUSTOMER_MISMATCH` | İstek kurala uymuyor | `details[].field` ile ilgili alanı işaretleyin. |
| 429 | `RATE_LIMITED` | Çok fazla hatalı giriş denemesi | `Retry-After` başlığındaki saniye kadar düğmeyi kapatın, geri sayım gösterin. |
| 500 | `INTERNAL_ERROR` | Beklenmeyen hata | "Bir hata oluştu" + `request_id`. Ayrıntı asla dönmez. |

Notlar:
- Başarısız girişte (e-posta yok, parola yanlış, hesap pasif) hep **aynı** 401 ve aynı mesaj döner.
  "Bu e-posta kayıtlı değil" gibi bir ayrım göstermeyin; backend bilerek vermez.
- Giriş deneme sınırı: aynı e-postaya 15 dakikada 5 hatalı deneme, aynı IP'den 30 hatalı deneme →
  15 dakika 429.
- **Bilinmeyen alan gönderilirse 422** (`rule: "extra_forbidden"`). Formdan gelen nesneyi olduğu
  gibi göndermeyin; yalnız sözleşmedeki alanları gönderin. Yanıtta gelen bir nesneyi (ör. `id`,
  `created_at` içeren) aynen geri PATCH'lemek de 422 verir.

## 5. Yetki (roller ve izinler)

`/auth/me` yalnız `role` döndürür. Menü ve düğmeleri gizlemek için aşağıdaki tabloyu kullanın;
**karar her zaman backend'dedir** (gizlenmemiş bir düğme 403 alır, sorun değil).

| İzin | ADMIN | OPERATOR | FINANCE | DISPATCHER | VIEWER |
|---|:-:|:-:|:-:|:-:|:-:|
| Sefer/irsaliye görme (`transport:read`) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Sefer girme/düzenleme (`transport:write`) | ✓ | ✓ | | ✓ | |
| Teslim/iptal (`transport:manage`) | ✓ | ✓ | | | |
| İrsaliye yazdırma (`note:print`) | ✓ | ✓ | | ✓ | |
| İrsaliye iptali (`note:cancel`) | ✓ | ✓ | | | |
| Kartları görme (`master:read`) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Kart açma/düzenleme (`master:write`) | ✓ | ✓ | | | |
| Koçan yönetimi (`series:manage`) | ✓ | | | | |
| Gider görme / girme (`expense:read` / `write`) | ✓ | ✓ / ✓ | | | ✓ / |
| Yapay zekâ ile taslak (`ai:use`) | ✓ | ✓ | | | |
| Fatura görme / yazma (`invoice:*`) | ✓ | | ✓ / ✓ | | ✓ / |
| Cari görme / tahsilat (`ledger:read` / `write`) | ✓ | | ✓ / ✓ | | ✓ / |
| Açılış bakiyesi (`ledger:opening`) | ✓ | | | | |
| Kullanıcı yönetimi (`user:manage`) | ✓ | | | | |
| Denetim kaydı (`audit:read`) | ✓ | | | | |

Kaynak: `backend/app/core/permissions.py`. Rol değişirse kullanıcının token'ı anında düşer (401).

## 6. Sınırlar

| Konu | Sınır |
|---|---|
| Sayfalama | `page` 1–10.000, `page_size` 1–100. Aşan değer 422. |
| Arama metni (`q`) | En çok 100 karakter |
| Metin alanları | Her alanın en çok uzunluğu `openapi.json`'da (`maxLength`). Form alanına aynı sınırı koyun. |
| Ad soyad | 1–150 karakter (baştaki/sondaki boşluk kırpılır) |
| Parola | 10–128 karakter (giriş isteğinde 1–128) |
| İstek gövdesi | 1 MB |
| Logo | PNG, JPEG ya da SVG; en çok 512 KB; en çok 4000×4000 piksel (10 milyon piksel). SVG'de script, olay işleyicisi, dış kaynak ve DOCTYPE yasak. |
| Plaka | Yalnız A–Z ve rakam (Türkçe karakter yok); boşluk, tire ve nokta kabul edilir, backend siler ve büyük harfe çevirir (`34 abc-12` → `34ABC12`). Ham giriş en çok 32 karakter. |

**Logo yükleme** JSON değil, ham gövdedir: `POST /tenant/logo`, başlık `Content-Type: image/png`
(ya da `image/jpeg`, `image/svg+xml`), gövde dosyanın baytları. `GET /tenant/logo` görüntünün
kendisini döner ve `ETag` destekler. `DELETE /tenant/logo` kaldırır.

## 7. Tarih, saat ve para

- **Zaman damgaları** (`created_at`, `issued_at`, `delivered_at` …) **UTC**'dir ve saat dilimi
  eki **olmadan** gelir: `"2026-12-06T09:30:00"`. Ekranda göstermeden önce UTC olarak okuyun
  (ör. sonuna `Z` ekleyip `new Date("2026-12-06T09:30:00Z")`), sonra Türkiye saatine çevirin.
  Aksi hâlde saatler 3 saat kayar. Saniye hassasiyetindedir.
- **İş tarihleri** (`issue_date`, `invoice_date`, `expense_date`, filtrelerdeki `from`/`to`)
  Türkiye yerel takvim günüdür: `"2026-12-06"`, saat yok, çevirmeyin.
- **Para ve miktar** JSON'da **metin** olarak gelir: `"12500.50"`. `parseFloat` ile hesap yapmayın
  (kuruş hatası); göstermek için biçimlendirin, hesap gerekiyorsa ondalık kütüphanesi kullanın.
  Gönderirken de metin ya da sayı olarak gönderebilirsiniz; metin önerilir.

## 8. Eşzamanlılık ve çift tıklama

- **`row_version`**: düzenlenebilen kayıtlar (ör. sefer) `row_version` taşır. Düzenleme isteğinde
  okuduğunuz `row_version`'ı geri gönderin; arada başkası değiştirdiyse 409
  `CONCURRENT_MODIFICATION` döner. Kaydı yeniden yükleyin.
- **`Idempotency-Key`** (isteğe bağlı başlık, kesinlikle önerilir): irsaliye düzenleme
  (`POST /transport-jobs/{id}/issue-note`) isteğinde, işlem başına bir kez üretilen rastgele bir anahtar (UUID) gönderin. Ağ hatasında
  **aynı anahtarla** tekrar denerseniz ikinci belge oluşmaz, ilk belge döner (200). Yeni işlemde
  yeni anahtar üretin.
- PATCH isteklerinde gönderilmeyen alan değişmez. Yalnız değişen alanları gönderin.

## 9. Ön yüzün backend'e tanıtılması (CORS) ve adresler

- Tarayıcı, ön yüz başka bir adresten backend'e istek atınca izin ister (CORS). Backend'in
  `CORS_ORIGINS` ayarına ön yüzün **tam adresi** yazılır (ör. `http://localhost:5173`,
  `https://konvoy.ornek.com`), birden çoksa virgülle. Bu ayar backend ekibindedir; yeni bir adres
  (test ortamı, farklı port) gerekiyorsa bize yazın.
- Canlıda ön yüz ve API aynı alan adı altındadır (Caddy), CORS gerekmez.
- Ön yüz `X-Request-ID` başlığını okuyabilir (CORS'ta açık).
- Davet/sıfırlama bağlantıları `APP_PUBLIC_URL`'e gider; ön yüzün adresi değişirse bu da güncellenir.

## 10. Güvenlik başlıkları (bilginiz olsun)

API yanıtları `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`
ve sıkı bir `Content-Security-Policy` taşır. Bunlar API yanıtları içindir; ön yüzün kendi sayfaları
için CSP'yi siz belirlersiniz (canlıda Caddy varsayılanları uygular).

## 11. Sözleşme değişince

- Backend her uç nokta değişikliğinde `docs/api/openapi.json`'ı aynı commit'te günceller (bir test
  bunu zorlar). Tip üretimini bu dosyadan yapın; dosyanın git geçmişi neyin değiştiğini gösterir.
- Hata kodları ve zarf biçimi sabittir; değişirse önceden haber veririz.
