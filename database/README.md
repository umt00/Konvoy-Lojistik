# Veritabanı Kurulumu (SQL Server 2022 + migration)

Şema tek kaynaktan gelir: `database/migrations/NNN_*.sql`. Uygulanmış dosya **asla düzenlenmez**; değişiklik = yeni numaralı dosya (bkz. `docs/PROJECT_SOURCE.md` ADR-08).

## Ön koşullar (bir kez)

| Araç | macOS (Homebrew) | Not |
|---|---|---|
| Docker Desktop | — | Apple Silicon'da: Settings > General > "Use Rosetta for x86_64/amd64 emulation" **açık** olmalı |
| uv | `brew install uv` | Python 3.12 gerekir |
| ODBC sürücüsü | `brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release`<br>`brew trust --formula microsoft/mssql-release/msodbcsql18`<br>`HOMEBREW_ACCEPT_EULA=Y brew install unixodbc microsoft/mssql-release/msodbcsql18` | `pyodbc` bunsuz çalışmaz |
| OpenSSL 3 | `brew install openssl@3` | Sürücü OpenSSL 4'ü yükleyemiyor (aşağıya bak) |

## Her geliştirici kendi makinesinde kurar

```bash
cd Konvoy                      # repo kökü
cp .env.example .env           # MSSQL_SA_PASSWORD değerini kendin belirle (.env commit edilmez)
docker compose up -d db        # SQL Server'ı başlatır, healthy olana kadar ~1 dk bekle
docker compose ps              # "healthy" görmelisin
backend/scripts/migrate.sh     # veritabanını (ftl) ve tüm tabloları kurar
```

Yararlı seçenekler: `backend/scripts/migrate.sh --status` (neyin uygulandığını gösterir, hiçbir şeyi değiştirmez) ve
`--no-create-db` (veritabanı zaten varsa, ör. prod sunucusu; yalnızca tabloları uygular).

`migrate.sh` tekrar çalıştırılabilir (idempotent): uygulanmışları atlar, yenileri uygular. Beklenen çıktı:

```
bitti: 13 uygulandı, 0 zaten güncel    # ilk çalıştırma
bitti: 0 uygulandı, 13 zaten güncel    # sonraki çalıştırmalar
```

## Kontrol

```bash
docker compose exec db bash -c '/opt/mssql-tools18/bin/sqlcmd -C -I -S localhost -U sa -P "$MSSQL_SA_PASSWORD" -d ftl -Q "SELECT COUNT(*) AS tablo FROM sys.tables"'
```

Beklenen: **19 tablo** (`schema_migrations` dahil), 53 yabancı anahtar.
Bağlantı bilgisi (DBeaver / Azure Data Studio): `127.0.0.1,1433`, kullanıcı `sa`, şifre `.env`, veritabanı `ftl`, "Trust server certificate" açık.
Veritabanı portu yalnızca **bu bilgisayara** (`127.0.0.1`) açıktır; ağdaki başkaları bağlanamaz.
Bağlantı adresinde `localhost` değil **`127.0.0.1`** yazın: macOS'ta ODBC Driver 18, `localhost` adıyla bu porta
bağlanırken zaman aşımına düşüyor (`HYT00 Login timeout expired`). Ekiple ortak kullanım için veritabanını ağa açma, ortak API'yi kullan.

> **Tablolar boş mu görünüyor?** Şirket duvarı (RLS, migration 018/019) açıktır: "hangi şirket adına"
> etiketi olmayan bağlantı şirket tablolarında hiçbir satır görmez (`sa` dahil). Sorgudan önce:
> `EXEC sys.sp_set_session_context N'konvoy_scope', N'system';` (tüm şirketler) ya da
> `EXEC sys.sp_set_session_context N'tenant_id', 1;` (yalnız 1 numaralı şirket).

## Sık karşılaşılan sorunlar

