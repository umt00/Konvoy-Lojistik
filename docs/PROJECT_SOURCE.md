# Konvoy — Proje Kaynağı (Mimari ve İş Kuralları)

> **Bu dosya projenin tek doğruluk kaynağıdır (single source of truth).**
> Kod yazan her agent ve geliştirici önce bu dosyayı okur. Bu dosyayla çelişen eski doküman, diyagram veya sohbet notu geçersizdir.
> Bir kural belirsizse **tahmin etme**: `product/open-questions.md` dosyasına soru ekle, en güvenli varsayılanı uygula ve PR açıklamasında belirt.

- Sürüm: 3.2 — 16 Kasım 2026 (3.1 → 3.2: sevk irsaliyesi şablonu alanları ve migration 013, `IDEMPOTENCY_KEY_REUSED`, tenant logosu)
- Sürüm 3.1 — 27 Ekim 2026 (3.0 → 3.1: izin tabanlı yetki, 5 şablon rol, değişmez denetim izi; bkz. ADR-09, ADR-14)
- Önceki sürüm: v2.0 (bu dosya onun yerini alır)
- Dil: Kod, tablo, kolon, endpoint ve enum adları **İngilizce**; arayüz metinleri ve dokümanlar **Türkçe**.

---

## 0. Agent için çalışma kuralları

1. Kapsam dışı (Bölüm 2.3) hiçbir özelliği ekleme. "İleride lazım olur" diye tablo/katman açma.
2. Şema değişikliği yalnızca `database/migrations/` altında yeni numaralı bir SQL dosyasıyla yapılır. Var olan migration dosyası **asla düzenlenmez**.
3. Para ve miktar için **asla `float` kullanma**. Python'da `decimal.Decimal`, SQL'de `DECIMAL`.
4. Her sorgu `tenant_id` ile filtrelenir. `tenant_id` **yalnızca JWT'den** alınır; istek gövdesinden/parametreden asla okunmaz.
5. Başka tenant'a ait kayda erişim denemesi `404 NOT_FOUND` döner (varlığını sızdırma), `403` değil.
6. Belge numarası, snapshot (`ss_*`) kolonları ve cari hareketler **güncellenmez, silinmez**. Düzeltme = iptal/ters kayıt + yeni kayıt.
7. İş kuralları yalnızca `services/` katmanında yaşar. Endpoint'ler ince, repository'ler iş kuralı içermez.
8. Transaction sınırı service metodudur. Repository `commit()` çağırmaz.
9. Bir iş kuralını kodladığında ilgili kural kimliğini (örn. `BR-NOTE-03`) docstring/test adında an.
10. Her PR: testleri geçer, `ruff` + `mypy` (backend), `eslint` + `tsc` (frontend) temiz, yeni endpoint OpenAPI'de görünür.

---

## 1. Ürün özeti

**Ne yapıyoruz:** Ücret karşılığı tam araç (FTL) yük taşıyan nakliye firmalarının ofis operasyonu için çok kiracılı (multi-tenant) bir web uygulaması.

**Çözdüğü problem:** Elle doldurulan taşıma irsaliyeleri, mükerrer/atlanan belge numaraları, basıldıktan sonra değişen belge bilgileri, ay sonu faturalamada unutulan/iki kez faturalanan seferler ve Excel'de tutulan cari hesaplar.

**Konumlandırma:** Ofis merkezli operasyon + operasyonel finans kaydı. Rota optimizasyonu, GPS, şoför mobil uygulaması **değil**.

### 1.1 Uçtan uca akış (MVP)

| # | Adım | Sistem davranışı | Kural |
|---|------|------------------|-------|
| 1 | Talep gelir | Fabrikadan WhatsApp/e-posta ile sevkiyat talebi gelir. | — |
| 2 | AI ayrıştırma (opsiyonel) | Operatör metni yapıştırır; parser **sadece form önerisi** döndürür, DB'ye yazmaz. Operatör düzeltir ve kaydeder. | BR-AI-* |
| 3 | Taslak sefer | `transport_jobs` kaydı `execution_status = DRAFT` açılır. Eksik alan olabilir. Numara harcanmaz. | BR-JOB-01 |
| 4 | İrsaliye düzenle | "İrsaliye Düzenle" → zorunlu alan kontrolü → aktif koçandan atomik numara → snapshot ile `transport_notes` kaydı → sefer `DISPATCHED`. Hepsi **tek transaction**. | BR-NOTE-01..08 |
| 5 | Baskı | Ekran "Yazıcıya **A-000123** numaralı formu yerleştirin" der → matbu forma basılır → `print_count` artar. | BR-PRINT-* |
| 6 | Baskı sorunu | Kâğıt sağlamsa aynı numarayla tekrar bas. Form bozulduysa irsaliye `SPOILED_FORM` gerekçesiyle iptal edilir, sefer DRAFT'a döner, sonraki formla yeni irsaliye düzenlenir. | BR-PRINT-03/04 |
| 7 | Teslim | Ofis seferi `DELIVERED` yapar (teslim tarihiyle). | BR-JOB-04 |
| 8 | Gider | Yakıt, HGS, bakım vb. araca (ve opsiyonel sefere) işlenir. Müşteri faturasına karışmaz. | BR-EXP-* |
| 9 | Ay sonu faturalama | "Faturaya hazır" seferler listelenir → fiyatı eksikse girilir → seçilenler tek müşteri faturasında birleşir → fatura `ISSUED`. | BR-INV-* |
| 10 | Cari | Fatura `ISSUED` → müşteriye **borç**. Tahsilat → **alacak**. İptal → ters kayıt. Bakiye = Σborç − Σalacak. | BR-LED-* |

---

## 2. Kapsam

### 2.1 Mevzuat bağlamı (kodlamadan önce bil)

- **Taşıma irsaliyesi (VUK 240/a)** — Ücretle eşya taşıyan nakliyecinin düzenlediği belge. **Sistemimizin ana belgesi.** Belgede en az: düzenleme tarihi, seri ve sıra numarası, taşıyıcı (bizim tenant) bilgileri, gönderen ve alıcının unvan/adresleri, taşıtın plakası, sürücünün adı soyadı, malın cinsi ve miktarı bulunur. Seri-sıra numarası içinde teselsül eder (atlamadan ilerler). En az 3 nüsha: taşıtan (müşteri), sürücü (araçta), taşıyıcı (ofiste).
- **Matbu belge:** Taşıma irsaliyesi anlaşmalı matbaada **seri ve sıra numarası önceden basılmış** koçanlar halinde bastırılır. Sistem numara "uydurmaz"; **koçandaki fiziksel sıradaki numarayı takip eder ve forma diğer bilgileri basar.** (Bkz. ADR-03.) Kesin alan listesi Gün 1–3'te gerçek form örneği + mali müşavir ile doğrulanır (OQ-01, OQ-02).
- **Sevk irsaliyesi** — Malı gönderen fabrikanın belgesi. *(v3.2 notu: bizim belgemizin şablon başlığı kullanıcı kararıyla "SEVK İRSALİYESİ" olarak basılır; hukuki adlandırma mali müşavire sorulur, bkz. OQ-27. Başlık şablon ayarıdır, fabrika belgesi ayrı kalır.)* **Sistemde tablo/görsel/onay akışı yok.** Yalnızca isteğe bağlı serbest metin referans alanı var (`shipper_waybill_ref`).
- **Fatura** — Sistemimizdeki fatura, ay sonu **faturalama kaydıdır**; resmî e-Fatura/e-Arşiv'i GİB'e göndermez. Resmî belge muhasebe programında/entegratörde kesilir; numarası (`external_invoice_number`) sisteme geri yazılır.
- **KDV ve tevkifat** — Karayolu yük taşımacılığında KDV oranı varsayılan %20; KDV mükellefi/belirlenmiş alıcı müşterilerde **2/10 KDV tevkifatı** uygulanır (1 Mart 2021'den beri). Müşterinin cari borcu tevkifat düşülmüş tutardır. Oranlar parametriktir, kod içine gömülmez.
- **Saklama** — Belgeler ve kayıtlar (VUK 253) en az 5 yıl saklanır → iş tablolarında **hard delete yok**.
- **KVKK** — Şoför T.C. kimlik no ve telefon kişisel veridir. Listelerde maskelenir, LLM'e gönderilmez, log'a yazılmaz.

### 2.2 MVP kapsamı (MoSCoW)

| Öncelik | Özellik |
|---|---|
| **Must** | Auth + tenant izolasyonu, firma/araç/şoför kartları, koçan (seri) tanımı, sefer CRUD (taslak), atomik irsaliye düzenleme + snapshot, baskı/yeniden baskı/iptal, sefer teslim, gider kaydı, faturaya hazır listesi, fatura oluşturma/kesme/iptal, cari borç/alacak/ters kayıt, cari ekstre, seed veri, eşzamanlılık + izolasyon testleri |
| **Should** | AI "Metinden Doldur" (LLM + regex fallback), irsaliye olay geçmişi (`transport_note_events`), sefer kopyalama ("önceki işten çoğalt"), baskı kalibrasyonu (mm ofset), basit dashboard (açık seferler, faturalanmamış tutar) |
| **Could** | Excel dışa aktarım, araç bazlı gider raporu, sefer kârlılığı (gelir − gider) |
| **Won't (bu sürümde)** | Fabrika irsaliyesi takibi, şoför portalı/mobil, GPS, taşeron/alt yüklenici hakedişi, kasa/banka hesapları, ödeme–fatura eşleştirme (allocation), e-Fatura/e-İrsaliye entegrasyonu, çoklu para birimi bakiyesi, prim, bakım iş emri, mikroservis |

### 2.3 Kapsam dışı kuralları
- Şoför portalı, fotoğraf yükleme kuyruğu, belge onay kuyruğu **yok**.
- Bir taşıma irsaliyesi **tek bir sefere** aittir; birden fazla seferi/fabrika belgesini kapsayamaz, bölünemez.
- Bir fatura **birden çok** irsaliyeyi kapsayabilir (ay sonu birleştirme).

---

## 3. Geliştirme

| Alan | Kim | Kapsam |
|---|---|---|
| Backend, veritabanı, güvenlik, test, dağıtım | Umut Arslan | `backend/`, `database/`, `deploy/`, CI, dokümanlar |
| Frontend | İsmail Durna | `frontend/` (React arayüzü, baskı ekranları) |

Geliştirme, yapay zekâ kodlama ajanlarıyla ve bu dokümandaki kurallarla yürütüldü (bkz. Bölüm 0 ve `CLAUDE.md`).

---

## 4. Mimari kararlar (ADR)

> Durum: **Kabul** = uygula. **Değişti** = v2'den farklı, v2'deki hali uygulama.

### ADR-01 — Backend: Python 3.12, FastAPI, SQLAlchemy 2.0 **senkron** + pyodbc — *Değişti*
- v2 "SQLAlchemy Async" diyordu. SQL Server için async yol `mssql+aioodbc` sürücüsüne bağlı; topluluk desteği, hata ayıklama ve test araçları zayıf. Ofis uygulamasının eşzamanlı kullanıcı sayısı düşük.
- **Karar:** `mssql+pyodbc` (ODBC Driver 18) ile senkron SQLAlchemy 2.0 `Session`. FastAPI endpoint'leri `def` (async değil) tanımlanır; FastAPI bunları threadpool'da çalıştırır.
- İstisna: AI parser'ın dış HTTP çağrısı `httpx` ile yapılır (sync client, timeout'lu).
- Pydantic v2, paket yönetimi `uv` (`uv sync`, `uv add`, `uv run`). `uv.lock` commit edilir.

### ADR-02 — Veri katmanı: Operasyon (sefer) ile resmî belge (irsaliye) ayrı tablolar — *Kabul*
- `transport_jobs` değişebilir operasyon kaydıdır. `transport_notes` düzenlenmiş resmî belgedir ve **değişmez**.
- Belgeye basılan her bilgi düzenleme anında `ss_*` kolonlarına kopyalanır. Baskı/yeniden baskı **yalnızca** `ss_*` kolonlarından üretilir; kartlardan (araç, firma) asla yeniden hesaplanmaz.

### ADR-03 — Numara modeli: Matbu koçan takibi — *Değişti / netleşti*
- v2 "boş kâğıda numara üretip basma" ile "matbaa koçanı" arasında belirsizdi. VUK belgeleri anlaşmalı matbaada **önceden numaralı** basılır.
- **Karar:** `note_series` tablosunun her satırı matbaadan alınmış bir **numara aralığıdır** (seri kodu + başlangıç + bitiş + sıradaki numara). Sistem sıradaki fiziksel formun numarasını atar; operatöre hangi formu yazıcıya koyacağını söyler.
- Sonuç 1: Form fiziksel olarak bozulursa o numara **iptal edilir**, sonraki numara kullanılır (iptal edilen nüshalar ofiste saklanır).
- Sonuç 2: "Yeniden bas" yalnızca **kâğıt hâlâ boş/sağlamsa** aynı numarayı tekrar basar.
- Aralık biterse işlem `SERIES_EXHAUSTED` hatası verir; yönetici yeni koçan tanımlar.
- OQ-01'de firma "düz kâğıda basıyoruz" derse bu ADR yeniden değerlendirilir; kod yapısı (sayaç + snapshot) aynı kalır.

### ADR-04 — Atomik numara tahsisi (SQL Server) — *Kabul, netleşti*
- Numara, `dbo.sp_allocate_note_number` ile **irsaliye INSERT'ü ile aynı transaction içinde** tahsis edilir. SP kendi `BEGIN TRAN/COMMIT`'ini **yapmaz**; dışarıda transaction yoksa hata fırlatır.
- Tek ifadelik `UPDATE ... SET next_number = next_number + 1 OUTPUT deleted.next_number` atomiktir; `WITH (UPDLOCK, ROWLOCK)` ipucu eklenir.
- Transaction geri alınırsa numara da geri alınır → **boşluksuz (gapless)** seri. `SEQUENCE`/`IDENTITY` ve `MAX()+1` **kullanılmaz**.
- Uyarı: SQLAlchemy'nin `with_for_update()` ifadesi MSSQL'de kilit üretmez. Satır kilidi gerekiyorsa `with_hint(Model, "WITH (UPDLOCK, ROWLOCK)", "mssql")` veya `text()` kullanılır.

