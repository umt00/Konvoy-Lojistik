# Üretime Hazırlık Kontrol Listesi (Konvoy backend)

> Dayanak: `Muhendislik-Yonergesi.md` sürüm 1.0 (2026-11-27). Madde numaraları o belgeye bağlıdır.
> Kapsam: backend, veritabanı, dağıtım kiti (`deploy/`). Frontend maddeleri (FE-01, FE-03..06) frontend ekibindedir.
> Durum: ✅ sağlanıyor · ⚠️ kısmen / karar gerekli · ❌ eksik · N/A bu projede yok.
> Kanıt sütunu dosya veya test adıdır. Kanıtı olmayan madde ✅ sayılmaz.
> Son güncelleme: 2026-12-05. Bu belge canlıdır: her sağlamlaştırma adımında güncellenir.

## Yönergeden bilinçli sapmalar
* Veritabanı **SQL Server**dır, yönerge PostgreSQL örnekleri verir. Eşdeğerleri: RLS → `SECURITY POLICY`,
  advisory lock → `sp_getapplock`, `RETURNING` → `OUTPUT`.
* JWT **HS256** (simetrik anahtar), yönergenin örneği RS256. Tek servis imzalayıp doğruladığı için kabul;
  algoritma sabit ve listede tek (SES-01'in amacı sağlanıyor).

## Ek A · P0 maddeleri

| Madde | Durum | Kanıt / bulgu | Plan adımı |
|---|---|---|---|
| CFG-01 Ortam adı kesin tipli, varsayılansız | ✅ | `config.py`: `app_env: Literal["local","test","prod"]`, varsayılan YOK; compose `${APP_ENV:?}` ile durur. Test: `test_app_env_has_no_default` | F |
| CFG-02 Üretimde açılış korumaları | ✅ | `config.py`: prod'da https `APP_PUBLIC_URL`, MFA zorunlu, SMTP/MAIL_FROM zorunlu, JWT anahtar uzunluğu. | — |
| CFG-03 Tehlikeli komutlar yalnız izinli ortamda | ✅ | `scripts/_safety.py`: `demo_users.py` prod'da çalışmaz; `create_admin.py`, `provision_tenant.py`, `set_tenant_limits.py` prod'da hedef DB'yi (parolasız) gösterip `evet`/`--yes` ister. `build_demo_seed.py` yalnız dosya yazar (DB'ye dokunmaz); seed dolu DB'de kendini durdurur. `revoke_sessions.py` bilinçli olarak onaysız (olay müdahalesi, yıkıcı değil). Test: `tests/unit/test_script_safety.py` | F |
| CFG-05 Sırlar kodda/imajda/logda yok | ⚠️ | `.env` git dışında, `.dockerignore` var, git geçmişinde DB şifresi bulunmadı. Otomatik secret taraması yok (CI askıda). | H |
| CFG-07 CORS allow-list | ✅ | `main.py`: yalnız `CORS_ORIGINS` listesi; boşsa middleware yok. | — |
| AUTH-01 Şifre politikası | ✅ | `core/password_policy.py`: 10–128, e-posta içeremez. Sızmış şifre listesi yok (küçük eksik). | — |
| AUTH-02 Argon2id | ✅ | `core/security.py` (pwdlib Argon2). | — |
| AUTH-03 Kullanıcı keşfi yok | ✅ | `core/security.py`: bilinmeyen kullanıcıda sahte özet doğrulaması; tek tip 401. | — |
| AUTH-04 2FA brute-force dayanımı | ✅ | `core/security.py` HMAC kod özeti + `compare_digest`; `test_mfa.py` deneme sınırı, yeniden gönderim beklemesi. | — |
| AUTH-05 Tek kullanımlık linkler | ✅ | Token HMAC özetiyle saklanır (`user_service.py`), kullanılınca açık oturumlar düşer (C). Bağlantı anahtarı adreste `#` sonrasında (`/#invite=`, `/#reset=`): sunucuya/loga gitmez; API'ye POST gövdesinde gelir. (Önceki "`GET /invitations/{token}`" bulgusu hatalıydı: böyle bir uç yok.) Test: `test_no_route_carries_a_secret_in_the_url` | G |
| AUTH-06 E-posta değiştirme akışı | N/A | E-posta değiştirme ucu yok. Eklenirse bu madde zorunlu. | — |
| SES-01 Token kısa ömürlü, sabit algoritma | ✅ | Algoritma sabit, zorunlu iddialar (`ver`, `sat` dahil) doğrulanıyor. Ömür 120 dk (`config.py` üst sınır, `test_expire_minutes_upper_limit_is_120`); `POST /auth/refresh` girişin 10 saatlik mutlak sınırını aşamaz (`test_refresh_cannot_extend_a_session_past_its_absolute_limit`). | — |
| SES-02 Her istekte DB doğrulaması | ✅ | `auth_service.resolve_context`: kullanıcı + şirket aktif mi, rol eşleşiyor mu, her istekte. | — |
| SES-03 Oturum iptali (logout, olaylar) | ✅ | `users.token_version` (017). Çıkış, parola sıfırlama, rol, pasife alma, yeniden aktifleştirme SQL içinde +1 (`UserRepository`); `tests/integration/test_sessions.py` her olayı ve eşzamanlı artışı sınar. Tasarım kararı: çıkış tüm cihazlardan. | — |
| AUTHZ-01 Her uç sınıflandırılmış | ✅ | `tests/unit/test_route_classification.py`: bağımlılık ağacı gezilir; her uç ya PUBLIC (9, gerekçeli) ya ANY_USER (4, gerekçeli) ya da `require_permission` ile izinli. Sınıfsız yeni uç testi kırar. | G |
| AUTHZ-02..04 Nesne yetkisi, görünürlük, yabancı anahtar | ✅ | Repository tenant'a bağlı (`repositories/base.py`), başka şirket kaydı bulunmaz → 404; bileşik FK'ler (`002_constraints.sql`). | — |
| AUTHZ-05 Mass assignment yok | ✅ | Tüm istek modelleri (iç içe ve liste öğeleri dahil) `extra="forbid"`; `tests/unit/test_request_schemas.py` her uç gövdesini gezer. | G |
| TEN-01 Kiracı istekten okunmaz | ✅ | `tenant_id` yalnız token'dan, repository nesnesine bağlı. | — |
| TEN-02 Otomatik filtre | ✅ | `repositories/base.py`: her sorguya `tenant_id` otomatik. | — |
| TEN-04 Bileşik yabancı anahtar | ✅ | `002_constraints.sql` (44 bileşik FK) ve sonraki migration'lar. | — |
| DB-02 Kısıtlar veritabanında | ✅ | CHECK/UNIQUE/FK + değiştirilemezlik tetikleyicileri (`004_triggers.sql`, `014_invoice_immutability.sql`). | — |
| API-01 Tek tip hata | ✅ | `core/errors.py`; `test_unhandled_error_does_not_leak_details`. | — |
| API-02 Alan sınırları | ✅ | `test_every_request_string_and_list_is_bounded`: her istek gövdesindeki (iç içe ve en dış katman dahil) metin alanında `maxLength`/sabit desen/enum, listede `maxItems` var; ondalıklar `max_digits` ile sınırlı. Plaka ham girdisi 32 karakter (`core/plates.py`). | G |
| API-03 Sayfalama sınırlı | ✅ | `_common.py`: `page ≤ 10.000`, `page_size ≤ 100`; audit uçları da ortak tanımı kullanır. Test: OpenAPI'de her sayfalı uçta sınır + 422. | G |
| API-04 Para hesabı | ✅ | `core/money.py`: `Decimal`, `ROUND_HALF_UP`. | — |
| API-06 Zaman dilimi | ✅ | `core/clock.py`: `today_istanbul`, UTC damgalar. | — |
| CON-01/02/05 Atomik geçiş, sayaçlar, kilit sonrası kontrol | ✅ (yerel) | Belge numarası ve durum geçişleri kilitli; AT-03/04 eşzamanlılık testleri yerelde (Rosetta) geçti, x86 tekrarı bekliyor. | J |
| CON-04 Toplu içe aktarma | N/A | İçe aktarma yok. | — |
| FILE-01 Yükleme boyutu | ✅ | Logo ucu 512 KB (akışta keser). Tüm API: `core/body_limit.py` 1 MiB (`MAX_REQUEST_BODY_BYTES`, bildirilen ve chunked), `413 PAYLOAD_TOO_LARGE`. Caddy: `request_body max_size 1MiB`. Test: `tests/unit/test_http_hardening.py` | E |
| FILE-02/03 Ofis dosyası, formül enjeksiyonu | N/A | Excel içe/dışa aktarma yok. | — |
| EXT-01 Dış çağrıda zaman aşımı | ✅ | SMTP (`core/mail.py`) ve LLM (`ai/llm_client.py`) zaman aşımlı. | — |
| EXT-03 Testler dış servise bağımlı değil | ✅ | LLM sahte transport ile, e-posta sahte gönderici ile sınanıyor. | — |
| JOB-01 Tek çalıştırıcı | N/A | Arka plan işi yok; e-posta istek içinde gönderiliyor. | — |
| JOB-05 E-posta içeriği güvenli | ⚠️ | Şablonlar kaçışlı, kod konu satırında yok. Logo dış adresten (`MAIL_LOGO_URL`) yükleniyor; yönerge `cid:` gömme istiyor. Logo gelince karar. | J |
| DOS-01 Kimlik uçlarında hız sınırı | ✅ | `login_throttle_service.py`: e-posta ve IP başına sınır. | — |
| DOS-03 Proxy arkasında gerçek IP | ✅ | `core/client_ip.py`: `X-Forwarded-For` yalnızca `TRUSTED_PROXIES` adresinden gelirse sağdan sola okunur; `*` ve `/0` reddedilir, prod'da ayar zorunlu. Caddy sabit IP'de (compose ağı) ve gelen başlığı ezer. Test: `tests/unit/test_client_ip.py`, `tests/integration/test_client_ip.py` | D |
| FE-02 Güvenlik başlıkları | ✅ | API: `core/security_headers.py` (nosniff, X-Frame-Options DENY, no-referrer, no-store, sıkı CSP, COOP; prod'da HSTS), uçların kendi değeri korunur. Caddy: eksik olana HSTS, nosniff, DENY, Referrer-Policy, temel CSP; `Server` gizli. Ekranın script CSP'si gerçek ön yüzle sıkılaştırılır (FE-01). | E |
| PRIV-01 Kişisel veri envanteri | ✅ | `docs/kvkk-veri-envanteri.md` (taslak): veri sahibi, tablo/alan, amaç, koruma, aktarım, saklama. Canlı öncesi hukukçuyla gözden geçirilecek. | H |
| PRIV-02 Yurt dışı aktarım kararı | ⚠️ | Karar (2026-12-05): Gmail SMTP ile devam, **canlıya geçmeden gözden geçirilecek**. Yapay zekâ kapalı (anahtar boş). Ayrıntı: `docs/kvkk-veri-envanteri.md` §2. | H |
| PRIV-03 Log ve audit maskeli | ✅ | Audit maskeli (`core/privacy.py`). Beklenmeyen DB hatası log'a yalnız özetle yazılır (`core/errors.log_unhandled`, `db_errors.describe_db_error`): SQL Server'ın değeri geri yazan mesajı loglanmaz; uvicorn kopyası filtrede düşer. Test: `tests/unit/test_log_safety.py` | G |
| OBS-02 Log sanitizasyonu | ✅ | `core/db.py`: `hide_parameters=True`; sürücü mesajı yerine güvenli özet (PRIV-03 satırı). Test: `tests/integration/test_db_engine.py`, `tests/unit/test_log_safety.py` | G |
| TEST-01 Gerçek veritabanı | ✅ | Testler gerçek SQL Server'a karşı (`tests/integration`). | — |
| TEST-04 Test kalitesi | ✅ | Hata kodu + alan doğrulanıyor; mutasyon analizi her fazda elle. | — |
| TEST-05 Zaman deterministik | ✅ | `today_istanbul(now=...)` parametreli. Saat kaydırma koşusu yok (CI askıda). | — |
| CI-01..03 Korumalı dal, bağımlılık ve secret taraması | ❌ | CI askıda (Lead kararı 2026-12-03, 2026-12-05'te teyit). | H |
| INFRA-01 Container sertleştirme | ✅ | `backend/Dockerfile`: `USER appuser`, `HEALTHCHECK`, `uv sync --frozen --no-dev`. | — |
| INFRA-02 TLS ve ağ | ⚠️ | Caddy otomatik HTTPS; DB portu dışarı kapalı. DB bağlantısı `TrustServerCertificate=yes`. | I |
| BCK-01 Yedek ve geri yükleme denenir | ❌ | `deploy/backup.sh`, `restore.sh` var, hiç denenmedi. | I |
| PROC-01/02 PR disiplini, güvenlik incelemesi | ⚠️ | PR'lar tek konulu. Bağımsız güvenlik incelemesi yapılmadı. | H |

## Önemli P1 maddeleri

| Madde | Durum | Bulgu | Plan adımı |
|---|---|---|---|
| CFG-04 API dokümanı prod'da kapalı | ✅ | `test_docs_and_openapi_are_hidden_in_prod`. | — |
| CFG-08 Linkler güvenilir adresten | ✅ | Linkler `APP_PUBLIC_URL`'den üretiliyor. | — |
| TEN-03 Veritabanı düzeyinde RLS | ✅ | BİTTİ (H4). SQL Server security policy (018 kurulum, 019 açma): 17 şirket tablosunda FILTER + BLOCK (insert/update). Etiket her transaction başında yazılır, havuza dönüşte silinir (`app/core/tenant_scope.py`). Sistem kapsamı yalnız giriş araması ve bağlantı anahtarı aramasında (testle sınırlı), betiklerde ve migration'larda. Kanıtlar: `test_row_level_security.py` (filtresiz sorgu yalnız kendi şirketini görür, başka şirket adına yazılamaz/taşınamaz), `test_app_role.py` (kısıtlı hesap etiketsiz hiçbir satır görmez). Sınır: SQL injection'a karşı değil, kod hatasına karşı ikinci duvar. Acil kapatma: olay planı §9. | H |
| DB-04 Havuz ve zaman aşımı | ✅ | `core/db.py`: `pool_pre_ping`, `pool_recycle=1800`, bağlantı/sorgu/havuz zaman aşımları (`DB_*_TIMEOUT_SECONDS`, 0 kabul edilmez). Test: `tests/integration/test_db_engine.py` (5 sn'lik sorgu 1 sn'de iptal) | G |
| DB-06 Audit değiştirilemez | ✅ | `010_audit_log.sql` append-only tetikleyici. | — |
| OBS-01 Yapısal log | ✅ | `core/logging_setup.py`: prod'da tek satır JSON (ts, level, logger, msg, request_id, exc); uvicorn log'ları da aynı biçimde. `LOG_FORMAT` ile seçilir. Test: `tests/unit/test_logging_setup.py` | G |
| OBS-03 Liveness / readiness | ✅ | `/health/live` (DB'ye gitmez) ve `/health` (hazırlık, DB dahil; kurulum betikleri ve Docker healthcheck). Test: `test_liveness_does_not_touch_the_database` | G |
| TEST-02 Coverage tabanı | ⚠️ | Ölçüm kuruldu (`pytest-cov`, `scripts/test.sh --cov`, satır+dal). Yalnız birim testleriyle %65. Taban (`fail_under`) sondaki tam koşuda ölçülen değere göre konacak. | H |
| TEST-06 Rastgele sıra | ✅ | `pytest-randomly`: her koşu karışık sırada; birim testleri 5 farklı tohumla, 6 entegrasyon dosyası 2 tohumla geçti. Tekrar için `--randomly-seed=N`. | H |
| BCK-02 RPO/RTO yazılı | ❌ | Yok. | I |
| PROC-04 Olay müdahale planı | ✅ | `docs/olay-mudahale-plani.md`: hesap ele geçirme, şirket, JWT/DB/SMTP sırrı sızması, veri kaybı, şirketler arası sızıntı, KVKK 72 saat. Komutlar: `revoke_sessions.py`, `set_tenant_limits.py --deactivate` (şirketi kapatır, oturumları düşürür), `restore.sh`. Tatbikat adım I'da. | H |

## Plan adımları
* **C** ~~Oturum iptali~~ BİTTİ (5 Aralık): `token_version`, logout, refresh, `revoke_sessions.py`; token ömrü 120 dk + 10 saat oturum (Lead kararı: seçenek 1).
* **D** Güvenilir proxy listesi ile gerçek istemci IP'si. **BİTTİ.**
* **E** Güvenlik başlıkları (API + Caddy), Caddy gövde sınırı. **BİTTİ.**
* **F** Tehlikeli betiklere ortam koruması, `APP_ENV` varsayılanının kaldırılması. **BİTTİ.**
* **G** Log/DB sağlamlaştırma (`hide_parameters`, zaman aşımı, JSON log, live/ready), şema tutarlılığı, uç sınıflandırma taraması. **BİTTİ.**
* **H** Karar gerektirenler: RLS, CI, KVKK envanteri ve yurt dışı aktarım, coverage, bağımsız inceleme.
* **I** Sunucu kurulumu, DB TLS, yedek/geri yükleme provası, RPO/RTO.
* **J** Yazıcı, x86 eşzamanlılık testi, logo.
