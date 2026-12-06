# Backend (FastAPI)

Python 3.12 · FastAPI · SQLAlchemy 2.0 (senkron) · pyodbc · PyJWT · Argon2.
Kurallar: [docs/PROJECT_SOURCE.md](../docs/PROJECT_SOURCE.md). Veritabanı kurulumu: [database/README.md](../database/README.md).

## Yerelde çalıştırma ve Swagger

Önce veritabanı ayakta ve migration'lar uygulanmış olmalı ([database/README.md](../database/README.md)).

```bash
cd backend

# 1) .env dosyanda (repo kökü) şunlar olmalı. .env.example'a bak; JWT_SECRET'ı kendin üret:
#      DATABASE_URL=...   APP_ENV=local   JWT_SECRET=$(openssl rand -hex 32)

# 2) İlk kullanıcıyı oluştur (parolayı sorar, ekranda görünmez, en az 10 karakter):
source scripts/_env.sh && .venv/bin/python scripts/create_admin.py --email siz@gmail.com

# 3) Sunucuyu başlat:
scripts/dev.sh                 # http://localhost:8000/docs
```

> **E-posta adresi önemli:** 2 adımlı doğrulama açıkken kod bu adrese gider. Gerçekten erişebildiğin
> bir adres kullan (kendi Gmail'in gibi).

### Kullanıcı (hesap) ekleme: davet akışı

Hesap açmanın asıl yolu **davettir**: bir ADMIN e-posta + rol girer, kişiye bağlantı gider, kişi **kendi parolasını**
belirler (yönetici hiçbir zaman başkasının parolasını bilmez). "Parolamı unuttum" aynı mekanizmayı kullanır.

```mermaid
sequenceDiagram
  participant A as Yönetici
  participant API as API
  participant M as E-posta
  participant U as Çalışan
  A->>API: POST /users (e-posta, ad, rol)
  API->>M: davet bağlantısı (48 sa, tek kullanımlık)
  M->>U: APP_PUBLIC_URL/#invite=ANAHTAR
  U->>API: POST /auth/accept-invite (anahtar, yeni parola)
  API-->>U: hesap etkin
  U->>API: normal giriş + e-posta kodu
```

| Uç nokta | Kim | Not |
|---|---|---|
| `POST /users`, `GET /users` | `user:manage` | Kendi şirketi; aynı e-posta ikinci kez açılamaz (genel hata) |
| `POST /users/{id}/resend-invite`, `/deactivate`, `/activate` | `user:manage` | Kendini ya da son yöneticiyi pasifleştiremez |
| `PATCH /users/{id}/role` | `user:manage` | Kendi rolünü değiştiremez; kişinin açık oturumu kapanır |
| `GET /audit-log` | `audit:read` | Kim, ne zaman, neyi değiştirdi (aşağıda) |
| `POST /auth/accept-invite`, `/auth/reset-password` | herkese açık | Anahtar + yeni parola (≥10 karakter, yaygın/e-postaya benzer olamaz) |
| `POST /auth/forgot-password` | herkese açık | Hesap olsun olmasın HER ZAMAN aynı yanıt |

Anahtar 256 bit rastgeledir, veritabanında yalnızca HMAC özeti durur, bağlantıda URL parçasında (`#`) taşınır (sunucu
günlüğüne düşmez). Davet 48 saat, sıfırlama 30 dakika geçerlidir; yeniden gönderimde 60 sn bekleme ve saatte 5 sınırı
vardır. Bağlantının adresi `APP_PUBLIC_URL` ile kurulur: **ekibin ekranı açtığı adresle aynı olmalı**.

### Roller ve izinler

Uç noktalar rol değil **izin** ister; tek kaynak [app/core/permissions.py](app/core/permissions.py). Müşterinin ekip
yapısına göre şablon rol **biz** atarız (müşteri rol editörü yok):

| Rol | Yapabildiği |
|---|---|
| `ADMIN` | her şey: kullanıcı yönetimi, denetim kaydı, açılış bakiyesi |
| `OPERATOR` | kartlar, sefer, irsaliye (yazdır/iptal), gider, AI |
| `FINANCE` | fatura, tahsilat, ekstre, ileride hakediş; sefer/irsaliye yalnız okur |
| `DISPATCHER` (irsaliye hazırlayıcı) | sefer/irsaliye girer ve yazdırır; kart açamaz, iptal edemez, para ve kullanıcı yok |
| `VIEWER` (izleyici) | her şeyi görür, hiçbir şeyi değiştiremez |

Yeni kombinasyon gerekirse: `core/context.py: Role` + `ROLE_PERMISSIONS` + `users.role` CHECK için yeni migration.
Yeni bir iş uç noktasında `Depends(require_permission(Permission.X))` kullanın (`api/deps.py`).

### Şirket ve ekip kurulumu (satış sonrası)

Müşteri e-postalarını verince tek komut şirketi ve herkesin davetini kurar; parolayı kimse bilmez:

```bash
backend/scripts/provision_tenant.sh --code ACME --title "Acme Nakliyat A.Ş." \
  --tax-office "Kadıköy VD" --tax-number 1234567890 --address "Örnek Mah. 1" \
  --invite ayse@acme.com:DISPATCHER:"Ayşe Yılmaz" \
  --invite bora@acme.com:ADMIN:"Bora Demir" \
  --invite cem@acme.com:FINANCE:"Cem Kaya"
```

Önce her şey doğrulanır (tek hata varsa hiçbir şey yazılmaz); yeni şirkette en az bir ADMIN daveti şarttır.
Docker ortamında: `deploy/dc.sh run --rm --no-deps api python scripts/provision_tenant.py ...`

Sonraki işler (aynı klasörden, Docker'da `deploy/dc.sh run --rm --no-deps api python scripts/...`):

| Ne | Komut |
|---|---|
| Paket sınırı / yapay zekâ | `set_tenant_limits.py --code ACME --max-users 5 --max-admins 2 --ai off` (`--show` gösterir) |
| Şirketi kapat / aç (sözleşme bitti, şüpheli hesaplar) | `set_tenant_limits.py --code ACME --deactivate` / `--activate` (kapatınca oturumlar hemen düşer) |
| Oturumları düşür (olay anı) | `revoke_sessions.py --email kisi@firma.com` / `--code ACME` / `--all-tenants --yes` |
| Eski giriş kodu ve bağlantıları sil (her gece) | `purge_expired_tokens.py --yes` (`--dry-run` önce sayar) |

> **Canlıda (APP_ENV=prod) onay:** `create_admin.py`, `provision_tenant.py`, `set_tenant_limits.py` ve `purge_expired_tokens.py` yazmadan önce hedef veritabanını
> gösterip onay ister: terminalde `evet` yazın ya da komuta `--yes` ekleyin (otomasyonda `--yes` şart). `demo_users.py` canlıda hiç çalışmaz.

### Denetim izi (`audit_log`)

Kim, ne zaman, neyi, eski → yeni değer; davet, rol/durum değişikliği, parola belirleme/sıfırlama, giriş başarılı ve
başarısız (bilinen kullanıcı). Kayıt işle **aynı transaction'da** yazılır, satırlar değiştirilemez/silinemez (trigger +
`DENY`), parola/token/kod hiç yazılmaz, ad ve e-posta **işlem anındaki** değeriyle durur.

* Okuma: `GET /audit-log?actor_user_id=&entity_type=&entity_id=&action=&since=&until=&page=` (yalnız `audit:read`).
* **Kural:** veri yazan her yeni uç nokta `AuditService.record(...)` çağırır ve `tests/unit/test_audit_coverage.py`
  listesine eklenir; eklenmezse test kırılır (ADR-14).
* Sınır: veritabanı sahibi (`sa`) trigger'ı kapatabilir; bu uygulama içi hesap verebilirliktir, hukuki delil değildir.
  Bilinmeyen e-postayla başarısız giriş veritabanına yazılmaz (yalnız günlük).

**İlk yönetici / terminalden hesap** (soruları soran komut; "parolayı kim belirlesin?" diye sorar):

```bash
backend/scripts/add_user.sh
.venv/bin/python scripts/create_admin.py --email kisi@sirket.com --tenant-code DEMO --role OPERATOR --invite
```

`--invite` parola sormaz, kişiye davet e-postası yollar. Aşağıdaki parolalı yol (davet yok) yalnızca ilk kurulum
ve acil durum içindir. Argümanla da verilebilir (soru sormaz):

```bash
source scripts/_env.sh
# Mevcut şirkete (örn. DEMO) yeni kullanıcı; rol: ADMIN | OPERATOR | FINANCE
.venv/bin/python scripts/create_admin.py --email kisi@sirket.com --tenant-code DEMO --role OPERATOR --full-name "Ayşe Yılmaz"
```

Yeni bir **şirket** (tenant) açmak için yeni bir `--tenant-code` ver (ve gerekirse `--tenant-title`, `--tax-number`).
E-posta adresi gerçek ve kullanıcının erişebildiği bir adres olmalı: 2 adımlı doğrulama kodu oraya gider.

### Swagger'da giriş yapma (2 adımlı doğrulama KAPALIYSA: `MFA_ENABLED=false`)
1. **http://localhost:8000/docs** adresini aç.
2. **`POST /api/v1/auth/login`** → **Try it out**, e-posta ve parolanı yaz → **Execute**.
3. Yanıttaki `data.access_token` değerini (tırnaksız) kopyala.
4. Sağ üstteki **Authorize** düğmesine yapıştır, onayla.
5. **`GET /api/v1/auth/me`** → **Execute**. Kendi bilgin dönüyorsa giriş çalışıyor.

### Swagger'da giriş yapma (2 adımlı doğrulama AÇIKSA: `MFA_ENABLED=true`)
1. **`POST /api/v1/auth/login`** → e-posta + parola → **Execute**. Yanıtta `"status": "mfa_required"`,
   `challenge_token` ve `masked_email` gelir. **E-postana 6 haneli bir kod gönderildi.**
2. **http://localhost:8025** (Mailpit posta kutusu) adresini aç, **"Konvoy giriş doğrulama kodunuz"** mailine tıkla ve kodu kopyala.
   (Gerçek SMTP kullanıyorsan kendi gelen kutuna bak, gelmediyse spam klasörüne.)
3. `challenge_token` değerini kopyala.
4. **`POST /api/v1/auth/mfa/verify`** → gövdeye şunu yaz → **Execute**:
   ```json
   { "challenge_token": "<kopyaladığın bilet>", "code": "123456" }
   ```
5. Yanıttaki `data.access_token` değerini kopyala → **Authorize**'a yapıştır → `GET /api/v1/auth/me`.

Kod **10 dakika** geçerli, **tek kullanımlık**. 5 yanlış denemede kod yanar (yeniden `login` gerekir).
Kod gelmediyse **`POST /api/v1/auth/mfa/resend`** (60 sn beklemeden sonra; saatte en fazla 5 kod).

## 2 adımlı doğrulama (2FA, e-posta kodu)

Giriş: **1) e-posta + parola, 2) e-postaya gelen 6 haneli kod**.