### ADR-05 — Multi-tenancy: Paylaşımlı veritabanı, `tenant_id` kolonu, üç katmanlı savunma — *Kabul, genişletildi*
1. **API:** `get_current_user` bağımlılığı JWT'den `tenant_id` çıkarır; her service metoduna `ctx: RequestContext(user_id, tenant_id, role)` açıkça geçilir.
2. **Repository:** `TenantRepository` tabanı her sorguya `WHERE tenant_id = :tid` ekler; `tenant_id` parametresiz metot yoktur.
3. **Veritabanı:** Üst tablolarda `UNIQUE (tenant_id, id)`; alt tablolarda **bileşik FK** `(tenant_id, x_id) → parent(tenant_id, id)`. Böylece A firmasının seferi B firmasının aracını referans alamaz.

### ADR-06 — Katmanlı mimari (modüler monolit) — *Kabul*
`api → services → repositories → models`, yan katmanlar `schemas`, `core`, `ai`. Modüller: `auth`, `master_data` (firma/araç/şoför/seri), `transport` (sefer/irsaliye/baskı), `finance` (fatura/cari), `expenses`, `ai`. Modüller birbirinin repository'sini değil **service'ini** çağırır.

### ADR-07 — Transaction yönetimi (Unit of Work) — *Kabul*
Service metodu `with session.begin():` ile transaction açar; başarıda commit, istisnada rollback otomatik. Baskı (tarayıcı tarafı) transaction **dışındadır**: önce commit, sonra çıktı.

### ADR-08 — Şema yönetimi: SQL-first numaralı migration — *Değişti*
- v2'de aynı anda `schema.sql` + Alembic + ORM modelleri vardı → üç doğruluk kaynağı.
- **Karar:** Tek kaynak `database/migrations/NNN_aciklama.sql` dosyalarıdır (T-SQL). `backend/scripts/migrate.py` bunları sırayla uygular ve `schema_migrations` tablosuna yazar. Alembic **kullanılmaz**. ORM modelleri bu şemaya elle eşlenir (autogenerate yok). SP ve trigger'lar da migration dosyasındadır.

