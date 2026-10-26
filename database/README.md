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

`migrate.sh` tekrar çalıştırılabilir (idempotent): uygulanmışları atlar, yenileri uygular. Beklenen çıktı:

```
done: 5 applied, 0 already up to date     # ilk çalıştırma
done: 0 applied, 5 already up to date     # sonraki çalıştırmalar
```

## Kontrol

```bash
docker compose exec db bash -c '/opt/mssql-tools18/bin/sqlcmd -C -I -S localhost -U sa -P "$MSSQL_SA_PASSWORD" -d ftl -Q "SELECT COUNT(*) AS tablo FROM sys.tables"'
```

Beklenen: 15 tablo (13 iş tablosu + `document_counters` + `schema_migrations`), 45 yabancı anahtar.
Bağlantı bilgisi (DBeaver / Azure Data Studio): `localhost,1433`, kullanıcı `sa`, şifre `.env`, veritabanı `ftl`, "Trust server certificate" açık.

## Sık karşılaşılan sorunlar

| Belirti | Çözüm |
|---|---|
| `OpenSSL library could not be loaded` (macOS) | `migrate.sh` bunu otomatik çözer. Elle çalıştırıyorsan `DYLD_LIBRARY_PATH=/opt/homebrew/opt/openssl@3/lib .venv/bin/python scripts/migrate.py`. `uv run` bu değişkeni siler, kullanma. |
| `Can't open lib 'ODBC Driver 18 ...'` | ODBC sürücüsü kurulu değil (yukarıdaki tablo). |
| `file changed after it was applied` | Uygulanmış bir migration'ı düzenlemişsin. Geri al, yeni numaralı dosya ekle. |
| Konteyner `unhealthy` / çöküyor | Rosetta kapalı olabilir; Docker Desktop ayarını aç, `docker compose up -d db`'yi tekrarla. |
| Veritabanını sıfırdan kurmak (yalnız kendi makinen!) | `docker compose down -v` (veriyi siler), sonra yukarıdaki adımlar. |

## Ortak ortam

Herkesin yerel DB'si birbirinden bağımsızdır. Demo ve eşzamanlılık testleri (AT-03/04) için ekipte **tek bir kanonik SQL Server** (x86 makine / uzak sunucu) önerilir (OQ-10). Ona bağlanmak için `.env`'e `MSSQL_HOST` ve `MSSQL_PORT` yazılır; `migrate.sh` aynen çalışır.

## Migration listesi

| Dosya | İçerik |
|---|---|
| 001_init.sql | 13 tablo, kolonlar, CHECK kısıtları |
| 002_constraints.sql | Tenant-güvenli bileşik FK'ler, filtreli UNIQUE'ler, indeksler |
| 003_sp_allocate.sql | `sp_allocate_note_number` (boşluksuz irsaliye numarası) |
| 004_triggers.sql | İrsaliye değişmezliği, cari ve olay tabloları salt-ekleme |
| 005_document_counters.sql | Sefer/fatura iç numarası sayacı (OQ-12) |