```
POST /auth/login       -> parola doğru -> kod e-postaya gider -> {status: "mfa_required", challenge_token}
POST /auth/mfa/verify  -> {challenge_token, code}             -> {status: "authenticated", access_token}
POST /auth/mfa/resend  -> {challenge_token}                   -> {sent, retry_after_seconds}
```

`login` yanıtındaki `status` alanı ekranı belirler (frontend `mfa_required` görünce "kodu gir" ekranını açar).

### Ayarlar (`.env`)
| Değişken | Anlamı | Varsayılan |
|---|---|---|
| `MFA_ENABLED` | 2 adımlı doğrulama açık mı | `true` (prod'da kapatılamaz) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` | Posta sunucusu; `SMTP_SECURITY`: `starttls` (587), `ssl` (465) ya da `none` | `""`, `587`, `starttls` |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | SMTP girişi (ikisi birlikte; şifre gizli) | boş |
| `MAIL_FROM` | Gönderen adres (Gmail'de `SMTP_USERNAME` ile aynı) | boş |
| `LOGIN_MAX_FAILURES` / `LOGIN_IP_MAX_FAILURES` | Parola deneme sınırı: e-posta / IP başına hata sayısı | `5` / `30` |
| `LOGIN_WINDOW_MINUTES` / `LOGIN_LOCK_MINUTES` | Sayma penceresi / kilit süresi (dk) | `15` / `15` |
| `DB_CONNECT_TIMEOUT_SECONDS` / `DB_QUERY_TIMEOUT_SECONDS` / `DB_POOL_TIMEOUT_SECONDS` | Veritabanı bağlantı kurma / tek sorgu (kilit beklemesi dahil) / havuzdan bağlantı bekleme süresi (sn, 1-300; 0 = sınırsız kabul edilmez) | `10` / `30` / `10` |
| `LOG_FORMAT` | `json` (tek satır JSON: ts, level, logger, msg, request_id, exc) ya da `text`. Boşsa prod'da `json`, diğerlerinde `text` | boş |
| `MAX_REQUEST_BODY_BYTES` | İstek gövdesi üst sınırı (bayt); aşan istek `413 PAYLOAD_TOO_LARGE`. Logo (512 KB) sığmalı; en çok 10 MiB. Caddy'deki `request_body` ile aynı tutulur | `1048576` |
| `TRUSTED_PROXIES` | Güvenilir ters vekil IP/ağları; yalnızca bunlardan gelen `X-Forwarded-For` okunur (gerçek istemci IP'si). `*` ve `/0` reddedilir. **Prod'da zorunlu**: vekil yoksa `none` | boş (başlık okunmaz) |
| `MAIL_FROM_NAME` | Gelen kutusunda görünen ad ("Konvoy <adres>") | `Konvoy` |
| `MAIL_REPLY_TO` | İsteğe bağlı yanıt adresi | boş |
| `MFA_CODE_TTL_MINUTES` | Kodun ve biletin ömrü | `10` |
| `MFA_MAX_ATTEMPTS` | Bir koddaki yanlış deneme sınırı | `5` |
| `MFA_RESEND_COOLDOWN_SECONDS` | İki kod arası bekleme | `60` |
| `MFA_MAX_CODES_PER_HOUR` | Kullanıcı başına saatlik kod sınırı | `5` |

`MFA_ENABLED=true` iken `SMTP_HOST` ve `MAIL_FROM` yoksa uygulama **açılmaz** (hata mesajı nedenini söyler).

### E-posta nereye gider?

**Geliştirme (varsayılan, hesap/şifre gerekmez): Mailpit.** `docker compose up -d mail` ile açılan sahte posta kutusudur.
Kodlar gerçek e-postaya **gitmez**, **http://localhost:8025** adresinde görünür. `.env` değerleri (`.env.example`'da hazır):
```
MFA_ENABLED=true
SMTP_HOST=localhost
SMTP_PORT=1025
SMTP_SECURITY=none
MAIL_FROM=noreply@konvoy.local
```
Mailpit mesajları bellekte tutar; konteyner yeniden başlayınca silinir. Yalnızca bu bilgisayardan erişilir.

**Gerçek e-posta (Gmail): tek komut, soruları sorar.** Yalnızca BİR KEZ yapılır (müşteri başına değil):
```bash
backend/scripts/setup_mail.sh          # Gmail adresini ve uygulama şifresini sorar, test postası yollar, .env'i yazar
backend/scripts/setup_mail.sh --preset mailpit   # yerel sahte kutuya geri dön
```
Uygulama şifresini (16 harf) Google'dan **önce** almalısın:
1. Telefondan **2 Adımlı Doğrulama** açık olmalı: myaccount.google.com → **Güvenlik** → "2 Adımlı Doğrulama". Kapalıysa
   uygulama şifreleri sayfası hiç görünmez.
2. Açıkken doğrudan **https://myaccount.google.com/apppasswords** adresine git (menüde ya da arama kutusunda
   "Uygulama şifreleri" yaz). Ad ver (örn. Konvoy) → **Oluştur** → 16 harfli şifreyi kopyala.
3. "Bu ayar hesabınız için kullanılamıyor" yazıyorsa: 2 Adımlı Doğrulama kapalıdır; ya da hesap bir işyeri/okul (Google
   Workspace) hesabıdır ve yöneticisi kapatmıştır; ya da "Gelişmiş Koruma" açıktır. Bu durumda kişisel bir Gmail hesabı
   kullan ya da başka bir SMTP hizmeti seç.

Elle yapmak istersen (kod aynıdır, yalnızca `.env`/ortam değişkeni değişir):
Gmail örneği (Google hesabında 2 Adımlı Doğrulama + 16 haneli **uygulama şifresi** gerekir; normal şifre çalışmaz):
```
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_SECURITY=starttls
SMTP_USERNAME=senin@gmail.com
SMTP_PASSWORD=<uygulama şifresi, boşluksuz>
MAIL_FROM=senin@gmail.com
```
Uygulama şifresi: myaccount.google.com/apppasswords. Ayarı denemek için (giriş akışından bağımsız):
```bash
source scripts/_env.sh && .venv/bin/python scripts/send_test_mail.py --to senin@gmail.com
```
`535` hatası = kullanıcı adı/uygulama şifresi yanlış; zaman aşımı = port/ağ. Canlıda kendi alan adınla güvenilir bir
e-posta sağlayıcısı kullan; Gmail yalnızca deneme içindir.

### Güvenlik özeti
* **İki ayrı token:** `access` (korumalı uç noktalar) ve `mfa` ("doğrulama bileti", yalnız kod doğrulamaya yarar, rol taşımaz). Farklı anahtarlarla imzalanır; biri diğerinin yerine geçemez.
* **Kod:** 6 hane, kriptografik rastgele. Veritabanında düz değil **HMAC özeti** olarak saklanır (`login_codes`), log'a/yanıta yazılmaz, sabit sürede karşılaştırılır.
* **Sınırlar:** 10 dk ömür, 5 yanlış denemede yanma, 60 sn bekleme, saatte 5 kod. Paralel tahminler sayaçı aşamaz (satır kilidi).
* **Mail yanıttan sonra gönderilir:** yanıt süresi e-postanın varlığını ele vermez; gönderim hatası yalnızca sunucu log'una (tür adıyla) yazılır.
* **MFA açıkken** yalnızca parolayla alınmış eski token'lar da geçersizdir.
* **Sınırlama:** e-posta kutusu ele geçirilirse ikinci faktör de düşer. Daha güçlüsü authenticator uygulaması (TOTP) olur; `amr` claim'i buna hazırdır.

## Testler

```bash
scripts/test.sh tests/unit         # veritabanı gerekmez
scripts/test.sh                    # hepsi; entegrasyon testleri gerçek SQL Server ister, ulaşılamazsa ATLANIR
scripts/test.sh --cov              # + kapsam raporu (app/ altında satır ve dal kapsamı)
```

**Rastgele sıra (TEST-06):** testler her çalışmada karışık sırayla koşar (`pytest-randomly`); birbirine gizlice
bağımlı test bu yolla ortaya çıkar. Çıktının başındaki `Using --randomly-seed=N` satırı, başarısız bir sırayı
aynen tekrarlamak içindir: `scripts/test.sh -p randomly --randomly-seed=N`. Geçici olarak kapatmak:
`-p no:randomly`.

Testlerde gerçek e-posta GİTMEZ (sahte gönderici) ve `JWT_SECRET` her çalışmada rastgele üretilir.

**Test veritabanı:** entegrasyon testleri gerçek SQL Server'a yazar; geliştirme/ortak veriye dokunmasın diye
`.env` içinde `TEST_DATABASE_URL` (ör. `.../ftl_test`) verilir. Kurulum (bir kez):
```bash
DATABASE_URL="<DATABASE_URL değerinde /ftl yerine /ftl_test>" backend/scripts/migrate.sh
```
Sunucu bu bilgisayar değilse ve veritabanı adı `_test` ile bitmiyorsa testler **reddedilir** (`tests/db_guard.py`).
Kalite kapısı (PR'dan önce): `uv run ruff check`, `uv run mypy`, `scripts/test.sh`.
macOS'ta `uv` komutu `.python-version` (3.12) pyenv'de kurulu değilse hata verir: `pyenv install 3.12`.

## Mimari (ADR-06)

```
api/  ->  services/  ->  repositories/  ->  models/        core/ ve schemas/ yan katmanlar
```

| Klasör | Görev |
|---|---|
| `app/api` | İnce uç noktalar; iş kuralı yok. `deps.py`: kimlik doğrulama bağımlılıkları |
| `app/services` | İş kuralları ve transaction sınırı (`with session.begin():`) |
| `app/repositories` | Veri erişimi; `TenantRepository` her sorguya `tenant_id` ekler |
| `app/models` | Veritabanı şemasına ELLE eşli ORM (`relationship` yok, OQ-13) |
| `app/schemas` | İstek/yanıt şemaları (Swagger bunlardan üretilir) |
| `app/core` | Ayarlar, güvenlik (JWT/parola/kod), e-posta, hata yönetimi, yanıt zarfı, veritabanı bağlantısı |

Her yanıt aynı zarfı kullanır: `{ success, data, error, meta{request_id} }`. Hata kodları sabittir
(`app/core/errors.py`, PROJECT_SOURCE §9.3).

## Giriş sistemi nasıl çalışır

```
login (parola)  ->  [MFA açıksa: e-posta kodu]  ->  JWT (kim, hangi şirket, rol, giriş yöntemi, süre)
her istek       ->  JWT'yi doğrula  ->  kullanıcıyı veritabanıyla TEKRAR doğrula  ->  RequestContext
```

* Erişim token'ı yalnızca HS256, **120 dk** (`JWT_EXPIRE_MINUTES`, en çok 120). İçinde: `sub`, `tid`, `role`, `amr` (`["pwd"]` ya da `["pwd","otp"]`), `ver` (kart sürümü), `sat` (giriş anı), `typ`, `iat`, `exp`.
* **Sessiz yenileme:** ekran açıkken, token bitmeden `POST /auth/refresh` çağrılır; yeni token aynı `sat`'ı taşır. Girişin mutlak üst sınırı `SESSION_MAX_HOURS` (10 saat): dolunca yeniden giriş (parola + kod) gerekir.
* **Oturum iptali:** `users.token_version` (migration 017). Çıkış (`POST /auth/logout`, tüm cihazlardan), parola sıfırlama, rol değişimi, pasife alma ve yeniden aktifleştirme bu değeri SQL içinde +1 yapar; eski token'lar 401 alır. Olay anında: `scripts/revoke_sessions.py --email ... | --code ... | --all-tenants --yes`.
* Her istekte kullanıcı veritabanından okunur: pasife alınan kullanıcı/şirket, değişen rol ya da değişen kart sürümü token'ı geçersiz kılar.
* Başarısız girişte (e-posta yok, parola yanlış, hesap pasif) hep aynı `401` ve aynı mesaj döner; yanıt süresi de eşitlenir.
* Başka şirketin kaydı için `404` döner (varlığı sızdırılmaz). `tenant_id` yalnızca token'dan gelir.
* Yeni korumalı uç nokta: `Depends(require_permission(Permission.X))` (rol değil İZİN istenir; hangi rolün hangi
  izne sahip olduğu `app/core/permissions.py`'dedir). Her uç ya herkese açık listesinde, ya "giriş yapmış herkes"
  listesinde ya da `require_permission` ile korunur; `tests/unit/test_route_classification.py` bunu denetler.
* **Veritabanı şirket duvarı (RLS):** her transaction "hangi şirket adına" etiketiyle çalışır; veritabanı yalnız o
  şirketin satırlarını gösterir ve başka şirket adına yazdırmaz (migration 018/019, `app/core/tenant_scope.py`).
  Repository'ler etiketi kendiliğinden koyar; yeni bir şirket tablosu politikaya eklenmezse test kırılır.
* Yeni bir giriş yöntemi (ör. authenticator): yeni bir kimlik kanıtlama metodu yaz, sonunda **aynı `issue_token`**'ı çağır.

### `JWT_SECRET` güvenliği
* Rastgele ve en az 32 karakter; yer tutucuyla uygulama **açılmaz**. Üretmek için: `openssl rand -hex 32`.
* Yalnızca `.env` (gitignore'da) ya da prod'da ortam değişkeni/secret yöneticisi. Repoya, log'a, sohbete, ekran görüntüsüne girmez.
* Kodda `SecretStr`: yazdırılsa bile `**********` görünür. Testler her çalışmada rastgele geçici anahtar kullanır.
* Kod özetleri ve doğrulama bileti de bu anahtardan türetilmiş anahtarlarla üretilir. Sızdığından şüphelenirsen
  değiştir: mevcut tüm token'lar ve bekleyen kodlar anında geçersiz olur (herkes yeniden giriş yapar).
* `SMTP_PASSWORD` de aynı şekilde gizlidir (`SecretStr`, yalnızca `.env`/ortam değişkeni).

## Bilinen eksikler (unutulmasın)

* Kilitleme saldırısı: biri başkasının e-postasını sürekli yanlış deneyerek 15 dk kilitleyebilir. Kısa kilit, IP sınırı ve "parolamı unuttum" ile açılma bunu hafifletir; kabul edilen ödünleşim.
* Ayrı bir "yenileme token'ı" yoktur; bunun yerine geçerli erişim token'ı `POST /auth/refresh` ile sessizce yenilenir
  (en çok `SESSION_MAX_HOURS`, 10 saat). Token'lar tarayıcıda tutulur; ön yüzün XSS'e karşı sıkı CSP kullanması gerekir.
* **E-posta değiştirme yok (OQ-25):** geçici yol eski hesabı pasifleştirip yeni adrese davet göndermektir (kişi yeni `id` alır; eski kayıtlar denetim kaydındaki ad/e-posta kopyasıyla okunur). Rol yönetimi şablon roller üzerindendir (OQ-26).
* Davette "bu e-posta zaten kayıtlı" bilgisi sızmasın diye hata genel tutulur; yönetici gerçek nedeni görmez (bilinçli ödünleşim).
* Authenticator uygulaması (TOTP) ve kurtarma kodları yok.
* Yerel geliştirmede uygulama veritabanına `sa` ile bağlanır; canlı kurulum (`deploy/compose.yml`) kısıtlı
  `ftl_app` hesabını kullanır (rol `008`, hesap `scripts/create_db_user.py`). Şirket duvarı (RLS) ikisinde de geçerlidir.
* Veritabanı bağlantısı canlıda henüz sertifika doğrulamıyor (`TrustServerCertificate=yes`); sunucu kurulumunda (adım I).

## Testler çok yavaşsa ya da "takılmış" görünüyorsa

Docker'ın sanal makinesi günlerce açık kalınca disk yazma gecikmesi bozulabilir; testler 5-10 kat
yavaşlar ve takılmış gibi görünür (kod hatası değildir). Önce ortamı ölçün:

```bash
scripts/dbhealth.sh          # Docker + SQL Server + disk yazma hızı; yavaşsa söyler
scripts/dbhealth.sh --fix    # yavaş/bozuksa Docker Desktop'ı TAMAMEN yeniden başlatır (macOS)
```

`docker restart` yetmez; Docker Desktop'ın kendisi kapatılıp açılmalıdır (`--fix` bunu yapar).
Uzun bir test koşusunu arka planda başlatacaksanız `nohup` yerine `bash -c "source scripts/_env.sh && ..."`
kullanın: macOS `nohup` çalıştırırken ODBC için gereken ortam değişkenini siler ve testler
"SQL Server'a bağlanılamadı" diye atlanır.