### ADR-09 — Kimlik doğrulama ve yetki — *Kabul, genişletildi*
- `users` tablosu (v2 şemasında **eksikti**). Parola hash: Argon2 (`pwdlib[argon2]`).
- Stateless JWT (HS256). **Güncelleme (5 Aralık 2026, yönerge SES-01/03):** erişim token'ı 120 dk (`JWT_EXPIRE_MINUTES` ≤ 120); ekran açıkken `POST /auth/refresh` ile sessizce yenilenir, girişin mutlak üst sınırı `SESSION_MAX_HOURS` = 10 saat (token'daki `sat`). Ayrı refresh token yoktur: yenileme geçerli erişim token'ıyla yapılır. Payload: `sub` (user_id), `tid` (tenant_id), `role`, `amr`, `ver`, `sat`, `typ`, `iat`, `exp`.
- **Oturum iptali (migration 017):** `users.token_version` her istekte token'daki `ver` ile karşılaştırılır. Çıkış (`POST /auth/logout`: tüm cihazlardan; tek cihaz çıkışı bilinçli olarak yok), parola sıfırlama, rol değişimi, pasife alma ve yeniden aktifleştirme değeri SQL içinde +1 yapar (yalnız `UserRepository`). Olay müdahalesi: `scripts/revoke_sessions.py`, denetim kaydı `SESSIONS_REVOKED`.
- **Yetki izin tabanlıdır (v3.1):** uç noktalar rol değil **izin** ister (`modül:eylem`, örn. `note:print`, `invoice:write`, `user:manage`). İzinlerin tek kaynağı `backend/app/core/permissions.py`; hangi rolün hangi izne sahip olduğu orada `ROLE_PERMISSIONS` ile yazılıdır. İzin her istekte veritabanındaki rolden türetilir (token'a gömülmez); rol değişince açık oturumlar 401 alır.
- **Şablon roller** (müşterinin ekip yapısına göre biz atarız; müşteri rol editörü yok):
  `ADMIN` (her şey), `OPERATOR` (kartlar, sefer, irsaliye, baskı, iptal, gider, AI), `FINANCE` (fatura, tahsilat, ekstre, ileride hakediş; sefer/irsaliye salt okunur), `DISPATCHER` "irsaliye hazırlayıcı" (sefer/irsaliye girer ve yazdırır; kart açamaz, iptal edemez, para ve kullanıcı yok), `VIEWER` "izleyici" (her şeyi görür, hiçbir şeyi değiştiremez; denetim kaydını göremez).
- Farklı bir kombinasyon gerekirse yeni şablon rol eklenir (`Role` + `ROLE_PERMISSIONS` + `users.role` CHECK için yeni migration). Roller ilk gerçek özel-rol ihtiyacında veritabanı tablolarına (`roles`, `role_permissions`) taşınabilir; uç noktalar izne baktığı için değişmez.
- E-posta TÜM sistemde benzersizdir (bir adres tek kişiye aittir). Ayrılan kişi pasifleştirilir, silinmez; aynı kişi dönerse aynı satır etkinleştirilir. Paylaşılan kutular (info@ gibi) hesap verebilirliği bozduğu için kullanıcı e-postası olarak kullanılmaz.

### ADR-10 — API sözleşmesi — *Kabul, genişletildi*
- Önek `/api/v1`. Yanıt zarfı: `{ "success": bool, "data": ..., "error": {code, message, details} | null, "meta": {request_id, page, page_size, total} | null }`.
- Hata kodları Bölüm 9.3'te sabittir. Frontend metni `code`'a göre seçer.
- Durum değiştiren komutlar REST "eylem" uç noktalarıdır: `POST /transport-jobs/{id}/issue-note`, `POST /transport-notes/{id}/cancel` vb. Durum kolonu genel `PATCH` ile değiştirilemez.
- İrsaliye düzenleme `Idempotency-Key` başlığını kabul eder (çift tıklama koruması).
- OpenAPI şeması kaynak sözleşmedir; frontend tipleri `openapi-typescript` ile üretilir.

### ADR-11 — Frontend — *Kabul*
React 18 + TypeScript + Vite, Tailwind, shadcn/ui, TanStack Query, React Router, React Hook Form + Zod. Baskı: ayrı `/print/notes/:id` sayfası, CSS `@page` + mm cinsinden mutlak konumlandırma, yazıcı başına X/Y ofset kalibrasyonu (`localStorage`, try/catch ile).

### ADR-12 — AI parser yalnızca öneri üretir — *Kabul, netleşti*
LLM çıktısı Pydantic şemasıyla doğrulanır, DB'ye **asla** doğrudan yazılmaz, mevcut kayıtlarla eşleştirme adayları döner. Anahtar yoksa/timeout'ta regex fallback çalışır; endpoint asla 500 dönmez. Sağlayıcı `.env` ile seçilir (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`).

### ADR-13 — Saat, para, metin standartları — *Yeni*
- Zaman damgaları `DATETIME2(0)` **UTC** (`SYSUTCDATETIME()`); iş tarihleri (`issue_date`, `invoice_date`, `expense_date`) `DATE`, Europe/Istanbul yerel tarihi.
- Para `DECIMAL(18,2)`, miktar `DECIMAL(18,3)`, oran `DECIMAL(5,4)` (0.2000 = %20). Yuvarlama `ROUND_HALF_UP`, satır bazında 2 ondalık.
- Tüm metinler `NVARCHAR`. Veritabanı collation: `Turkish_100_CI_AS`. `READ_COMMITTED_SNAPSHOT ON`.
- Para birimi MVP'de yalnızca `TRY` (kolon var, doğrulama `TRY` dışını reddeder).

### ADR-14 — Denetim izi — *Yeni (v3.1)*
- "Kim oluşturdu" (`created_by`) yetmez; **kim değiştirdi, iptal etti, davet etti, giriş yaptı/başarısız oldu** sorusu `audit_log` ile yanıtlanır (§5.4).
- Kayıt **servis katmanında, iş yazımıyla aynı transaction'da** yazılır (`AuditService.record`): iş geri alınırsa kayıt da gider, iş olduysa kayıt kesin vardır. Başarısız giriş kaydı, hata transaction kapandıktan sonra fırlatılarak korunur.
- **KURAL:** veri yazan her uç nokta/servis denetim kaydı üretir. `tests/unit/test_audit_coverage.py` tüm POST/PUT/PATCH/DELETE rotalarını tarar; her biri `AUDITED_ROUTES` ya da gerekçeli `EXEMPT_ROUTES` listesinde olmalıdır, aksi halde test kırılır. Yeni iş uç noktası (kart, sefer, fatura...) bu kurala uymadan birleştirilmez.
- Bilinmeyen e-postayla başarısız giriş veritabanına yazılmaz (şirketi belli değil); yalnızca uygulama günlüğüne düşer. Başarısız giriş kayıtları sınırsız büyüyebilir; parola deneme sınırı (OQ-21) bunu da sınırlar.
- Okuma: `GET /audit-log` (`audit:read`, varsayılan yalnız ADMIN), kendi şirketinin kayıtları.

---

## 5. Veritabanı şeması (hedef)

### 5.1 Diyagramdan hedef tabloya eşleme

| Diyagram (dbdiagram) | v2 rapor adı | **Hedef tablo** | Not |
|---|---|---|---|
| tenants | TENANTS | `tenants` | Vergi/adres alanları eklendi (irsaliyede taşıyıcı bilgisi) |
| — (yok) | — | `users` | **Eksikti**, eklendi |
| firma | PARTIES | `parties` | `roles` → bit bayraklar; tevkifat bayrağı |
| araçlar | VEHICLES | `vehicles` | |
| şoför | DRIVERS | `drivers` | |
| irsaliye numarası | NOTE_SERIES_COUNTERS | `note_series` | `current number` → `next_number` (anlamı net) |
| Sefer | TRANSPORT_JOBS | `transport_jobs` | Dorse plakası, fiyat tipi, teslim/iptal alanları |
| irsaliye kaydı | TRANSPORT_NOTES | `transport_notes` | Taşıyıcı/adres snapshot'ları, iptal, idempotency |
| fatura | INVOICES | `invoices` | KDV/tevkifat, dış fatura no, iptal |
| irsaliye-fatura | INVOICE_ITEMS | `invoice_items` | `is_active` + filtreli UNIQUE |
| cari hareketler | CARI_HAREKETLER | `ledger_entries` | DECIMAL, ters kayıt bağı |
| sefer gider | EXPENSES | `expenses` | `job_id` NULL olabilir |
| — | — | `transport_note_events` | **Should**: baskı/iptal denetim izi |
| — | — | `schema_migrations` | Altyapı |

### 5.2 İlk taslak diyagramdaki düzeltilmesi gereken hatalar
1. **Tüm kolonlar `bigint`.** Doğru tipler 5.4'te. Para `bigint` olursa kuruş kaybolur; metin alanları sayı olamaz.
2. **Yazım hataları:** `tittle`→`title`, `costumer`→`customer`, `reciver`→`receiver`, `tenand id`→`tenant_id`, `adress`→`address`, `expence`→`expense`, `planed`→`planned`, `cancelation`→`cancellation`.
3. **Karışık adlandırma:** `cari hareketler` PascalCase (`TenantID`), diğerleri boşluklu. Hepsi `snake_case`.
4. **`users` tablosu yok** → JWT ve `last_printed_by_user_id` referans alacak tablo yok.
5. **`tenants`** taşıyıcı unvanı, vergi dairesi/no ve adresi tutmuyor → irsaliyeye basılamaz.
6. **`irsaliye kaydı`**: düzenleme tarihi, seri FK'si, iptal eden/zaman, taşıyıcı/gönderen/alıcı **adres** snapshot'ı, dorse plakası, idempotency anahtarı yok. `series code` ile sayaç tablosuna metin bağlantısı yerine `series_id` FK olmalı.
7. **`irsaliye-fatura`**: `transport_note_id` düz UNIQUE olursa fatura iptalinden sonra irsaliye **bir daha faturalanamaz**. `is_active` + filtreli UNIQUE gerekir.
8. **`fatura`**: para birimi, KDV oranı, tevkifat, ödenecek tutar, dış e-fatura numarası, iptal alanları yok.
9. **`cari hareketler`**: `Debit/Credit` `bigint`; ters kaydın hangi kaydı iptal ettiği (`reversal_of_id`) yok; `TransactionType` serbest.
10. **`Sefer`**: fiyat tipi (sefer başı / ton başı), dorse plakası, teslim zamanı, iptal gerekçesi, `rowversion` yok. "Indexes" bölümü boş.
11. **`sefer gider`**: `job_id` zorunlu çizilmiş; araç gideri seferden bağımsız olabilir → NULL.
12. **`firma.roles`** tek kolon → sorgulaması zor. `is_customer`, `is_shipper`, `is_receiver` bit kolonları.

### 5.3 İlişkiler

```
tenants 1─* users, parties, vehicles, drivers, note_series, transport_jobs, transport_notes,
            invoices, invoice_items, ledger_entries, expenses
parties 1─* transport_jobs (customer_id = fatura muhatabı, shipper_id = gönderen, receiver_id = alıcı)
vehicles 1─* transport_jobs, expenses
drivers 1─* transport_jobs
transport_jobs 1─* transport_notes   (aynı anda en fazla 1 ISSUED)
note_series 1─* transport_notes
invoices 1─* invoice_items *─1 transport_notes   (bir irsaliye aynı anda en fazla 1 aktif kalemde)
parties 1─* invoices (customer_id), ledger_entries (party_id)
invoices 1─* ledger_entries
transport_jobs 1─* expenses (opsiyonel)
```

### 5.4 Tablo tanımları

Ortak kolonlar (aksi belirtilmedikçe her iş tablosunda):
`id BIGINT IDENTITY(1,1) PRIMARY KEY`, `tenant_id BIGINT NOT NULL` (FK → tenants), `created_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME()`, `created_by BIGINT NULL` (FK → users).
Üst tablolarda (`parties, vehicles, drivers, note_series, transport_jobs, transport_notes, invoices, users`) ek olarak `CONSTRAINT UQ_<t>_tenant_id UNIQUE (tenant_id, id)`.
Enum kolonları `NVARCHAR(20)` + `CHECK` kısıtı ile tanımlanır.

#### `tenants`
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| id | BIGINT IDENTITY | PK |
| code | NVARCHAR(20) | NOT NULL, UNIQUE |
| title | NVARCHAR(200) | NOT NULL — taşıyıcı unvanı (irsaliyeye basılır) |
| tax_office | NVARCHAR(100) | NOT NULL |
| tax_number | NVARCHAR(11) | NOT NULL (VKN 10 / TCKN 11) |
| address | NVARCHAR(500) | NOT NULL |
| phone | NVARCHAR(30) | NULL |
| default_vat_rate | DECIMAL(5,4) | NOT NULL DEFAULT 0.2000 |
| default_withholding_rate | DECIMAL(5,4) | NOT NULL DEFAULT 0.2000 (2/10) |
| is_active | BIT | NOT NULL DEFAULT 1 |
| logo_data / logo_content_type / logo_updated_at | VARBINARY(MAX) / NVARCHAR(50) / DATETIME2(0) | NULL (013). PNG/JPEG/SVG, en çok 512 KB (`CK_tenants_logo`). İrsaliyeye **snapshot'lanmaz**: yeniden baskıda güncel logo kullanılır (ticari kimlik, hukuki içerik değil). ORM'de `deferred`. |
| created_at | DATETIME2(0) | |

#### `users`
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| email | NVARCHAR(254) | NOT NULL, **global** UNIQUE (giriş e-postayla) |
| password_hash | NVARCHAR(255) | NOT NULL |
| full_name | NVARCHAR(150) | NOT NULL |
| role | NVARCHAR(20) | CHECK IN ('ADMIN','OPERATOR','FINANCE','DISPATCHER','VIEWER') (migration 011) |
| is_active | BIT | DEFAULT 1 |
| token_version | INT | NOT NULL DEFAULT 0, CHECK >= 0 — oturum "kart sürümü"; artınca açık token'lar düşer (migration 017) |
| last_login_at | DATETIME2(0) | NULL |

#### `audit_log` (denetim izi, migration 010)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| tenant_id, occurred_at | BIGINT, DATETIME2(0) | NOT NULL; UTC |
| actor_user_id | BIGINT | NULL (sistem/komut satırı); bileşik FK (tenant_id, actor_user_id) → users |
| actor_email, actor_name | NVARCHAR | **işlem anındaki kopya**: kişi ayrılsa ya da e-postası değişse de iz okunur |
| action | NVARCHAR(50) | örn. `USER_INVITED`, `LOGIN_FAILED` |
| entity_type, entity_id | NVARCHAR(50), BIGINT | etkilenen kayıt |
| changes | NVARCHAR(MAX) | JSON `{alan:{old,new}}`, yalnızca değişen alanlar; gizli alanlar (parola, token, kod) HİÇ yazılmaz |
| request_id, ip | NVARCHAR(64), NVARCHAR(45) | istek izleme; IP doğrudan bağlanan istemcidir (`X-Forwarded-For` okunmaz) |
Salt-ekleme: `INSTEAD OF UPDATE, DELETE` trigger + uygulama hesabına `DENY UPDATE, DELETE`. Sınır: veritabanı sahibi (`sa`) trigger'ı kapatabilir; iz uygulama içi hesap verebilirliktir, hukuki delil değildir.

#### `parties` (firma)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| name | NVARCHAR(200) | NOT NULL (unvan) |
| tax_office | NVARCHAR(100) | NULL |
| tax_number | NVARCHAR(11) | NULL; filtreli UNIQUE (tenant_id, tax_number) WHERE tax_number IS NOT NULL |
| address | NVARCHAR(500) | NULL (irsaliye düzenlerken gönderen/alıcı için zorunlu) |
| city | NVARCHAR(50) | NULL |
| phone, email | NVARCHAR | NULL |
| is_customer | BIT | DEFAULT 0 — fatura muhatabı olabilir |
| is_shipper | BIT | DEFAULT 0 |
| is_receiver | BIT | DEFAULT 0 |
| withholding_applies | BIT | DEFAULT 1 — KDV tevkifatı uygulanır mı |
| is_active | BIT | DEFAULT 1 |

#### `vehicles` (araçlar)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| plate_number | NVARCHAR(15) | NOT NULL; normalize: büyük harf, boşluksuz (`34ABC123`); UNIQUE (tenant_id, plate_number) |
| vehicle_type | NVARCHAR(20) | CHECK IN ('TRUCK','TRACTOR') — kamyon / çekici |
| ownership_type | NVARCHAR(20) | CHECK IN ('OWNED','LEASED') |
| default_trailer_plate | NVARCHAR(15) | NULL — çekiciye genelde bağlı dorse |
| owner_title | NVARCHAR(200) | NULL (013) — taşeron/kiralık aracın sahibi (taşıyıcı) unvanı; irsaliyeye `ss_vehicle_owner_title` olarak kopyalanır |
| is_active | BIT | DEFAULT 1 |

#### `drivers` (şoför)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| full_name | NVARCHAR(150) | NOT NULL |
| identity_number | NVARCHAR(11) | NULL; filtreli UNIQUE (tenant_id, identity_number); **KVKK: maskele** |
| phone | NVARCHAR(30) | NULL |
| is_active | BIT | DEFAULT 1 |

#### `note_series` (irsaliye numarası / koçan aralığı)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| series_code | NVARCHAR(10) | NOT NULL (örn. `A`) |
| start_number | INT | NOT NULL, > 0 |
| end_number | INT | NOT NULL, >= start_number |
| next_number | INT | NOT NULL; **sıradaki kullanılacak** numara; CHECK start_number <= next_number <= end_number + 1 |
| number_width | TINYINT | NOT NULL DEFAULT 6 (sıfır dolgusu: `000123`) |
| description | NVARCHAR(200) | NULL (örn. "Matbaa fatura no 2026/88, 3 koçan") |
| is_active | BIT | DEFAULT 1 |
| Kısıtlar | | UNIQUE (tenant_id, series_code, start_number); **filtreli UNIQUE (tenant_id, series_code) WHERE is_active = 1** (aynı seride tek aktif aralık). Aralık çakışması service'de kontrol edilir. |

#### `transport_jobs` (sefer)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| job_number | NVARCHAR(20) | NOT NULL; iç referans (`S-2026-000123`), UNIQUE (tenant_id, job_number). **İrsaliye numarası değildir**, boşluk olabilir. |
| customer_id | BIGINT | NULL (taslakta); FK (tenant_id, customer_id) → parties — **fatura muhatabı** |
| shipper_id | BIGINT | NULL; FK → parties — malı gönderen |
| receiver_id | BIGINT | NULL; FK → parties — malı alan |
| origin_address | NVARCHAR(500) | NULL |
| destination_address | NVARCHAR(500) | NULL |
| vehicle_id | BIGINT | NULL; FK → vehicles |
| trailer_plate | NVARCHAR(15) | NULL (dorse) |
| driver_id | BIGINT | NULL; FK → drivers |
| cargo_description | NVARCHAR(500) | NULL (malın cinsi) |
| actual_quantity | DECIMAL(18,3) | NULL; fiilen taşınan, **irsaliyeye basılan** |
| unit | NVARCHAR(10) | CHECK IN ('TON','KG','PIECE','PALLET','M3') |
| price_type | NVARCHAR(20) | CHECK IN ('PER_TRIP','PER_UNIT'); DEFAULT 'PER_UNIT' |
| billable_quantity | DECIMAL(18,3) | NULL; **faturalanacak** miktar (asgari tonaj vb.), PER_TRIP'te kullanılmaz |
| unit_price | DECIMAL(18,2) | NULL; PER_UNIT: birim fiyat; PER_TRIP: sefer bedeli |
| currency | CHAR(3) | NOT NULL DEFAULT 'TRY' |
| shipper_waybill_ref | NVARCHAR(100) | NULL; fabrika sevk irsaliyesi no (yalnız metin) |
| product_code | NVARCHAR(50) | NULL (013) — opsiyonel ürün kodu; irsaliyeye basılan alan olduğu için BR-JOB-03 kapsamındadır |
| planned_date | DATE | NULL |
| delivered_at | DATETIME2(0) | NULL |
| execution_status | NVARCHAR(20) | CHECK IN ('DRAFT','DISPATCHED','DELIVERED','CANCELLED'); DEFAULT 'DRAFT' |
| invoicing_status | NVARCHAR(20) | CHECK IN ('UNBILLED','INVOICED'); DEFAULT 'UNBILLED' |
| cancel_reason | NVARCHAR(500) | NULL |
| notes | NVARCHAR(1000) | NULL |
| updated_at | DATETIME2(0) | NULL |
| row_version | ROWVERSION | iyimser kilit (iki operatör aynı taslağı düzenlerse) |
| İndeksler | | (tenant_id, execution_status, planned_date); (tenant_id, customer_id, invoicing_status) |

> v2'deki `agreed_price` → `unit_price` + `price_type` olarak netleşti. FTL'de fiyat çoğunlukla **sefer başı** veya **ton başı** anlaşılır; ikisi farklı hesaplanır.

#### `transport_notes` (irsaliye kaydı — değişmez belge)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| job_id | BIGINT | NOT NULL; FK (tenant_id, job_id) → transport_jobs |
| series_id | BIGINT | NOT NULL; FK → note_series |
| series_code | NVARCHAR(10) | NOT NULL (kopya) |
| sequence_number | INT | NOT NULL |
| daily_sequence | INT | NOT NULL, CHECK > 0 — formdaki "Sıra": o gün şirketin kaçıncı irsaliyesi (016, OQ-29). Şirket geneli, İPTALLER DAHİL, boşluksuz; `sp_next_daily_sequence` verir; trigger ile değişmez. UNIQUE (tenant_id, issue_date, daily_sequence). |
| document_number | NVARCHAR(30) | NOT NULL (`A-000123`) |
| status | NVARCHAR(20) | CHECK IN ('ISSUED','CANCELLED') |
| issue_date | DATE | NOT NULL — düzenleme tarihi (yerel) |
| issued_at | DATETIME2(0) | NOT NULL |
| issued_by | BIGINT | NOT NULL FK → users |
| print_count | INT | NOT NULL DEFAULT 0 |
| last_printed_at | DATETIME2(0) | NULL |
| last_printed_by | BIGINT | NULL FK → users |
| cancel_reason_code | NVARCHAR(20) | NULL; CHECK IN ('SPOILED_FORM','WRONG_DATA','JOB_CANCELLED','OTHER') |
| cancel_reason_text | NVARCHAR(500) | NULL |
| cancelled_at / cancelled_by | DATETIME2(0) / BIGINT | NULL |
| idempotency_key | NVARCHAR(64) | NULL |
| template_version | NVARCHAR(20) | NOT NULL (örn. `matbu-v1`) |
| **Snapshot (`ss_`)** | | Hepsi düzenleme anında kopyalanır, sonra **değişmez** |
| ss_carrier_title, ss_carrier_tax_office, ss_carrier_tax_number, ss_carrier_address | NVARCHAR | tenant'tan |
| ss_shipper_title, ss_shipper_address | NVARCHAR | gönderen |
| ss_receiver_title, ss_receiver_address | NVARCHAR | alıcı |
| ss_origin, ss_destination | NVARCHAR(500) | yükleme / teslim yeri |
| ss_vehicle_plate, ss_trailer_plate | NVARCHAR(15) | |
| ss_driver_name | NVARCHAR(150) | |
| ss_driver_identity_number | NVARCHAR(11) | NULL — yalnızca form gerektiriyorsa (OQ-05) |
| ss_cargo_description | NVARCHAR(500) | |
| ss_quantity | DECIMAL(18,3) | `actual_quantity` |
| ss_unit | NVARCHAR(10) | |
| ss_shipper_waybill_ref | NVARCHAR(100) | NULL |
| **013 ile eklenenler** | | Sevk irsaliyesi şablonu alanları: **12 kolon** (toplam 30 `ss_*`), hepsi NULL; servis düzenleme anında doldurur |
| ss_shipper_tax_office, ss_shipper_tax_number, ss_shipper_email, ss_shipper_phone | NVARCHAR(100/11/254/30) | gönderen kutusu |
| ss_receiver_tax_office, ss_receiver_tax_number, ss_receiver_email, ss_receiver_phone | NVARCHAR(100/11/254/30) | alıcı kutusu |
| ss_dispatch_date | DATE | Fiili Sevk Tarihi: `issue-note` gövdesindeki `dispatch_date` ?? `planned_date` ?? `issue_date` |
| ss_notes | NVARCHAR(1000) | birleşik not metni (sefer notu, dorse, fabrika sevk irsaliye no, yükleme yeri) |
| ss_product_code | NVARCHAR(50) | opsiyonel ürün kodu |
| ss_vehicle_owner_title | NVARCHAR(200) | taşeron/kiralık araç sahibi unvanı (opsiyonel) |
| Kısıtlar | | **UNIQUE (tenant_id, series_code, sequence_number)** — iptal dahil, numara asla tekrar kullanılmaz. **Filtreli UNIQUE (job_id) WHERE status='ISSUED'** — sefer başına tek aktif irsaliye. **Filtreli UNIQUE (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL.** |
| Trigger | | `TR_transport_notes_immutable` (AFTER UPDATE): numara, seri, `issue_date`, `job_id` veya herhangi bir `ss_*` kolonu değişirse `THROW`. **Yeni bir `ss_*` kolonu trigger'a da eklenmelidir**; `test_note_immutability.py` her kolonun trigger tanımında geçtiğini ve UPDATE ile reddedildiğini doğrular (D18). DELETE'i engelleyen `INSTEAD OF DELETE`. |

#### `transport_note_events` (Should)
`note_id` FK, `event_type` CHECK IN ('ISSUED','PRINTED','REPRINTED','CANCELLED'), `user_id`, `occurred_at`, `detail NVARCHAR(500)`. Yalnızca INSERT.

#### `invoices` (fatura)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| customer_id | BIGINT | NOT NULL FK → parties (is_customer) |
| invoice_number | NVARCHAR(30) | NOT NULL; iç no (`F-2026-0001`), UNIQUE (tenant_id, invoice_number) |
| external_invoice_number | NVARCHAR(30) | NULL — resmî e-Fatura/e-Arşiv no (ETTN/no) |
| invoice_date | DATE | NOT NULL |
| period_start, period_end | DATE | NULL (ay sonu dönemi) |
| currency | CHAR(3) | DEFAULT 'TRY' |
| subtotal | DECIMAL(18,2) | Σ line_total |
| vat_rate | DECIMAL(5,4) | |
| vat_amount | DECIMAL(18,2) | ROUND(subtotal × vat_rate) |
| withholding_rate | DECIMAL(5,4) | 0 veya 0.2000 |
| withholding_amount | DECIMAL(18,2) | ROUND(vat_amount × withholding_rate) |
| grand_total | DECIMAL(18,2) | subtotal + vat_amount |
| payable_total | DECIMAL(18,2) | grand_total − withholding_amount → **cari borç** |
| status | NVARCHAR(20) | CHECK IN ('DRAFT','ISSUED','CANCELLED') |
| issued_at, cancelled_at | DATETIME2(0) | NULL |
| cancel_reason | NVARCHAR(500) | NULL |

#### `invoice_items` (irsaliye-fatura)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| invoice_id | BIGINT | NOT NULL FK (tenant_id, invoice_id) → invoices |
| transport_note_id | BIGINT | NOT NULL FK → transport_notes |
| job_id | BIGINT | NOT NULL FK → transport_jobs (kolay sorgu için) |
| ss_description | NVARCHAR(500) | "A-000123 · İzmit → Ankara · Çimento" |
| ss_quantity | DECIMAL(18,3) | faturalanan miktar (PER_TRIP'te 1) |
| ss_unit | NVARCHAR(10) | PER_TRIP'te 'TRIP' |
| ss_unit_price | DECIMAL(18,2) | |
| line_total | DECIMAL(18,2) | ROUND(ss_quantity × ss_unit_price, 2) |
| is_active | BIT | DEFAULT 1; fatura iptalinde 0 |
| Kısıt | | **Filtreli UNIQUE (transport_note_id) WHERE is_active = 1** |

#### `ledger_entries` (cari hareketler — yalnızca ekleme)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| party_id | BIGINT | NOT NULL FK → parties |
| entry_type | NVARCHAR(20) | CHECK IN ('OPENING','INVOICE','PAYMENT','REVERSAL','ADJUSTMENT') |
| invoice_id | BIGINT | NULL FK → invoices |
| reversal_of_id | BIGINT | NULL FK → ledger_entries; UNIQUE filtreli (bir kayıt bir kez ters çevrilir) |
| entry_date | DATE | NOT NULL |
| debit | DECIMAL(18,2) | NOT NULL DEFAULT 0 (borç) |
| credit | DECIMAL(18,2) | NOT NULL DEFAULT 0 (alacak) |
| currency | CHAR(3) | DEFAULT 'TRY' |
| payment_method | NVARCHAR(20) | NULL; CHECK IN ('CASH','BANK_TRANSFER','CHEQUE','CARD','OTHER') |
| document_reference | NVARCHAR(100) | NULL (dekont no) |
| description | NVARCHAR(500) | NULL |
| Kısıtlar | | CHECK (debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0) AND debit + credit > 0). UPDATE/DELETE trigger ile engellenir. İndeks (tenant_id, party_id, entry_date). |

#### `expenses` (sefer gider)
| Kolon | Tip | Kısıt / Not |
|---|---|---|
| vehicle_id | BIGINT | NOT NULL FK → vehicles |
| job_id | BIGINT | NULL FK → transport_jobs |
| expense_type | NVARCHAR(20) | CHECK IN ('FUEL','TOLL','MAINTENANCE','REPAIR','TIRE','DRIVER_ADVANCE','OTHER') |
| amount | DECIMAL(18,2) | NOT NULL, > 0 (KDV dahil) |
| currency | CHAR(3) | DEFAULT 'TRY' |
| expense_date | DATE | NOT NULL |
| document_reference | NVARCHAR(100) | NULL (fiş/fatura no) |
| description | NVARCHAR(500) | NULL |
| is_cancelled | BIT | DEFAULT 0 (silme yok) |

### 5.5 Atomik numara prosedürü (referans uygulama)

```sql
CREATE OR ALTER PROCEDURE dbo.sp_allocate_note_number
    @tenant_id BIGINT,
    @series_id BIGINT,
    @allocated INT OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_allocate_note_number must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    UPDATE dbo.note_series WITH (UPDLOCK, ROWLOCK)
       SET next_number = next_number + 1
    OUTPUT deleted.next_number INTO @out(n)
     WHERE id = @series_id
       AND tenant_id = @tenant_id
       AND is_active = 1
       AND next_number <= end_number;

    IF NOT EXISTS (SELECT 1 FROM @out)
        THROW 50002, 'SERIES_EXHAUSTED_OR_INACTIVE', 1;

    SELECT @allocated = n FROM @out;
END
```

---

## 6. Durum makineleri

### 6.1 Sefer `execution_status`
```
DRAFT ──issue-note──▶ DISPATCHED ──deliver──▶ DELIVERED
  │                      │
  │                      └─ irsaliye iptal ──▶ DRAFT (yeni irsaliye düzenlenebilir)
  └─cancel──▶ CANCELLED ◀─cancel─ DISPATCHED (aktif irsaliye aynı transaction'da JOB_CANCELLED ile iptal edilir)
```
- `DELIVERED` ve `CANCELLED` son durumlardır (MVP'de geri alma yok; düzeltme gerekirse OQ olarak kayda geçer).
- `INVOICED` olan sefer iptal edilemez → önce fatura iptal edilmeli.

### 6.2 Sefer `invoicing_status`
`UNBILLED ⇄ INVOICED`. `INVOICED` yalnızca fatura `ISSUED` olduğunda; fatura iptalinde `UNBILLED`'a döner.
"Faturaya hazır" bir **durum değil, sorgudur** (BR-INV-01).

### 6.3 İrsaliye `status`
`ISSUED ──cancel──▶ CANCELLED` (tek yönlü). Aktif fatura kalemine bağlı irsaliye iptal edilemez.

### 6.4 Fatura `status`
`DRAFT ──issue──▶ ISSUED ──cancel──▶ CANCELLED`; `DRAFT ──cancel──▶ CANCELLED` (cari etkisi yok).

---

## 7. İş kuralları (kural kimlikleri testlerde kullanılır)

### Sefer
- **BR-JOB-01** Taslak sefer eksik alanla kaydedilebilir. Yalnızca `tenant_id` ve `job_number` zorunlu.
- **BR-JOB-02** `job_number` service tarafından üretilir (`S-{yıl}-{6 hane}`), boşluk kabul edilir, irsaliye numarasıyla ilişkisi yoktur.
- **BR-JOB-03** `DRAFT` dışındaki seferlerde irsaliyeye basılan alanlar (taraflar, adresler, araç, dorse, şoför, yük, `actual_quantity`, birim) değiştirilemez. *(v3.2 uygulama notu: kilitli alanlar `shipper_id, receiver_id, origin_address, destination_address, vehicle_id, trailer_plate, driver_id, cargo_description, actual_quantity, unit, product_code, shipper_waybill_ref`. Aynı değeri yeniden göndermek hata değildir. `INVOICED` seferde `customer_id` ve fiyat alanları da kilitlenir; `CANCELLED` sefer hiç düzenlenemez. İhlal: `409 INVALID_STATE_TRANSITION`, `details[].rule = BR-JOB-03`.)* Değişiklik gerekiyorsa irsaliye iptal edilir (sefer DRAFT'a döner). Fiyat alanları (`price_type`, `unit_price`, `billable_quantity`) `INVOICED` olana kadar değiştirilebilir.
- **BR-JOB-04** `deliver` yalnızca `DISPATCHED` seferde çalışır; `delivered_at` zorunlu (varsayılan şimdi).
- **BR-JOB-05** `billable_quantity` boşsa faturalamada `actual_quantity` kullanılır. Örnek: fiili 18 ton, asgari 25 ton → irsaliye 18, fatura kalemi 25.
- **BR-JOB-06** Miktar girişi Türkçe biçimdedir: `27.460` = yirmi yedi bin dört yüz altmış, `27,46` = yirmi yedi virgül kırk altı. Belirsiz girişte arayüz birim ve değeri açıkça gösterip onay ister; sessiz yorum yok.
- **BR-JOB-07** Plaka normalize edilir: büyük harf, boşluk/tire silinir, Türkçe karakter reddedilir.

### İrsaliye düzenleme
- **BR-NOTE-01** Düzenleme öncesi zorunlu alanlar: customer, shipper (adresli), receiver (adresli), origin_address, destination_address, vehicle (aktif), driver (aktif), cargo_description, actual_quantity > 0, unit. Eksikler tek seferde `VALIDATION_ERROR.details[]` olarak döner.
- **BR-NOTE-02** Sefer `DRAFT` olmalı ve aktif (`ISSUED`) irsaliyesi olmamalı.
- **BR-NOTE-03** Numara `sp_allocate_note_number` ile, irsaliye INSERT'ü, olay kaydı ve sefer durum güncellemesiyle **aynı transaction** içinde alınır. Herhangi bir adım hata verirse tümü geri alınır, numara harcanmaz.
- **BR-NOTE-04** Seri seçimi: istekte `series_id` verilmezse tenant'ın tek aktif serisi kullanılır; birden fazla aktif seri varsa `series_id` zorunlu.
- **BR-NOTE-05** Snapshot alanları düzenleme anında tenant, parties, vehicle, driver ve job'dan kopyalanır. Sonradan bu kartlarda yapılan değişiklik belgeyi etkilemez.
- **BR-NOTE-06** Aynı `Idempotency-Key` ile gelen ikinci istek yeni belge oluşturmaz, ilk belgeyi `200` ile döner.
- **BR-NOTE-07** Numara, seri, `issue_date` ve `ss_*` alanları hiçbir API ile güncellenemez (DB trigger ikinci savunma).
- **BR-NOTE-08** İptal edilen numara başka sefere verilmez; `UNIQUE (tenant_id, series_code, sequence_number)` iptal kayıtlarını da kapsar.
- **BR-NOTE-09** İptal gerekçe kodu zorunlu; `OTHER` ise açıklama zorunlu. İptal sonrası sefer `DRAFT`'a döner (sefer iptalinden geliyorsa `CANCELLED`).
- **BR-NOTE-10** Aktif fatura kalemine bağlı irsaliye iptal edilemez (`NOTE_ALREADY_INVOICED`).

### Baskı
- **BR-PRINT-01** Baskı verisi yalnızca `transport_notes` satırından (snapshot) üretilir.
- **BR-PRINT-02** Her baskı isteğinde `print_count` +1, `last_printed_at/by` güncellenir, olay kaydı (`PRINTED` ilkinde, sonra `REPRINTED`) yazılır. İptal edilmiş irsaliye basılamaz.
- **BR-PRINT-03** Baskı öncesi ekran "Yazıcıya **{document_number}** numaralı formu yerleştirin" uyarısı gösterir.
- **BR-PRINT-04** Baskı sonrası operatöre sorulur: "Form doğru basıldı" / "Kâğıt boş kaldı, tekrar bas" (aynı numara) / "Form bozuldu" (→ `SPOILED_FORM` ile iptal, sefer DRAFT, yeni düzenleme sonraki formu kullanır). Tarayıcının yazdır penceresinin açılması başarı sayılmaz.

### Faturalama
- **BR-INV-01** "Faturaya hazır" = sefer `DELIVERED` ∧ `invoicing_status = UNBILLED` ∧ aktif `ISSUED` irsaliye var ∧ `customer_id` dolu ∧ `unit_price` dolu ∧ irsaliye aktif bir fatura kalemine bağlı değil.
- **BR-INV-02** Bir faturadaki tüm kalemler aynı `customer_id` ve aynı para birimine ait olmalı (`CUSTOMER_MISMATCH`).
- **BR-INV-03** Kalem tutarı: PER_UNIT → `ROUND((billable_quantity ?? actual_quantity) × unit_price, 2)`; PER_TRIP → miktar 1, birim `TRIP`, tutar `unit_price`. Kalem değerleri oluşturma anında kopyalanır (snapshot).
- **BR-INV-04** Toplamlar: `vat_amount = ROUND(subtotal × vat_rate, 2)`; müşteri `withholding_applies = 1` ise `withholding_amount = ROUND(vat_amount × withholding_rate, 2)`, değilse 0; `payable_total = subtotal + vat_amount − withholding_amount`. Oranlar tenant varsayılanından gelir, faturada saklanır.
- **BR-INV-05** Taslak fatura oluşturulurken kalemler `is_active = 1` yazılır; filtreli UNIQUE aynı irsaliyenin ikinci aktif kaleme girmesini DB seviyesinde engeller (`NOTE_ALREADY_INVOICED`).
- **BR-INV-06** `issue`: durum `ISSUED`, toplamlar hesaplanır, kalemlerin seferleri `INVOICED`, müşteriye `INVOICE` tipinde **borç** (`payable_total`) cari kaydı. Tek transaction.
- **BR-INV-07** `cancel` (ISSUED): durum `CANCELLED`, kalemler `is_active = 0` (silinmez), seferler `UNBILLED`, cari `REVERSAL` kaydı (alacak, `reversal_of_id` = fatura borç kaydı). DRAFT iptalinde cari kayıt oluşmaz.
- **BR-INV-08** Fatura iptali irsaliyeyi/seferi iptal etmez; seferler tekrar faturaya hazır havuzuna döner.
- **BR-INV-09** `external_invoice_number` ISSUED faturada sonradan girilebilir (tek alan, denetim izli).

### Cari (ledger)
- **BR-LED-01** `ledger_entries` yalnızca eklenir; UPDATE/DELETE yok. Düzeltme = `REVERSAL` (tutarı ters tarafa yazan yeni kayıt).
- **BR-LED-02** Bakiye = Σdebit − Σcredit (taraf + para birimi bazında, sorgu ile). `is_paid` gibi saklanan bayrak **yok**.
- **BR-LED-03** Tahsilat: `PAYMENT` tipinde **alacak**. Kısmi tahsilat serbest; fatura ile eşleştirme MVP dışı (opsiyonel `invoice_id` bilgi amaçlı).
- **BR-LED-04** Ekstre: dönem başı devir + dönem hareketleri + yürüyen bakiye.
- **BR-LED-05** Açılış bakiyesi `OPENING` kaydıyla girilir (yalnız ADMIN).

### Gider
- **BR-EXP-01** Gider araca bağlıdır; sefer opsiyoneldir. Sefer verilirse aynı araca ait olmalı (uyarı, engel değil — dorse/araç değişimi olabilir).
- **BR-EXP-02** Gider hiçbir şekilde fatura veya müşteri carisine yazılmaz.
- **BR-EXP-03** Silme yok; `is_cancelled = 1`.
  - *(v3.2 uygulama notları, P5)* (1) **Gider düzenlenmez:** şartnamede düzenleme ucu yoktur; hatalı gider iptal edilip yenisi girilir, böylece her değişiklik denetim izinde görünür (`DELETE/PATCH/PUT` tanımlı değildir). (2) **İptal** gerekçe zorunlu (denetim kaydında; tabloda gerekçe kolonu yok), geri açılmaz, ikinci iptal `409 INVALID_STATE_TRANSITION`; paralel iki iptalden yalnız biri başarılı olur (satır `UPDLOCK`). (3) **BR-EXP-01:** sefer verilip seferin aracı farklıysa gider YİNE DE kaydedilir ve yanıtta `warnings[]` (`VEHICLE_MISMATCH`) döner; uyarı listede ve detayda da görünür; seferin aracı henüz atanmamışsa uyarı yoktur. (4) **Pasif araç** kabul edilir (satılmış/devre dışı araca ait geç fiş), araç ve sefer başka şirketin ise `422 not_found`. (5) Tarih gelecekte olamaz; tutar `> 0`, KDV dahil, 2 ondalık. (6) **BR-EXP-02** iki yoldan kanıtlanır: sonuç (gider sonrası bakiye, cari kayıtları ve fatura birebir aynı) ve yöntem (gider kodu çalışırken hiçbir SQL `ledger_entries`/`invoices`/`invoice_items` tablosuna değmez). (7) Liste varsayılan olarak iptal edilenleri GİZLER (`include_cancelled`); `from`/`to` iki uçta dahil.

### AI
- **BR-AI-01** Parser DB'ye yazmaz; `DispatchDraft` döner.
- **BR-AI-02** LLM yok/timeout (10 sn)/geçersiz JSON → regex fallback; yanıt `source: "FALLBACK"` ve `warnings[]`. HTTP 200.
- **BR-AI-03** Plaka, firma, şoför metinden çıkarılır ve tenant kayıtlarıyla eşleştirilir (normalize + bulanık eşleşme, eşik 0.80); en fazla 3 aday döner. Kayıtta olmayan değer "yeni" olarak işaretlenir, otomatik kart açılmaz.
- **BR-AI-04** LLM'e gönderilmeden önce 11 haneli T.C. kimlik numaraları ve telefon numaraları maskelenir.
- **BR-AI-05** Gönderilen metin ve LLM yanıtı log'a tam yazılmaz (yalnız uzunluk, süre, kaynak).
  - *(v3.2 uygulama notları, P6)* (1) **Ana düğme:** `AI_ENABLED=false` iken özellik YOKTUR: `parse-dispatch` `404` döner, yapay zekâya da yerel kurallara da gidilmez; yetkisiz kullanıcı yine `403` alır (özelliğin varlığı sızdırılmaz). `GET /ai/status` arayüzün düğmeyi gösterip gizlemesi içindir: `OFF`, `FALLBACK_ONLY` (anahtar boş: yalnız yerel kurallar, hiçbir veri dışarı çıkmaz) ya da `LLM`. (2) **Sağlayıcı (OQ-09):** `LLM_PROVIDER=anthropic` (Messages API), varsayılan model `claude-haiku-5-5`, `LLM_API_KEY` boşsa istemci KURULMAZ; `LLM_TIMEOUT_SECONDS` 0-60 (varsayılan 10). Sağlayıcıdan bağımsız `LlmClient` arayüzü sayesinde yenisi eklenebilir. (3) **BR-AI-04 genişletmesi:** TC kimlik ve telefona ek olarak IBAN ve e-posta da gizlenir (`[TCKN]`, `[TEL]`, `[IBAN]`, `[EPOSTA]`); plaka, miktar ve tarih gizlenmez. Gizleme hizmete gitmeden ÖNCE ve yedek yol için de uygulanır; gizlenen veri varsa yanıtta uyarı döner (sayı, değer değil). Dürüst uyarı: anahtar doluysa firma adı, plaka, şoför adı gibi iş bilgileri sağlayıcıya GİDER. (4) **Güvensiz çıktı:** yapay zekâ yanıtı güvenilmez girdidir: yalnız JSON, katı şema, 300 karaktere kırpma, bilinmeyen birim/tarih `null`, fazladan alanlar yok sayılır; hiçbir şey çalıştırılmaz. Kullanıcı metni komut değil veridir (sistem istemi). (5) **BR-AI-02:** zaman aşımı, ağ hatası, `4xx/5xx`, geçersiz JSON/şema → yerel kurallar, `source=FALLBACK`, `warnings[]` içinde nedeni (içerik YOK), HTTP 200. (6) **BR-AI-03:** eşleştirme Türkçe duyarlı normalizasyon (i/İ/ı/I, aksan, şirket ekleri) + `rapidfuzz`; eşik 0.80, en çok 3 aday, eşitlikte küçük `id` önce (deterministik); firma KAYITLI ama o rolde değilse eşleşmez, `warnings[]` "rolü işaretli değil" der; yalnız aktif kartlar ve yalnız kendi şirketin. TC kimlik hiçbir yerde seçilmez. (7) **BR-JOB-06:** miktar `core/quantity.py` ile Türkçe ayrıştırılır (`.` binlik, `,` ondalık, yalnız ASCII rakam); `27.460` gibi belirsiz girişte `warnings[]` birim ve değeri açıkça gösterip onay ister. (8) **BR-AI-05:** log'a yalnız `length`, `masked` (sayı), `source`, `elapsed_ms` yazılır; metin, yanıt ve anahtar ASLA. Uç nokta denetim kaydından muaftır (yazmaz). (9) **ADR-07:** ağ çağrısı veritabanı transaction'ı İÇİNDE yapılmaz; kart adları kısa bir okuma transaction'ında alınıp kapatılır. (10) **Açık risk:** kullanıcı başına çağrı sınırı yok (maliyet kontrolü); anahtar kullanıma açılmadan önce eklenmesi önerilir.

### Tenant/Güvenlik
- **BR-SEC-01** Her endpoint (login hariç) kimlik doğrulama ister.
- **BR-SEC-02** Başka tenant'ın id'si verildiğinde `404`.
- **BR-SEC-03** Yetki endpoint seviyesinde **izinle** kontrol edilir (ADR-09, Bölüm 9.1); servis katmanı yönetim işlemlerinde izni ikinci kez doğrular.
- **BR-SEC-04** Her veri yazan işlem denetim kaydı üretir (ADR-14).
- **BR-SEC-05** Kullanıcı kendi rolünü değiştiremez ve kendini pasifleştiremez; şirketin son yöneticisi pasifleştirilemez ya da rolü düşürülemez.
- **BR-SEC-06** Parola adımı deneme sınırlıdır: e-posta başına 5 ve IP başına 30 hatalı deneme / 15 dk → 15 dk kilit; kilitliyken doğru parola da reddedilir (`429 RATE_LIMITED`). Kayıtlı olmayan e-postalar da aynı sayaca girer (hesap sayımı sızmaz); doğru parola e-posta sayacını sıfırlar, parola sıfırlama kilidi kaldırır.

---

## 8. Service algoritmaları

### 8.1 `TransportService.issue_note(ctx, job_id, series_id?, idempotency_key?)`
```
with session.begin():
    if idempotency_key:
        existing = notes.get_by_idempotency_key(ctx.tenant_id, idempotency_key)
        if existing: return existing                       # BR-NOTE-06
    job = jobs.get_for_update(ctx.tenant_id, job_id)       # WITH (UPDLOCK, ROWLOCK); yoksa 404
    assert job.execution_status == 'DRAFT'                 # INVALID_STATE_TRANSITION
    assert not notes.has_active(job.id)                    # NOTE_ALREADY_ISSUED
    errors = validate_required_for_issue(job)              # BR-NOTE-01
    if errors: raise ValidationError(errors)
    series = resolve_series(ctx.tenant_id, series_id)      # BR-NOTE-04
    snapshot = build_snapshot(tenant, job, parties, vehicle, driver)   # BR-NOTE-05
    seq = call sp_allocate_note_number(ctx.tenant_id, series.id)       # BR-NOTE-03
    note = notes.insert(... seq, document_number=f"{code}-{seq:0{width}d}", snapshot ...)
    events.insert(note.id, 'ISSUED')
    job.execution_status = 'DISPATCHED'
return note   # commit sonrası
```
- Eşzamanlı iki istekte ikincisi job kilidinde bekler; ilk commit sonrası `NOTE_ALREADY_ISSUED` (aynı sefer) alır ya da farklı seferse sıradaki numarayı alır.
- *(v3.2 uygulama notları)* (1) Idempotency anahtarı kilitten **önce** ve kilidin **içinde** olmak üzere iki kez kontrol edilir: ikincisi, aynı anahtarla gelen paralel ikinci isteğin "zaten düzenlendi" hatası yerine mevcut belgeyi (200) almasını sağlar; ilki, tekrar isteğinin başkasının tuttuğu sefer kilidini beklememesi içindir. (2) Aynı anahtarla **farklı iki sefere** paralel istek: seferlerin kilitleri farklı olduğundan ikisi de ön kontrolü geçer, ikincisi `UX_transport_notes_idempotency` kısıtına çarpar; bu ihlal transaction **dışında** yakalanır ve `IDEMPOTENCY_KEY_REUSED` döner (500 değil). (3) Hata önceliği: seferde aktif irsaliye varsa `NOTE_ALREADY_ISSUED`, yoksa ve durum DRAFT değilse `INVALID_STATE_TRANSITION`. (4) Aynı anahtarın tekrarında gövde parametreleri (`series_id`, `dispatch_date`) karşılaştırılmaz; ilk belge döner. (5) Servis: `NoteService` (`TransportService` değil).
- Unique ihlali (idempotency yarışı) yakalanırsa mevcut belge okunup döndürülür.

### 8.2 `TransportService.cancel_note(ctx, note_id, reason_code, reason_text)`
Kilitli oku → `ISSUED` mi → aktif fatura kalemi yok mu → `status=CANCELLED`, iptal alanları → olay → sefer `DRAFT` (veya `CANCELLED`).
- *(v3.2 uygulama notları, P3)* (1) **Kilit sırası** her yerde sefer → irsaliyedir (deadlock önlemi); `print_note` yalnızca irsaliyeyi kilitler. (2) Kontrol sırası: irsaliye `ISSUED` mi → sefer `DELIVERED` değil mi (D6) → aktif fatura kalemi yok mu (`NOTE_ALREADY_INVOICED`). (3) `reason_code` API'de yalnızca `SPOILED_FORM | WRONG_DATA | OTHER`; `JOB_CANCELLED` yalnızca sefer iptalinden gelir. `OTHER` için `reason_text` zorunlu (servis doğrular; `CK_notes_cancel_state` ikinci savunma). (4) Zaten iptal edilmiş irsaliyeyi yeniden iptal: `409 INVALID_STATE_TRANSITION`, ilk gerekçe korunur. (5) `DELIVERED` seferin irsaliyesi ve seferi iptal edilemez (D6); geri alma yolu MVP dışıdır. (6) Baskı: `print_count`/olay/audit commit edildikten sonra `PrintData` döner (yalnızca `ss_*`); teslim sonrası yeniden baskı serbesttir, iptal edilmiş belge basılamaz. (7) `deliver`: `delivered_at` saat dilimli verilmeli (UTC saklanır), 5 dk toleransla gelecekte olamaz ve İstanbul yerel tarihi `ss_dispatch_date`'ten önce olamaz (`422`, `rule = BR-JOB-04`). (8) Sefer iptali: `DRAFT` → `CANCELLED`; `DISPATCHED` → aktif irsaliye aynı transaction'da `JOB_CANCELLED` ile iptal; `INVOICED`/`DELIVERED` engelli.
- *(OQ-14 KAPANDI, P3)* Trigger'lı tablolarda (`transport_notes`, `transport_note_events`) ORM yolu doğrulandı: INSERT için `implicit_returning=False`; ORM UPDATE `OUTPUT` üretmez; korunan kolonlar ORM'den de değiştirilemez (trigger 50010); olay tablosu ve irsaliye ORM ile silinemez/güncellenemez. Kanıt: `tests/integration/test_orm_trigger_tables.py`.

### 8.3 `InvoiceService.create_draft(ctx, customer_id, note_ids[], invoice_date)`
Her irsaliye için BR-INV-01/02 kontrolü → kalem snapshot'ları (BR-INV-03) → toplamlar (BR-INV-04) → INSERT. Filtreli UNIQUE ihlali → `NOTE_ALREADY_INVOICED`.

- *(v3.2 uygulama notları, P4-1/P4-2)*
  (1) **Hesap** saf fonksiyonlardadır (`services/pricing.py`, `float` yok): her ara sonuç `ROUND_HALF_UP`; toplam, yuvarlanmış kalem tutarlarının toplamıdır; tevkifat KDV'nin yuvarlanmış tutarı üzerindendir.
  (2) **`ready-items` genişletmesi:** BR-INV-01 "hazır"ı fiyat dolu şartına bağlar, ama akış "listele → fiyatı eksikse gir" der; fiyatsız sefer hiç görünmezse toplu fiyat girişine ulaşılamaz. Bu yüzden `?include_incomplete=true` müşterisi/fiyatı eksik teslimleri `ready=false` ve `missing_fields` ile de getirir (varsayılan: yalnız kurala uyanlar). Satırlar fatura kalemi önizlemesini ve `row_version`'ı taşır. `to=` İstanbul günüdür (`delivered_at` UTC saklanır).
  (3) **`bulk-pricing`** (D-3): gövde dizidir, her satır `row_version` taşır; **hepsi ya da hiçbiri** (tek transaction). Hata önceliği: bilinmeyen/yinelenen sefer `422` > faturalı ya da iptal sefer `409 INVALID_STATE_TRANSITION` > bayat sürüm `409 CONCURRENT_MODIFICATION`; aynı kategorideki tüm satırlar `details[]` içinde. Değişmeyen satırda yazma ve audit yoktur (`changed=false`). Seferler artan `id` sırasıyla kilitlenir.
  (4) **Taslak** (D-1, D-2): kalem eklenip çıkarılamaz; değişiklik = taslağı iptal + yeniden oluştur. Taslak irsaliyeleri TUTAR (kalemler `is_active=1`, filtreli UNIQUE). `invoice_number` taslakta alınır; reddedilen istek numara harcamaz, taslak iptali numarada boşluk bırakır (iç numara; resmî numara `external_invoice_number`). Yıl, fatura tarihinin yılıdır.
  (5) **Oranlar**: `vat_rate` şirket varsayılanından, `withholding_rate` müşteri `withholding_applies` ise şirket varsayılanından (değilse 0) kopyalanır ve faturada SAKLANIR; şirket oranı sonradan değişse de fatura değişmez. Taslaktan sonra sefer fiyatı değişirse kalem snapshot'ı değişmez (kasıtlı).
  (6) **Hata önceliği** (`create_draft`): bilinmeyen irsaliye `422` > zaten aktif faturada `409 NOTE_ALREADY_INVOICED` > uygun olmayan irsaliye / eksik fiyat `422` (TÜM eksikler tek yanıtta) > farklı müşteri `422 CUSTOMER_MISMATCH` > toplam ≤ 0 `422` (D14).
  (7) **Kilit sırası** (genel): fatura → sefer (artan id) → irsaliye. `create_draft` henüz var olmayan faturaya yazdığı için seferleri artan id sırasıyla, her seferden sonra irsaliyesini kilitler.

### 8.4 `InvoiceService.issue / cancel` — BR-INV-06/07, tek transaction.
- *(v3.2 uygulama notları, P4-3)*
  (1) **`issue`**: fatura `UPDLOCK` ile kilitlenir; toplamlar KALEMLERDEN yeniden hesaplanır (idempotent); durum `ISSUED`, seferler `INVOICED`, müşteriye `INVOICE` **borcu** (`payable_total`, `entry_date` = fatura tarihi). İkinci istek (çift tık) `409 INVALID_STATE_TRANSITION` alır, borç iki kez yazılmaz.
  (2) **`cancel`** (gerekçe zorunlu): TASLAK → kalemler serbest, cari etkisi yok. DÜZENLENMİŞ → kalemler serbest (`is_active=0`, silinmez), seferler `UNBILLED`, cariye `REVERSAL` alacağı yazılır. **D-6:** ters kaydın `entry_date`'i iptal günüdür (İstanbul), fatura tarihi değil; geçmiş dönem ekstreleri değişmez. İrsaliye ve sefer iptal EDİLMEZ (BR-INV-08). Ödemesi olan fatura da iptal edilebilir (D-5): bakiye eksiye düşebilir (fazla ödeme).
  (3) **`external-number`** (BR-INV-09): yalnızca `ISSUED` faturada; kırpılır; aynı değer yazma/audit üretmez; değişiklik denetim izlidir.
  (4) **Migration 014 (D-4)** faturayı DB düzeyinde dondurur: iptal fatura hiç değişmez; durum yalnızca ileri gider; `ISSUED` faturada müşteri, numara, tarih, dönem, para birimi, oranlar ve TÜM tutarlar donuktur (yalnız `external_invoice_number` ve iptal alanları değişir); kalem anlık görüntüsü değişmez, kalem yalnızca serbest bırakılabilir (`is_active` 1→0, geri açılamaz); kalem yalnızca TASLAK faturaya eklenebilir. Hata numaraları 50011 (fatura) / 50012 (kalem). Yeni finansal kolon eklenirse trigger yeni migration'da güncellenmelidir; `test_invoice_immutability.py` her kolonun korunduğunu ya da bilinçli serbest listede olduğunu doğrular.
  (4a) **AT-17 notu:** faturaya giren irsaliye `DELIVERED` sefere ait olduğundan irsaliye iptali önce D6 ile engellenir (`NOTE_ALREADY_INVOICED` yolu yalnız DISPATCHED sefer + aktif kalem tutarsızlığında görülür).

### 8.5 `LedgerService.statement(ctx, party_id, date_from, date_to)`
- *(v3.2 uygulama notları, P4-4)*
  (1) **İşaret:** bakiye = Σ borç − Σ alacak; POZİTİF = müşteri bize borçlu, negatif = avans. Bakiye saklanmaz, her sorguda hesaplanır.
  (2) **Tahsilat** (`POST /ledger/payments`): müşteri rolündeki firmaya, `PAYMENT` ALACAK; kısmi ve fazla tahsilat serbest; tarih gelecekte olamaz; pasif müşteri de ödeme yapabilir. `invoice_id` yalnız bilgi amaçlıdır (düzenlenmiş, aynı müşterinin faturası) ve faturayı kapatmaz.
  (3) **Ters kayıt** (`POST /ledger/entries/{id}/reverse`, gerekçe zorunlu): tutarı karşı tarafa yazar, `entry_date` düzeltme günüdür. **D8:** `INVOICE` ve `REVERSAL` bu uçtan çevrilemez (`409`, `rule=D8`); bir kayıt en fazla bir kez çevrilir (`409`, `rule=already_reversed`; DB'de `UX_ledger_entries_reversal`). Kayıt satırı `UPDLOCK` ile okunur: aynı kaydı çeviren paralel istekler sıraya girer.
  (4) **Açılış** (`POST /ledger/opening`, yalnız ADMIN, `ledger:opening`): `direction` = `DEBIT` (müşteri borçlu) ya da `CREDIT` (avans). **D9:** müşteri başına tek, ters çevrilmemiş `OPENING`; DB'de filtreli UNIQUE ile ifade edilemediği için müşteri satırı kilitlenir. Düzeltme: önce ters kayıt, sonra yeni açılış.
  (5) **Ekstre** (`GET /parties/{id}/statement?from=&to=`): `opening_balance` (`from`'dan ÖNCEKİ hareketler) + hareketler (`SUM(...) OVER (ORDER BY entry_date, id ROWS UNBOUNDED PRECEDING)`) + `closing_balance`; sınırlar iki uçta DAHİL. Devir, toplamlar ve kapanış tüm dönemi kapsar, yalnız `entries` sayfalanır (yürüyen bakiye sayfalamadan önce hesaplanır). Sıralama tarih, sonra id.
  (6) **Bakiyeler** (`GET /parties/balances`): borçlu önce; varsayılan olarak bakiyesi sıfır olanlar listelenmez (`include_zero`). `/parties/balances` sabit yoldur ve `/parties/{id}`'den ÖNCE kayıtlıdır.
  (7) MVP'de tek para birimi TRY (ADR-13).
```sql
-- devir
SELECT ISNULL(SUM(debit - credit), 0) FROM ledger_entries
 WHERE tenant_id = @t AND party_id = @p AND entry_date < @from;
-- hareketler + yürüyen bakiye
SELECT *, @opening + SUM(debit - credit) OVER (ORDER BY entry_date, id ROWS UNBOUNDED PRECEDING) AS balance
  FROM ledger_entries WHERE tenant_id = @t AND party_id = @p AND entry_date BETWEEN @from AND @to;
```

---

## 9. API

### 9.1 Uç noktalar (`/api/v1`)

| Metot | Yol | Rol | Açıklama |
|---|---|---|---|
| POST | /auth/login | — | `{email, password}` → `{access_token, user}` |
| GET | /auth/me | tümü | |
| GET/POST | /parties | O,A (F okur) | `?q=&role=customer` |
| GET/PATCH | /parties/{id} | O,A | |
| GET/POST | /vehicles, /drivers | O,A | |
| GET/PATCH | /vehicles/{id}, /drivers/{id} | O,A | |
| GET/POST | /note-series | A (O okur) | koçan aralıkları |
| POST | /note-series/{id}/deactivate | A | |
| GET/POST | /transport-jobs | O,A (F okur) | `?status=&customer_id=&from=&to=` |
| GET/PATCH | /transport-jobs/{id} | O,A,D | BR-JOB-03. PATCH gövdesinde `row_version` ZORUNLU (iyimser kilit: bayatsa `409 CONCURRENT_MODIFICATION`); durum alanları PATCH ile değişmez |
| POST | /transport-jobs/{id}/duplicate | O,A,D | Kopyadan yeni DRAFT (Should): güzergâh, taraflar, araç, şoför, yük cinsi, birim, fiyat kopyalanır; miktarlar, tarih, fabrika belge no ve not kopyalanmaz |
| POST | /transport-jobs/{id}/issue-note | O,A,D | Başlık: `Idempotency-Key` (≤64, `[A-Za-z0-9._:-]`); gövde `{series_id?, dispatch_date?}` (gövde opsiyonel). **201** yeni belge, **200** aynı anahtarla tekrar (mevcut belge). Aynı anahtar başka seferle: `409 IDEMPOTENCY_KEY_REUSED` |
| POST | /transport-jobs/{id}/deliver | O,A (`transport:manage`) | `{delivered_at?}` (saat dilimli). Yalnızca DISPATCHED; `422` gelecek/sevk öncesi |
| POST | /transport-jobs/{id}/cancel | O,A (`transport:manage`) | `{reason}` zorunlu. DISPATCHED ise irsaliye de iptal olur; DELIVERED/faturalı: `409` |
| GET | /transport-notes | tümü | `?status=&from=&to=&q=` |
| GET | /transport-notes/{id} | tümü | snapshot + olaylar |
| POST | /transport-notes/{id}/print | O,A,D | `PrintData` döner (yalnız `ss_*`), sayaç artar; iptal edilmiş: `409` |
| POST | /transport-notes/{id}/cancel | O,A | `{reason_code (SPOILED_FORM/WRONG_DATA/OTHER), reason_text?}`; D6 ve `NOTE_ALREADY_INVOICED` `409` |
| GET | /invoices/ready-items | F,A,V | `?customer_id=&to=&include_incomplete=` faturaya hazır seferler (kalem önizlemesi + `row_version`) |
| POST | /transport-jobs/bulk-pricing | F,A | toplu fiyat girişi `[{job_id, row_version, price_type, unit_price, billable_quantity?}]`, hepsi ya da hiçbiri |
| GET/POST | /invoices | F,A (GET: +V) | GET `?status=&customer_id=&from=&to=&q=`; POST taslak `{customer_id, note_ids[], invoice_date, period_start?, period_end?}` |
| GET | /invoices/{id} | F,A,V | kalemlerle |
| POST | /invoices/{id}/issue | F,A | taslak → ISSUED, cariye borç |
| POST | /invoices/{id}/cancel | F,A | `{reason}`; DÜZENLENMİŞ ise ters kayıt |
| PATCH | /invoices/{id}/external-number | F,A | `{external_invoice_number}` (≤30), yalnız ISSUED |
| POST | /ledger/payments | F,A | `{party_id, amount, payment_date, payment_method, document_reference?, description?, invoice_id?}` |
| POST | /ledger/entries/{id}/reverse | F,A | `{reason}`; INVOICE/REVERSAL çevrilemez (D8) |
| POST | /ledger/opening | A | `{party_id, amount, direction, entry_date, description?}`; tek aktif (D9) |
| GET | /parties/{id}/statement | F,A,V | `?from=&to=&page=&page_size=` ekstre |
| GET | /parties/balances | F,A,V | `?q=&include_zero=` tüm carilerin bakiyesi |
| GET/POST | /expenses | O,A (GET: +V) | GET `?vehicle_id=&job_id=&from=&to=&include_cancelled=`; POST `{vehicle_id, job_id?, expense_type, amount, expense_date, document_reference?, description?}` → `warnings[]` |
| GET | /expenses/{id} | O,A,V | |
| POST | /expenses/{id}/cancel | O,A | `{reason}` zorunlu; geri açılmaz |
| POST | /ai/parse-dispatch | O,A | `{text}` (1-4000 karakter) → `DispatchDraft`; hiçbir şey kaydetmez; `AI_ENABLED=false` ise `404` |
| GET | /ai/status | O,A | `{enabled, mode}` (`OFF` / `FALLBACK_ONLY` / `LLM`) |
| GET | /dashboard/summary | tümü | `?months=` (1-24, varsayılan 6). Beş kart; izni olmayan kart `null` (§9.5) |
| GET | /health | — | DB bağlantısı dahil |

(O = OPERATOR, F = FINANCE, A = ADMIN). **Bu tablo kısaltmalıdır; asıl kaynak `backend/app/core/permissions.py`.** DISPATCHER (D) yalnızca sefer/irsaliye hazırlar ve yazdırır (`transport:read|write`, `note:print`, `master:read`); VIEWER (V) yalnızca okur. Kullanıcı ve denetim uç noktaları:

| Metot | Yol | İzin | Açıklama |
|---|---|---|---|
| GET | /tenant | giriş yapmış herkes | şirket profili: unvan, vergi, adres, oranlar, `has_logo` |
| PATCH | /tenant | `user:manage` | profil güncelle (`code`/`is_active` değişmez); basılmış irsaliyeler etkilenmez (snapshot) |
| GET | /tenant/logo | giriş yapmış herkes | ham görüntü; `ETag`/304, `nosniff` + CSP `sandbox`; `<img src>` ile DEĞİL, token'lı `fetch` ile |
| POST | /tenant/logo | `user:manage` | logo yükle: ham gövde + `Content-Type` (png/jpeg/svg), ≤512 KB. ADR-01'in tek `async` istisnası (gövde akışla okunur, sınırda kesilir) |
| DELETE | /tenant/logo | `user:manage` | logoyu kaldır (idempotent) |
| GET/POST | /users | `user:manage` | liste / davet (e-posta + rol) |
| POST | /users/{id}/resend-invite, /deactivate, /activate | `user:manage` | |
| PATCH | /users/{id}/role | `user:manage` | rol değiştir (kendi rolü hariç) |
| POST | /auth/accept-invite, /forgot-password, /reset-password | — | herkese açık, tek kullanımlık bağlantı |
| GET | /audit-log | `audit:read` | `?actor_user_id=&entity_type=&entity_id=&action=&since=&until=&page=` |

### 9.2 Yanıt örneği
```json
{ "success": false, "data": null,
  "error": { "code": "VALIDATION_ERROR", "message": "İrsaliye için zorunlu alanlar eksik.",
             "details": [{"field": "vehicle_id", "rule": "BR-NOTE-01"}] },
  "meta": { "request_id": "b1f..." } }
```

### 9.3 Hata kodları
| Kod | HTTP | Ne zaman |
|---|---|---|
| UNAUTHORIZED | 401 | token yok/geçersiz |
| FORBIDDEN | 403 | rol yetkisiz |
| NOT_FOUND | 404 | yok **veya başka tenant'a ait** |
| VALIDATION_ERROR | 422 | alan doğrulama |
| INVALID_STATE_TRANSITION | 409 | durum makinesine aykırı |
| NOTE_ALREADY_ISSUED | 409 | seferde aktif irsaliye var |
| NOTE_ALREADY_INVOICED | 409 | irsaliye aktif faturada |
| SERIES_NOT_SELECTED | 422 | birden çok aktif seri, seçim yok |
| SERIES_EXHAUSTED | 409 | koçan bitti / aktif seri yok |
| CUSTOMER_MISMATCH | 422 | farklı müşteri/para birimi tek faturada |
| CONCURRENT_MODIFICATION | 409 | `row_version` uyuşmazlığı |
| IDEMPOTENCY_KEY_REUSED | 409 | Aynı `Idempotency-Key` başka bir seferle yeniden kullanıldı; ilk belge **dönmez** (OQ-19, v3.2) |
| RATE_LIMITED | 429 | çok fazla hatalı giriş denemesi; `Retry-After` başlığı bekleme süresini verir (v3.1) |
| PAYLOAD_TOO_LARGE | 413 | istek gövdesi `MAX_REQUEST_BODY_BYTES` sınırını (varsayılan 1 MiB) aştı; gövde okunmaz |
| AI_UNAVAILABLE | — | hata değil; `warnings[]` içinde bilgi |
| INTERNAL_ERROR | 500 | beklenmeyen (stack trace dönmez) |

### 9.4 `DispatchDraft` şeması
```python
class Candidate(BaseModel):
    id: int | None            # eşleşen kayıt; None = yeni
    label: str
    score: float              # 0..1

class DispatchDraft(BaseModel):
    customer: list[Candidate] = []
    shipper: list[Candidate] = []
    receiver: list[Candidate] = []
    origin_address: str | None = None
    destination_address: str | None = None
    vehicle: list[Candidate] = []
    trailer_plate: str | None = None
    driver: list[Candidate] = []
    cargo_description: str | None = None
    quantity: Decimal | None = None
    unit: Literal["TON","KG","PIECE","PALLET","M3"] | None = None
    planned_date: date | None = None
    source: Literal["LLM", "FALLBACK"]
    warnings: list[str] = []
```
Fallback regex örnekleri: plaka `\b(0[1-9]|[1-7]\d|8[01])\s?[A-Z]{1,3}\s?\d{2,5}\b`; miktar `(\d{1,3}(?:\.\d{3})*(?:,\d+)?|\d+(?:,\d+)?)\s*(ton|tn|kg|palet|adet)`; tarih `\b(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?\b`, "yarın/bugün".

### 9.5 `GET /dashboard/summary` (P7, D13)

Tek istekte beş kart. Her kart kendi verisinin ZATEN gerektirdiği izinle korunur (yeni izin yok); izni olmayan role kart `null` gelir ve verisi HİÇ sorgulanmaz. Uç nokta için `transport:read` yeter (tüm roller).

| Kart | İzin | İçerik | Zaman |
|---|---|---|---|
| `jobs` | `transport:read` | `draft`, `dispatched`, `open_total` (ŞU AN); `delivered_in_period`, `cancelled_in_period` (DÖNEM) | karma |
| `unbilled` | `invoice:read` | `ready_count`, `ready_total` (KDV HARİÇ), `incomplete_count` | ŞU AN |
| `debtors` | `ledger:read` | en borçlu 5 müşteri, `debtor_count`, `total_receivable` (yalnız POZİTİF bakiyeler) | ŞU AN |
| `monthly` | `invoice:read` (fatura alanları), `expense:read` (gider alanları) | ay ay `invoiced`+`invoice_count`, `expenses`+`expense_count`; boş aylar `0.00` | DÖNEM |
| `vehicle_expenses` | `expense:read` | en çok gider yapan 10 araç | DÖNEM |

- **Dönem:** bu ay DAHİL `months` ay; ilk ayın ilk günü ... bu ayın SON günü (İstanbul takvimi, iki uçta dahil). Teslim/iptal sayıları UTC saklanan zaman damgalarına İstanbul gün sınırıyla bakar.
- **Tanımlar (listelerle AYNI):** *faturaya hazır* = BR-INV-01 (teslim edilmiş ∧ `UNBILLED` ∧ aktif `ISSUED` irsaliye ∧ aktif kalemi yok ∧ müşteri ve fiyat dolu ∧ faturalanacak miktar > 0 ve birim); kalem tutarı BR-INV-03 (`PER_TRIP` → birim fiyat; `PER_UNIT` → `ROUND(miktar x birim fiyat, 2)`, HER SATIR yuvarlanır). Eksik olanlar `incomplete_count`'ta ayrı sayılır. Fatura toplamı yalnız `ISSUED` faturaların ARA TOPLAMIdır (taslak ve iptal HARİÇ); gider toplamı iptal edilmemiş giderlerdir.
- **Kâr/zarar HESAPLANMAZ:** fatura tutarı KDV HARİÇ, gider KDV DAHİLDİR; farkı yanıltıcı olur. Yanıttaki `monthly_note` bunu söyler.
- **Tutarlılık güvencesi:** pano, `ready-items`, `/parties/balances`, `/invoices` ve `/expenses` listeleriyle AYNI sayıyı verir (testle kanıtlıdır).
- **Salt-okunur**, sorgu sayısı veriyle büyümez (N+1 yok), her sorgu tenant filtrelidir.

---

## 10. Repo yapısı

```
ftl-carrier-platform/
├── AGENTS.md                      # bu dosyanın kısa yönlendirmesi → docs/PROJECT_SOURCE.md
├── docs/PROJECT_SOURCE.md         # BU DOSYA
├── docker-compose.yml             # mssql + api + web
├── .env.example                   # gerçek .env commit edilmez
├── backend/
│   ├── pyproject.toml, uv.lock
│   ├── Dockerfile                 # msodbcsql18 kurulu
│   ├── app/
│   │   ├── main.py
│   │   ├── core/                  # config, db (engine/session), security (jwt, hash), errors, envelope, context
│   │   ├── api/v1/                # auth, parties, vehicles, drivers, note_series, transport_jobs,
│   │   │                          # transport_notes, invoices, ledger, expenses, ai
│   │   ├── schemas/               # Pydantic v2 (istek/yanıt)
│   │   ├── models/                # SQLAlchemy 2.0 ORM (şemaya elle eşli)
│   │   ├── repositories/          # TenantRepository tabanı + tablo repo'ları; queries/ (rapor SQL'leri)
│   │   ├── services/              # transport_service, invoice_service, ledger_service, numbering, pricing
│   │   └── ai/                    # parser.py, llm_client.py, fallback.py, matching.py, masking.py
│   ├── scripts/                   # migrate.py, seed.py, create_admin.py
│   └── tests/                     # unit/, integration/ (gerçek SQL Server), conftest.py
├── database/
│   ├── migrations/                # 001_init.sql, 002_constraints.sql, 003_sp_allocate.sql, 004_triggers.sql ...
│   ├── seeds/                     # demo_seed.sql (2 tenant, kartlar, koçanlar, örnek seferler)
│   └── docs/erd.md                # güncel ERD (dbdiagram kaynağı)
├── frontend/
│   ├── src/
│   │   ├── api/                   # openapi-typescript ile üretilen tipler + fetch istemcisi
│   │   ├── pages/                 # Login, Dashboard, Jobs, JobForm, Notes, PrintNote, Invoicing,
│   │   │                          # Invoices, Ledger/Statement, Expenses, MasterData, Settings
│   │   ├── components/, hooks/, lib/
│   │   └── print/                 # matbu şablon + kalibrasyon
│   └── package.json
└── product/
    ├── acceptance/                # Gherkin senaryoları (AT-xx)
    ├── open-questions.md          # OQ-xx
    └── demo-script.md
```

---

## 11. Ortam ve çalışma kuralları

- **SQL Server:** `mcr.microsoft.com/mssql/server:2022-latest` (x86-64). Apple Silicon Mac'lerde resmi destek yok; Docker Desktop'ta Rosetta ile çalışabilir ama **kanonik geliştirme/demo veritabanı** x86 bir makinede ya da uzak sunucuda tek örnek olmalıdır.
- **Bağlantı:** `mssql+pyodbc://user:pass@host:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes` (TrustServerCertificate yalnızca geliştirmede).
- **Python:** `uv sync`, `uv run pytest`, `uv run ruff check`, `uv run mypy app`. `uv pip install` kullanılmaz; bağımlılık `uv add` ile eklenir.
- **Frontend:** `npm ci`, `npm run dev`, `npm run gen:api` (OpenAPI'den tip üretir).
- **Git:** `main` korumalı. Dal adı `feature/<kisa-ad>`, `fix/<kisa-ad>`. Değişiklikler PR ile birleştirilir. Commit mesajı: `feat(transport): issue note endpoint (BR-NOTE-03)`.
- **Gizli bilgiler:** `.env` commit edilmez; `.env.example` güncel tutulur. Anahtarlar: `DATABASE_URL`, `JWT_SECRET`, `JWT_EXPIRE_MINUTES`, `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_TIMEOUT_SECONDS`, `CORS_ORIGINS`.
- **Log:** JSON log, `request_id` ile. Kişisel veri (TCKN, telefon) ve AI metni loglanmaz.

---

### 11.x Demo verisi ve SQL paketi (P8)

* `backend/scripts/build_demo_seed.py` → `database/seeds/demo_seed.sql`: iki kurgusal şirket (ANADOLU dolu ve hatalı-gerçekçi, EGE küçük). Tutarlar `pricing.py`, irsaliye alanları `note_snapshot.py` ile hesaplanır; tarihler `@today`'e göredir; yalnızca boş DB'ye yüklenir (tek transaction, koruma `DEMO_SEED_REQUIRES_EMPTY_DATABASE`). Faturalar trigger kuralları gereği önce DRAFT yazılıp ilerletilir.
* Kullanıcılar pasif + kullanılamaz parolayla gelir; `backend/scripts/demo_users.py` yalnızca `demo.*@*.example` hesaplarını parola politikasına uyan bir parolayla açar. Repoda parola yoktur.
* `backend/scripts/build_sql_bundle.py` → `database/sql_bundle/01_schema_ddl.sql` (migration'lar + `schema_migrations` kaydı) ve `02_data_seed.sql` (OQ-16). İkisi de `--check` ile senkron denetlenir.
* `backend/tests/integration/test_demo_seed.py`: ayrı geçici DB'ye migration + seed yükler; koçan boşluksuzluğu, sayaçlar, fatura = kalem toplamı, cari = fatura - ödeme, tarih mantığı, kullanıcı kapalılığı ve **gerçek servislerle devam** (irsaliye kes, teslim, fatura düzenle/iptal) sınanır. Sefer/fatura numaralarındaki yıl yükleme yılıdır (`@year`); uygulama da yeni numarayı bu yılla ürettiği için seed'in üstünde devam edilince numaralar tutarlı kalır (ocakta yüklenen demoda önceki yıla ait tarihler yeni yılın numarasını taşıyabilir: bilinçli sadeleştirme).

### 11.y Paket sınırları (şirket bazında)

* Migration 015: `tenants.max_users`, `max_admins` (NULL = sınırsız), `ai_enabled` (varsayılan açık). Mevcut şirketler sınırsız kalır.
* **Koltuk = aktif kullanıcı + daveti bekleyen kullanıcı.** Pasifleştirme (bekleyen daveti iptal etmek dahil) koltuğu boşaltır; süresi dolmuş ama iptal edilmemiş davet koltuğu TUTAR (yönetici "pasifleştir" ile boşaltır).
* Denetlenen noktalar (`UserService._ensure_capacity`): davet (yönetici API'si ve `provision_tenant` aynı kodu kullanır), yeniden etkinleştirme (toplam + yönetici), rol değişimi ADMIN'e (yönetici). Davet kabulü ve yeniden gönderme ek koltuk istemez (koltuk davet anında ayrılmıştır). Şirket satırı `UPDLOCK` ile kilitlenir; paralel davetler sınırı aşamaz.
* Hata kodları: `USER_LIMIT_REACHED`, `ADMIN_LIMIT_REACHED` (409). Mesaj yöneticiye "pasifleştirin ya da paketi yükseltmek için bizimle iletişime geçin" der.
* Yönetici sınırları DEĞİŞTİREMEZ (`PATCH /tenant` bu alanları 422 ile reddeder). `GET /tenant` yanıtındaki `limits` salt okunur kullanımı (`used_users`, `used_admins`) gösterir.
* Sınırı yalnız biz değiştiririz: `backend/scripts/set_tenant_limits.py` (yeni sınır mevcut kullanımın altına inemez; değişiklik `TENANT_LIMITS_CHANGED` olarak denetlenir). Yeni şirkette `provision_tenant.py --max-users --max-admins --no-ai`.
* AI: `AI_ENABLED` (sunucu) VE `tenants.ai_enabled` (şirket) birlikte açıksa çalışır; biri kapalıysa özellik yoktur (404 / `enabled=false`).
* Bilinçli kapsam dışı: süreler (davet 48 sa, OTP 10 dk, oturum 8 sa) şirkete göre değişmez; güvenlik herkes için aynı. `create_admin.py` (bizim aracımız) sınırı denetlemez; sınır müşteri yöneticisini bağlar.

### 11.z İrsaliye "Sıra" numarası (OQ-29, migration 016)

* Müşterinin form örneğindeki "Sıra:" alanı = o gün şirketin düzenlediği irsaliyelerin kaçıncısı. Karar (21 Kasım 2026). Alt kararlar (öneri, onaylandı): sayım **şirket genelinde** (koçandan bağımsız), **iptal edilen (bozulan) irsaliye de sayılır**, gün sınırı İstanbul takvimi (`issue_date`).
* `transport_notes.daily_sequence` + sayaç tablosu `note_daily_counters (tenant_id, issue_date, next_value)`. `sp_next_daily_sequence` sayacı çağıranın transaction'ında artırır (iş geri alınırsa sıra da geri alınır; transaction dışında `THROW 50001`). Kilit sırası: sefer → koçan → günlük sayaç (sayaç hep sonda, kilit döngüsü olmaz).
* Değişmezdir: `TR_transport_notes_immutable` yeniden yazıldı (D18). Mevcut irsaliyeler migration'da `issued_at, id` sırasıyla geriye dönük numaralanır (testli).
* API: `NoteOut.daily_sequence`, `NoteSummary.daily_sequence`, `PrintData.daily_sequence`. Baskıda aynı belge yeniden basılınca değişmez.
* Fiyat irsaliyeye basılmaz (OQ-28 kararı): formdaki "Birim Fiyatı" ve "Tutar" sütunları boş kalır.
* Bilinçli sınırlama: ilk sıranın eşzamanlı iki belgeye verilmesi `UPDLOCK, HOLDLOCK` ile korunur (sefer/fatura sayacıyla aynı kalıp); bu mikro pencere testle zorlanamaz, kilit kalıbı kanıtlanmış olana dayanır.

## 12. Test stratejisi ve kabul kriterleri

Entegrasyon testleri **gerçek SQL Server** üzerinde çalışır (SQLite/PG yerine geçmez). Her test kendi tenant'ını oluşturur.

| ID | Senaryo | Beklenen | Kural |
|---|---|---|---|
| AT-01 | Tenant izolasyonu | A ve B kendi `A` serisinde `000001` basar; A'nın token'ı ile B'nin sefer/irsaliye/fatura id'leri 404 | ADR-05, BR-SEC-02 |
| AT-02 | Bileşik FK | A'nın seferine B'nin araç id'si yazılamaz (DB hatası → 404/422) | ADR-05 |
| AT-03 | Eşzamanlılık | 20 farklı taslak sefere 20 paralel `issue-note` (ayrı bağlantılar) → 20 benzersiz, **ardışık** numara, boşluk yok | BR-NOTE-03 |
| AT-04 | Çift tıklama | Aynı sefere aynı `Idempotency-Key` ile 2 paralel istek → tek irsaliye; farklı anahtarla ikinci istek `NOTE_ALREADY_ISSUED` | BR-NOTE-02/06 |
| AT-05 | Rollback numarası | Düzenleme sırasında hata (ör. snapshot doğrulaması) → `next_number` değişmez | BR-NOTE-03 |
| AT-06 | Snapshot değişmezliği | Düzenleme sonrası araç plakası ve firma unvanı değişir → baskı verisi eskiyi gösterir; doğrudan SQL UPDATE `ss_*` trigger ile reddedilir | BR-NOTE-05/07 |
| AT-07 | Yeniden baskı | Aynı irsaliye 2 kez basılır → numara aynı, `print_count = 2`, `next_number` değişmez | BR-PRINT-02 |
| AT-08 | Bozuk form | `SPOILED_FORM` iptal → sefer DRAFT → yeni düzenleme sonraki numarayı alır; iptal numarası listede "İptal" görünür | BR-PRINT-04, BR-NOTE-08 |
| AT-09 | Koçan bitişi | Son numara kullanıldıktan sonra düzenleme → `SERIES_EXHAUSTED` | ADR-03 |
| AT-10 | Miktar ayrımı | Fiili 18 TON, billable 25 → irsaliye 18, fatura kalemi 25 × birim fiyat | BR-JOB-05 |
| AT-11 | Sefer başı fiyat | PER_TRIP 15.000 TL → kalem 1 TRIP × 15.000 | BR-INV-03 |
| AT-12 | Mükerrer fatura engeli | Aynı irsaliye iki taslak faturaya eklenemez (`NOTE_ALREADY_INVOICED`) | BR-INV-05 |
| AT-13 | Fatura iptali → yeniden faturalama | ISSUED fatura iptal → ters cari kayıt, seferler UNBILLED, aynı irsaliye yeni faturaya eklenebilir; eski kalemler `is_active=0` olarak durur | BR-INV-07/08 |
| AT-14 | KDV ve tevkifat | subtotal 100.000, KDV %20 = 20.000, tevkifat 2/10 = 4.000 → payable 116.000 = cari borç | BR-INV-04 |
| AT-15 | Kısmi tahsilat | Borç 116.000, tahsilat 50.000 → bakiye 66.000; ekstrede yürüyen bakiye doğru | BR-LED-02/03 |
| AT-16 | Gider izolasyonu | Araç gideri eklenir → müşteri bakiyesi ve fatura toplamları değişmez | BR-EXP-02 |
| AT-17 | Faturalı irsaliye iptali | Aktif faturadaki irsaliye iptal edilemez | BR-NOTE-10 |
| AT-18 | AI fallback | `LLM_API_KEY` boş → `/ai/parse-dispatch` 200, `source=FALLBACK`, plaka ve tonaj yakalanır | BR-AI-02 |
| AT-19 | AI maskeleme | Metindeki TCKN LLM'e giden payload'da maskeli | BR-AI-04 |
| AT-20 | Rol yetkisi | FINANCE kullanıcısı `issue-note` çağıramaz (403) | BR-SEC-03 |
| AT-21 | İrsaliye hazırlayıcı | DISPATCHER sefer girer ve irsaliye yazdırır; fatura, kullanıcı ve denetim uç noktalarında 403 | BR-SEC-03 |
| AT-22 | İzleyici | VIEWER hiçbir yazan uç noktayı çağıramaz (403) | BR-SEC-03 |
| AT-23 | Denetim izi | Davet, rol değişikliği, pasifleştirme ve giriş denemeleri `audit_log`'da aktörüyle görünür; satır UPDATE/DELETE ile değiştirilemez; iş geri alınınca kayıt da gider | BR-SEC-04 |
| AT-24 | Rol değişimi | Rol değişince kişinin açık oturumu 401 olur; kendi rolünü değiştiremez | BR-SEC-05 |
| AT-25 | Parola deneme sınırı | 5 yanlış parolanın ardından doğru parola 429 alır; bilinmeyen e-posta aynı yanıtı verir; 15 dk sonra (ya da parola sıfırlamayla) giriş açılır | BR-SEC-06 |
| AT-26 | Kullanıcı sınırı | `max_users=3` iken 2 davetten sonra 3. davet `409 USER_LIMIT_REACHED`; kullanıcı, davet ve e-posta oluşmaz; pasifleştirme koltuğu boşaltır; 6 paralel davet sınırı aşamaz | Paket sınırı |
| AT-27 | Yönetici sınırı | `max_admins=1` iken ikinci ADMIN daveti, ADMIN'e terfi ve yönetici yeniden etkinleştirme `409 ADMIN_LIMIT_REACHED`; diğer roller etkilenmez | Paket sınırı |
| AT-28 | Sınırı yönetici değiştiremez | `PATCH /tenant` ile `max_users/max_admins/ai_enabled` gönderilirse 422; yalnız `set_tenant_limits.py` değiştirir ve denetim kaydı bırakır | Paket sınırı |
| AT-29 | Günlük sıra | Aynı gün 3 irsaliye kesilince "Sıra" 1,2,3; ertesi gün 1'den başlar; bozulup iptal edilen irsaliye sayılır ve yeniden kesim sonraki sırayı alır; 20 paralel kesimde 1..20 çiftsiz ve boşluksuz; hata olursa sıra geri alınır; belge ve baskı verisinde görünür, değişmez | OQ-29 |

Örnek demo metni (AT-18):
`Merhaba, yarın sabah 34 ABC 123 plakalı araçla Gebze Çimento'dan Ankara Yapı Market'e 26 ton torbalı çimento gidecek. Şoför Ali Yılmaz.`

**Definition of Done (her iş kalemi):** kod + test (ilgili BR/AT kimliğiyle) + OpenAPI güncel + arayüzde hata mesajı Türkçe + PR onaylı + `main`'de CI yeşil.

---

## 13. Kilometre taşları

| # | Hedef |
|---|---|
| 1 | Şema canlı, giriş + kartlar çalışıyor, OpenAPI v0 yayımlandı |
| 2 | Taslak → düzenle → bas → yeniden bas → bozuk form → teslim uçtan uca; AT-01..09 yeşil |
| 3 | Ay sonu faturalama → cari → tahsilat → ekstre; AT-10..20 yeşil |
| 4 | Güvenlik gözden geçirme, yük/eşzamanlılık testi, yedek/geri yükleme provası, demo |

---

## 14. Açık sorular (ilk karar toplantısı)

| ID | Soru | Varsayılan (cevap gelene kadar) |
|---|---|---|
| OQ-01 | Firma matbu (önceden numaralı) koçan mı kullanıyor, düz kâğıt mı? | Matbu koçan (ADR-03) |
| OQ-02 | Formdaki alanların tam listesi ve ölçüleri (A4/A5, nüsha sayısı, karbonlu mu)? | Bölüm 5.4 snapshot listesi |
| OQ-03 | Faturaya hazır olmak için teslim (`DELIVERED`) şart mı? | Evet |
| OQ-04 | KDV %20 ve 2/10 tevkifat tüm müşterilere mi? Hangi müşteriler muaf? | Müşteri bazlı `withholding_applies`, varsayılan 1 |
| OQ-05 | Şoför T.C. kimlik no forma basılıyor mu? | Hayır (KVKK) |
| OQ-06 | Dorse plakası forma basılıyor mu? | Evet, doluysa |
| OQ-07 | Taşıma ücreti irsaliyeye basılıyor mu? | Hayır |
| OQ-09 | LLM sağlayıcısı ve bütçesi? | `.env` ile seçilebilir; anahtar yoksa fallback. **P6:** Anthropic (Claude Haiku) varsayılan, ana düğme `AI_ENABLED`; bütçe/kullanım sınırı AÇIK |
| OQ-10 | Kanonik SQL Server nerede çalışacak? | x86 makine / uzak sunucu |
| OQ-11 | Teslim edilmiş seferde sonradan düzeltme gerekirse prosedür? | MVP dışı; manuel not + OQ kaydı |

---

## 15. v2 → v3 değişiklik özeti

| # | v2 | v3 | Neden |
|---|---|---|---|
| 1 | SQLAlchemy Async | Senkron + pyodbc | MSSQL async sürücü riski, düşük eşzamanlılık ihtiyacı |
| 2 | Numara "üretilir ve basılır" | Matbu koçan aralığı takip edilir | VUK belgeleri önceden numaralı basılır |
| 3 | Yeniden baskı her durumda aynı numara | Kâğıt bozulduysa iptal + sonraki numara | Bozuk fiziksel form tekrar kullanılamaz |
| 4 | `INVOICE_ITEMS.TransportNoteId UNIQUE` | `is_active` + filtreli UNIQUE | Fatura iptali sonrası yeniden faturalama mümkün olmalı |
| 5 | Fatura iptali tanımsız | Ters cari kayıt + seferler havuza döner | Ledger tutarlılığı |
| 6 | `users` tablosu yok | Eklendi | JWT ve denetim alanları için şart |
| 7 | Tenant'ta vergi/adres yok | Eklendi | Taşıyıcı bilgisi irsaliyeye basılır |
| 8 | Snapshot'ta adres, taşıyıcı, dorse yok | Eklendi | VUK alanları |
| 9 | KDV/tevkifat yok | Parametrik KDV + 2/10 tevkifat | Müşteri borcu tevkifatlı tutardır |
| 10 | "Otomatik faturalama" | Faturalama kaydı + dış e-fatura no | Sistem resmî e-Fatura düzenlemez |
| 11 | `agreed_price` | `price_type` + `unit_price` + `billable_quantity` | Sefer başı / ton başı fiyat ayrımı |
| 12 | Tek DRAFT durumu | 3 ayrı durum makinesi (sefer, irsaliye, fatura) + faturalama durumu | Belirsizliği kaldırmak |
| 13 | schema.sql + Alembic + ORM | SQL-first numaralı migration | Tek doğruluk kaynağı |
| 14 | Tenant izolasyonu sadece repository | + bileşik FK + 404 politikası | Derinlemesine savunma |
| 15 | Idempotency yok | `Idempotency-Key` + filtreli UNIQUE | Çift tıklama |
| 16 | Tüm kolonlar bigint (diyagram) | Doğru tipler, snake_case, yazım düzeltmeleri | Veri doğruluğu |
| 17 | KVKK değinilmemiş | Maskeleme, LLM'e göndermeme, log yasağı | Kişisel veri |
| 18 | Sevk irsaliyesi "referans girilir" / "takip edilmez" çelişkisi | Tablo yok, yalnız opsiyonel metin alanı | Tutarlılık |