| Belirti | Çözüm |
|---|---|
| `OpenSSL library could not be loaded` (macOS) | `migrate.sh` bunu otomatik çözer. Elle çalıştırıyorsan `DYLD_LIBRARY_PATH=/opt/homebrew/opt/openssl@3/lib .venv/bin/python scripts/migrate.py`. `uv run` bu değişkeni siler, kullanma. |
| `Can't open lib 'ODBC Driver 18 ...'` | ODBC sürücüsü kurulu değil (yukarıdaki tablo). |
| `dosya uygulandıktan sonra değişmiş` | Uygulanmış bir migration'ı düzenlemişsin. Geri al, yeni numaralı dosya ekle. `--status` hangisi olduğunu gösterir. |
| `SSL Provider ... certificate verify failed` | Yerel Docker sunucusu self-signed sertifika kullanır. `.env` içine `MSSQL_TRUST_SERVER_CERT=yes` ekle (yalnız yerelde). |
| Konteyner `unhealthy` / çöküyor | Rosetta kapalı olabilir; Docker Desktop ayarını aç, `docker compose up -d db`'yi tekrarla. |
| Tam test koşusunda arada `Cannot open database`, `08S01` hataları; konteyner yeniden başlamış | Apple Silicon'da SQL Server Rosetta ile x86 taklidinde çalışır ve uzun, yoğun yükte ara sıra çöker (`docker events`: `die exit=139`, SIGSEGV; günlükte iz yok). Kod hatası değildir, x86 sunucuda olmaz. `restart: unless-stopped` konteyneri ~10 sn'de geri getirir; o andaki testleri `pytest --lf` ile yeniden çalıştır. |
| Veritabanını sıfırdan kurmak (yalnız kendi makinen!) | `docker compose down -v` (veriyi siler), sonra yukarıdaki adımlar. |

## ERD (tablo ilişki şeması)

