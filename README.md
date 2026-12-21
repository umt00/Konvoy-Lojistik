<div align="center">

# Konvoy

**Nakliye firmaları için çok kiracılı (multi-tenant) sefer, irsaliye, faturalama ve cari hesap platformu**

[![CI](https://github.com/umt00/Konvoy-Lojistik/actions/workflows/ci.yml/badge.svg)](https://github.com/umt00/Konvoy-Lojistik/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQL Server](https://img.shields.io/badge/SQL%20Server-2022-CC2927?logo=microsoftsqlserver&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)

</div>

---

## Konvoy nedir?

Tam araç (FTL) yük taşıyan nakliye firmalarının ofis işini tek yerde toplayan bir web uygulaması.
Sefer kaydından matbu irsaliyenin basılmasına, ay sonu faturalamadan müşteri cari ekstresine kadar
tüm akışı yönetir.

**Çözdüğü sorunlar**

- Elle doldurulan irsaliyeler, atlanan ya da iki kez kullanılan belge numaraları
- Basıldıktan sonra değiştirilen belge bilgileri
- Ay sonunda unutulan ya da iki kez faturalanan seferler
- Excel'de tutulan, tutarsızlaşan cari hesaplar

> **Durum:** Ürün tamamlandı ve demo verisiyle çalışır durumda. Canlıya alınmadı.

## Uçtan uca akış

```mermaid
flowchart LR
    A[Taşıma talebi] --> B[Taslak sefer]
    B -->|İrsaliye düzenle| C[İrsaliye<br/>koçandan atomik numara]
    C --> D[Matbu forma baskı]
    D -->|Form bozuldu| E[İptal + yeni numara]
    E --> C
    D --> F[Teslim]
    F --> G[Faturaya hazır liste]
    G --> H[Fatura kes]
    H --> I[Cari: borç]
    J[Tahsilat] --> K[Cari: alacak]
    H -->|İptal| L[Ters kayıt,<br/>seferler havuza döner]
```

## Öne çıkan özellikler

**Operasyon**
- Sefer taslağı, kopyalayarak yeni sefer, teslim ve iptal akışları
- Matbu (önceden numaralı) irsaliye koçanı takibi: sistem numara uydurmaz, koçandaki sıradaki numarayı kullanır
- Milimetre hassasiyetinde baskı şablonu, yazıcı başına ofset kalibrasyonu, aynı numarayla yeniden baskı
- Bozulan form ya da yanlış veri için gerekçeli iptal ve yeni numarayla yeniden kesim
- Günlük irsaliye sıra numarası, araç ve sefer giderleri

**Finans**
- "Faturaya hazır" seferler listesi, eksik fiyat için toplu fiyatlama
- Sefer başı ya da ton başı fiyat, asgari tonaj, %20 KDV ve 2/10 tevkifat (oranlar parametrik)
- Fatura taslak → kesildi → iptal; iptalde ters cari kayıt ve seferlerin yeniden faturalanabilmesi
- Yalnızca ekleme yapılan (append-only) cari defter, yürüyen bakiyeli ekstre, açılış bakiyesi, tahsilat

**Güvenlik ve çok kiracılılık**
- Üç katmanlı kiracı izolasyonu: JWT'den gelen `tenant_id`, bileşik yabancı anahtarlar ve SQL Server satır düzeyi güvenlik (RLS)
- Başka şirketin kaydına erişim denemesi `404` döner, kaydın varlığı bile sızdırılmaz
- İzin tabanlı yetki (5 şablon rol), değiştirilemez denetim kaydı
- E-posta kodu ile iki adımlı giriş, davetle hesap açma, parola sıfırlama
- Hatalı parola kilidi, oturum iptali, güvenlik başlıkları, istek boyutu sınırı
- KVKK: kişisel veriler listelerde maskelenir, log'a yazılmaz

## Mimari

```mermaid
flowchart TB
    U[Tarayıcı] --> W[React + TypeScript<br/>Vite, TanStack Query]
    W -->|/api/v1, JWT| P[Caddy / nginx<br/>HTTPS, güvenlik başlıkları]
    P --> API[FastAPI]
    subgraph Backend [Modüler monolit]
        API --> S[Services<br/>iş kuralları, transaction sınırı]
        S --> R[Repositories<br/>her sorguda tenant filtresi]
    end
    R --> DB[(SQL Server 2022<br/>stored procedure, trigger, RLS)]
    S --> M[SMTP<br/>davet ve giriş kodu]
```

| Karar | Gerekçe |
|---|---|
| **Atomik numara tahsisi** (stored procedure, `UPDLOCK`) | Eşzamanlı iki kullanıcı aynı irsaliye numarasını alamaz, numara atlanmaz |
| **Değişmez belge + snapshot kolonları** | Kart bilgisi sonradan değişse de basılmış irsaliye değişmez; veritabanı trigger'ı ikinci savunma hattıdır |
| **SQL-first numaralı migration** | Şemanın tek doğruluk kaynağı `database/migrations/` (25 migration) |
| **`Idempotency-Key`** | Çift tıklama tek irsaliye üretir |
| **Para için `Decimal` / `DECIMAL`** | Kuruş kaybı yok, `float` yasak |
| **Durum değiştiren eylem uç noktaları** | `POST /transport-jobs/{id}/issue-note` gibi; durum alanı genel `PATCH` ile değişmez |

Tüm mimari kararlar, iş kuralları ve durum makineleri: [docs/PROJECT_SOURCE.md](docs/PROJECT_SOURCE.md)

## Kalite

| | |
|---|---|
| Test | 1.700'ü aşkın test (birim + gerçek SQL Server'a karşı entegrasyon) |
| Kapsam alt sınırı | %97 (`fail_under = 97`) |
| Statik denetim | `ruff`, `mypy --strict`, `eslint`, `tsc` |
| Sır taraması | `gitleaks` (CI) |
| Tarayıcı testleri | Playwright |
| Kod | ~15.500 satır Python uygulama, ~22.500 satır test, ~3.100 satır T-SQL, ~4.200 satır TypeScript |

## Teknolojiler

| Katman | Teknoloji |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic 2, pyodbc, Argon2, PyJWT, uv |
| Veritabanı | SQL Server 2022 (T-SQL migration, stored procedure, trigger, satır düzeyi güvenlik) |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS 4, TanStack Query, React Hook Form + Zod |
| Altyapı | Docker Compose, Caddy, nginx, yedekleme ve geri yükleme betikleri, GitHub Actions |

## Hızlı başlangıç (demo verisiyle)

Gerekenler: Docker, `uv`, Node.js 22. Apple Silicon'da SQL Server imajı Rosetta ile çalışır.

```bash
cp .env.example .env                       # MSSQL_SA_PASSWORD ve JWT_SECRET değerlerini değiştirin
docker compose up -d db mail               # SQL Server + sahte posta kutusu (http://localhost:8025)

cd backend
scripts/migrate.sh                         # veritabanı + tüm tablolar
docker compose exec -T db /opt/mssql-tools18/bin/sqlcmd -C -I -S localhost -U sa \
  -P "$MSSQL_SA_PASSWORD" -d ftl -i /dev/stdin < ../database/seeds/demo_seed.sql
DEMO_PASSWORD='kendi-parolaniz' .venv/bin/python scripts/demo_users.py
scripts/dev.sh                             # API: http://localhost:8000/docs

cd ../frontend && npm ci && npm run dev    # Arayüz: http://localhost:5173
```

Demo hesapları: `demo.admin@anadolu.example`, `demo.operator@anadolu.example`,
`demo.finance@anadolu.example` ve ikinci şirket için `demo.admin@ege.example`.
Ayrıntılar: [database/seeds/README.md](database/seeds/README.md)

Veritabanını tek dosyayla kurmak isteyenler için migration'lar ve demo verisi
[database/sql_bundle/](database/sql_bundle/) altında iki SQL dosyası olarak da hazır.

## Proje yapısı

```text
backend/            FastAPI uygulaması (api → services → repositories → models), testler, betikler
database/           Numaralı T-SQL migration'lar, demo verisi, ERD, tek dosyalık SQL paketi
frontend/           React arayüzü, baskı sayfası, Playwright testleri
deploy/             Ortak ortam kiti: Docker Compose, Caddy, yedekleme / geri yükleme
docs/               Mimari, API sözleşmesi (OpenAPI), KVKK envanteri, olay müdahale planı
product/            Kabul senaryoları (Gherkin), demo akışı, karar kaydı
```

## Dokümanlar

- [Mimari ve iş kuralları](docs/PROJECT_SOURCE.md)
- [Karar kaydı](product/open-questions.md)
- [Canlıya çıkış kontrol listesi](docs/production-checklist.md)
- [KVKK veri envanteri](docs/kvkk-veri-envanteri.md)
- [Olay müdahale planı](docs/olay-mudahale-plani.md)
- [Ön yüz API rehberi](docs/on-yuz-api-rehberi.md)
- [Veritabanı kurulumu](database/README.md), [dağıtım](deploy/README.md)

## Geliştirme

| Alan | Geliştiren |
|---|---|
| Backend, veritabanı, güvenlik, testler, dağıtım, dokümantasyon | [Umut Arslan](https://github.com/umt00) |
| Frontend | [İsmail Durna](https://github.com/Bismarck1815-max) |

Proje, yapay zekâ kodlama ajanlarıyla ve önceden yazılmış mühendislik kurallarıyla geliştirildi
([CLAUDE.md](CLAUDE.md), [docs/PROJECT_SOURCE.md](docs/PROJECT_SOURCE.md) Bölüm 0). Mimari kararlar,
iş kuralları ve kabul kriterleri insan tarafından belirlendi; her değişiklik testlerle doğrulandı.

## Lisans

Kaynak kod incelenmek için paylaşılmıştır. Tüm hakları saklıdır; yazılı izin olmadan
kopyalanamaz, dağıtılamaz ve ticari amaçla kullanılamaz.