`database/docs/erd.html` dosyasını tarayıcıda aç (yakınlaştır/sığdır düğmeleri var; Mermaid'i internetten yükler).
`database/docs/erd.md` aynı çizimi GitHub/VS Code'da gösterir. İkisi de **otomatik üretilir**, elle düzenlenmez.
Şema değişince migration'ı uyguladıktan sonra yeniden üret:

```bash
cd backend
DYLD_LIBRARY_PATH=/opt/homebrew/opt/openssl@3/lib .venv/bin/python scripts/generate_erd.py   # macOS
.venv/bin/python scripts/generate_erd.py                                                       # Linux
```

## Ayarlar (`.env` veya ortam değişkeni)

Betikler (`migrate.py`, `generate_erd.py`) bağlantıyı şu sırayla bulur: ortam değişkeni, sonra repo kökündeki `.env`.

| Değişken | Anlamı | Varsayılan |
|---|---|---|
| `DATABASE_URL` | Tek satırlık adres (backend ile aynı). Varsa host/port/kullanıcı buradan okunur | yok |
| `MSSQL_SA_PASSWORD` | `DATABASE_URL` yoksa zorunlu: sunucu şifresi | yok |
| `MSSQL_HOST`, `MSSQL_PORT`, `MSSQL_DB`, `MSSQL_USER` | Sunucu, port, veritabanı, kullanıcı | `127.0.0.1`, `1433`, `ftl`, `sa` |
| `MSSQL_TRUST_SERVER_CERT` | Self-signed sertifikaya güven (yalnız yerel!) | `no` (güvenli) |
| `MSSQL_ODBC_DRIVER` | ODBC sürücü adı | `ODBC Driver 18 for SQL Server` |
| `MSSQL_COLLATION` | Yalnız veritabanı oluşturulurken | `Turkish_100_CI_AS` |

## Sunucuya (prod) taşıma

Migration dosyaları ortamdan bağımsızdır: içlerinde sunucu adı, veritabanı adı ya da şifre yoktur. Aynı dosyalar yerelde, test sunucusunda ve prod'da aynen çalışır.

1. **Sunucuyu hazırla:** SQL Server 2022 (veya Azure SQL). Veritabanı collation'ı `Turkish_100_CI_AS`, `READ_COMMITTED_SNAPSHOT ON` olmalı. Betiği `--no-create-db` ile çalıştırırsan collation/RCSI farklıysa **uyarı verir**, bunları DBA ayarlar.
2. **Bağlantıyı ortam değişkeniyle ver**, dosyaya yazma: `DATABASE_URL=mssql+pyodbc://kullanici:sifre@sunucu:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server` (şifredeki özel karakterler `%40` gibi kodlanır). Sunucuda geçerli sertifika varsa `TrustServerCertificate` kullanma.
3. **Tabloları kur:** `python scripts/migrate.py --no-create-db`. Önce `--status` ile ne uygulanacağına bak.
4. **Yerelden veri taşıma:** Şema migration'la kurulur; veri gerekiyorsa `BACKUP DATABASE ... TO DISK` / `RESTORE` ya da `bcp` kullanılır. Migration'ı elle düzenleme.
5. **Canlıya çıkmadan önce (yapılacak):** Uygulama `sa` ile bağlanmamalı. Yalnızca `ftl` içinde okuma/yazma yetkili ayrı bir veritabanı hesabı açılacak (**008 ile rol hazır; hesap `scripts/create_db_user.py` ile açılır**, bkz. `deploy/README.md`). Docker Compose yalnızca yerel geliştirme içindir; prod'da SQL Server ayrı kurulur.

## Ortak ortam

**Ortak ortam kuruldu:** herkesin aynı veritabanını kullanması için `deploy/` klasörüne bakın (`deploy/README.md`). Yerel DB'ler yine birbirinden bağımsızdır. Demo ve eşzamanlılık testleri (AT-03/04) için ekipte **tek bir kanonik SQL Server** (x86 makine / uzak sunucu) önerilir (OQ-10). Ona bağlanmak için `.env`'e `MSSQL_HOST` ve `MSSQL_PORT` yazılır; `migrate.sh` aynen çalışır.

## Migration listesi

| Dosya | İçerik |
|---|---|
| 001_init.sql | 13 tablo, kolonlar, CHECK kısıtları |
| 002_constraints.sql | Tenant-güvenli bileşik FK'ler, filtreli UNIQUE'ler, indeksler |
| 003_sp_allocate.sql | `sp_allocate_note_number` (boşluksuz irsaliye numarası) |
| 004_triggers.sql | İrsaliye değişmezliği, cari ve olay tabloları salt-ekleme |
| 005_document_counters.sql | Sefer/fatura iç numarası sayacı (OQ-12) |
| 006_invoice_item_job_consistency.sql | Fatura satırındaki `job_id`, irsaliyenin seferiyle aynı olmak zorunda |
| 007_login_codes.sql | 2 adımlı doğrulama kodları (HMAC özeti, ömür, deneme sayısı, tek aktif kod) |
| 008_app_runtime_role.sql | Uygulamanın KISITLI rolü (`app_runtime`): okuma/ekleme/güncelleme/prosedür; silme, şema değiştirme, migration defterine yazma YOK |
| 009_account_tokens.sql | Davet ve parola sıfırlama bağlantıları (tek kullanımlık, yalnızca HMAC özeti saklanır, kullanıcı+amaç başına tek aktif kayıt) |
| 010_audit_log.sql | Değişmez denetim izi (`audit_log`): kim/ne zaman/neyi/eski→yeni; UPDATE/DELETE trigger ile reddedilir, uygulama hesabına DENY |
| 011_roles_dispatcher_viewer.sql | `users.role` CHECK genişler: `DISPATCHER` (irsaliye hazırlayıcı) ve `VIEWER` (izleyici) |
| 012_login_throttle.sql | Parola deneme sayacı (`login_throttle`): HMAC anahtarlı, kayıtsız e-postalar da sayılır |
| 013_note_template_fields.sql | Sevk irsaliyesi şablonu alanları: tenant logosu, `transport_jobs.product_code`, `vehicles.owner_title`, irsaliyeye 12 yeni `ss_*` snapshot kolonu (alıcı/gönderen VD-VKN-e-posta-telefon, fiili sevk tarihi, notlar, ürün kodu, araç sahibi) ve BUNLARI da kapsayan yeniden yazılmış değişmezlik trigger'ı |
| 014_invoice_immutability.sql | Düzenlenmiş fatura donar (tutar/müşteri/numara/tarih değişmez), iptal edilen fatura hiç değişmez, durum yalnızca ileri gider; fatura kalemi anlık görüntüsü değişmez, kalem yalnızca taslağa eklenir |
| 015_tenant_limits.sql | Şirket bazında paket sınırları: `tenants.max_users`, `max_admins` (NULL = sınırsız) ve `ai_enabled`; tutarsız sınırları DB CHECK reddeder |
| 016_daily_sequence.sql | İrsaliyenin "Sıra" numarası: `transport_notes.daily_sequence` (şirket + gün başına, iptaller dahil, boşluksuz), sayaç tablosu `note_daily_counters`, `sp_next_daily_sequence`, mevcut belgeler için geriye dönük numaralama ve değişmezlik trigger'ının yenilenmesi |

## Demo verisi ve tek dosyalık SQL paketi

Tek kaynak yine migration'lardır; aşağıdaki dosyalar **betikle üretilir, elle düzenlenmez**.

| Dosya | Üreten | Ne işe yarar |
|---|---|---|
| `database/seeds/demo_seed.sql` | `backend/scripts/build_demo_seed.py` | İki kurgusal şirketin gerçekçi verisi (bkz. `database/seeds/README.md`) |
| `database/sql_bundle/01_schema_ddl.sql` | `backend/scripts/build_sql_bundle.py` | Tüm migration'lar + migration defteri kaydı (OQ-16) |
| `database/sql_bundle/02_data_seed.sql` | `backend/scripts/build_sql_bundle.py` | Demo seed'in tek dosya kopyası |

Güncel mi diye bakmak için: `python scripts/build_demo_seed.py --check` ve `python scripts/build_sql_bundle.py --check` (testler de bunu yapar).
