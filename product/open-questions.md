# Açık Sorular (OQ)

> Kaynak: [docs/PROJECT_SOURCE.md](../docs/PROJECT_SOURCE.md) §14. Cevap gelene kadar "Varsayılan" sütunu uygulanır.
> Durum: `AÇIK` · `KARAR` (cevaplandı, ilgili ADR/BR güncellenmeli) · `KAPALI`

## İlk karar toplantısı (PROJECT_SOURCE §14)

| ID | Soru | Varsayılan | Durum |
|---|---|---|---|
| OQ-01 | Firma matbu (önceden numaralı) koçan mı kullanıyor, düz kâğıt mı? | Matbu koçan (ADR-03) | AÇIK |
| OQ-02 | Formdaki alanların tam listesi ve ölçüleri (A4/A5, nüsha sayısı, karbonlu mu)? | §5.4 snapshot listesi | AÇIK |
| OQ-03 | Faturaya hazır olmak için teslim (`DELIVERED`) şart mı? | Evet | AÇIK |
| OQ-04 | KDV %20 ve 2/10 tevkifat tüm müşterilere mi? Hangi müşteriler muaf? | Müşteri bazlı `withholding_applies`, varsayılan 1 | AÇIK |
| OQ-05 | Şoför T.C. kimlik no forma basılıyor mu? | Hayır (KVKK) | AÇIK |
| OQ-06 | Dorse plakası forma basılıyor mu? | Evet, doluysa | AÇIK |
| OQ-07 | Taşıma ücreti irsaliyeye basılıyor mu? | Hayır | AÇIK |
| OQ-09 | LLM sağlayıcısı ve bütçesi? | `.env` ile seçilebilir; anahtar yoksa fallback | AÇIK |
| OQ-10 | Kanonik SQL Server nerede çalışacak? | Lokal: Docker + Rosetta (amd64 emülasyon). Eşzamanlılık testleri (AT-03/04): x86 makine. **Ortak ortam kiti hazır** (`deploy/`): VPN ile erişilen bir makinede ya da aynı dosyalarla VPS'te. Ev sahibi x86 olursa AT-03/04 kanonik sayılır | KARAR |
| OQ-11 | Teslim edilmiş seferde sonradan düzeltme gerekirse prosedür? | MVP dışı; manuel not + OQ kaydı | AÇIK |

## Mimari gözden geçirmeden çıkanlar (22 Ekim 2026)

| ID | Soru / Bulgu | Önerilen varsayılan | Durum |
|---|---|---|---|
| OQ-12 | `job_number` (`S-{yıl}-{6}`) ve `invoice_number` (`F-{yıl}-{4}`) eşzamanlı nasıl üretilir? §5'te sayaç tablosu yok; `MAX()+1` yarış koşulu üretir. | Yeni tablo `document_counters (tenant_id, counter_type, year, next_value)`; `UPDATE ... WITH (UPDLOCK, ROWLOCK) OUTPUT deleted.next_value`. Boşluk kabul edilir. | AÇIK |
| OQ-13 | Bileşik FK'lerde `tenant_id` birden çok ilişkide paylaşılır. SQLAlchemy `relationship()` bu kolonu yazmaya çalışır ve çakışma uyarısı verir. | ORM modellerinde yazılabilir `relationship` tanımlama; gerekiyorsa yalnız `viewonly=True`. Join'ler repository'de açık yazılır. | AÇIK |
| OQ-14 | SQL Server, aynı DML eylemi için trigger tanımlı tabloda `OUTPUT` (INTO'suz) kabul etmez. SQLAlchemy MSSQL `OUTPUT inserted.*` kullanır. | Trigger'lı tablolarda (`transport_notes`, `ledger_entries`) `__table_args__ = {"implicit_returning": False}`. ADR-08'e not eklenmeli. | AÇIK |
| OQ-15 | ADR-08: DDL ile elle yazılan ORM iki ayrı kaynak; sessiz drift riski. | ORM metadata ↔ `INFORMATION_SCHEMA` karşılaştıran entegrasyon testi (schema drift test), CI'da zorunlu. | AÇIK |
| OQ-16 | Veritabanını tek komutla kurmak için tek dosyalık SQL (`01_schema_ddl.sql` + `02_data_seed.sql`) isteniyor; biz numaralı migration kullanırız. | Migration'lar tek kaynak kalır. `backend/scripts/build_sql_bundle.py`, migration'ları birleştirerek paket dosyalarını üretir. Paket dosyası elle düzenlenmez. | **UYGULANDI (P8):** `build_sql_bundle.py` → `database/sql_bundle/01_schema_ddl.sql` + `02_data_seed.sql`; testle senkron ve boş DB'de kurulumu doğrulandı. |
| OQ-18 | `ss_*` snapshot kolonları 3NF ihlali gibi görünür. | Gerekçe "temporal snapshot": değer düzenleme anına (`issued_at`) fonksiyonel bağımlıdır, kart tablosuna değil. | AÇIK |
| OQ-19 | `Idempotency-Key` aynı anahtarla **farklı** `job_id` için gelirse ne döner? | `409 CONFLICT` benzeri hata (yeni kod gerekir: `IDEMPOTENCY_KEY_REUSED`); ilk belge döndürülmez. **Uygulandı:** `ErrorCode.IDEMPOTENCY_KEY_REUSED` (409) eklendi, spec §9.3 güncellendi; servis davranışı P2'de. | KARAR |
| OQ-21 | Parola adımında giriş denemesi sınırı (brute-force koruması) yok: bir saldırgan bir hesaba sınırsız parola deneyebilir. (E-posta kodu adımının kendi sınırları var: 5 deneme, 60 sn bekleme, saatte 5 kod.) | Uygulandı (BR-SEC-06): e-posta başına 5, IP başına 30 hatalı parola / 15 dk → 15 dk kilit (doğru parola da reddedilir, 429 `RATE_LIMITED` + `Retry-After`). Kayıtsız e-postalar da sayılır (hesap sayımı sızmaz), anahtarlar HMAC özeti, parola sıfırlama kilidi kaldırır, kilit başlangıcı denetim kaydına yazılır. Kabul edilen ödünleşim: başkasının e-postasını kilitleme (15 dk). | KARAR |
| OQ-22 | E-posta koduyla 2 adımlı doğrulama (2FA): MVP dışıydı, sonradan eklendi. | Uygulandı: e-posta + parola, sonra e-postaya gelen 6 haneli kod (`MFA_ENABLED`, prod'da zorunlu). Kod HMAC özeti olarak saklanır; 10 dk, 5 deneme, 60 sn bekleme, saatte 5 kod. Güçlü alternatif: authenticator uygulaması (TOTP), kurtarma kodları. | KARAR |
| OQ-23 | Hesaplar nasıl açılır? Ortak ortamda kimse başkasının parolasını bilmemeli. | Uygulandı: yalnızca taşıyıcı çalışanları (ADMIN/OPERATOR/FINANCE) girer, müşteri portalı yok. Hesap davetle açılır (48 sa, tek kullanımlık, HMAC özeti); "parolamı unuttum" aynı mekanizma (30 dk). Genel yanıtlar (hesap sayımı yok), bekleme + saatlik sınır. Bilinen sınırlar: parola değişince eski access token süresi dolana kadar geçerli; davette "e-posta kayıtlı" bilgisi bilerek gizlenir. | KARAR |
| OQ-24 | Şoför hakediş/prim hesabı: kurallar belirsiz (sefer başı mı, ton/km mı, yüzde mi?). Spec'te taşeron hakedişi "Won't", şoför primi hiç geçmiyor. | Ayrı bir özellik olarak sonra tasarlanır. İzin kataloğunda `payroll:read` yer ayrıldı ve FINANCE rolüne verildi; hesaplama ve veri modeli kurallar netleşince eklenir. | AÇIK |
| OQ-25 | E-posta değişimi ve ayrılan kişinin adresi: e-posta giriş ve 2FA anahtarı olduğu için değiştirmek hesap ele geçirme vektörüdür. | Şimdilik yok. Geçici yol: eski hesap pasifleştirilir, yeni adrese davet gider (kişi yeni `id` alır; eski kayıtlar eski satırda kalır, denetim kaydındaki ad/e-posta kopyası sayesinde okunur). E-posta KÜRESEL benzersiz kalır (karar). Gerçek ihtiyaçta: yeni adrese onay bağlantısı + eski adrese bildirim + `user_email_history` + oturum iptali. | AÇIK |
| OQ-26 | Yetki modeli: rol editörü (müşteri kendi rolünü tanımlasın) gerekli mi? | Hayır: roller biz tarafından şablonlardan atanır (karar, 27 Ekim 2026). Özel rol ihtiyacı doğarsa `roles`/`role_permissions` tablolarına taşınır; uç noktalar izne baktığı için değişmez. | KARAR |
| OQ-27 | İrsaliye şablonu hukuki yeterliliği (mali müşavire sorulacak): (a) başlık **"SEVK İRSALİYESİ"** olarak kararlaştırıldı; ancak spec §2.1'e göre sevk irsaliyesi malı gönderen fabrikanın belgesidir, taşıyıcının belgesi taşıma irsaliyesidir (VUK 240/a). Başlık şablon ayarıdır, sabit gömülmez. (b) Firma hem kendi/kiralık araçla hem taşeron/aracı olarak çalışıyor; taşeron araçta fiili taşıyıcı unvanı belgede yeterli mi? (c) Aracı firma VD/VKN şablondan çıkarılmış; taşıyıcı vergi bilgisi belgede kalmalı mı? | (a) Başlık "SEVK İRSALİYESİ" (kullanıcı kararı). (b) Araç kartında opsiyonel `owner_title` → `ss_vehicle_owner_title`, "Taşıyıcı Bilgileri" kutusunda ek satır. (c) `ss_carrier_tax_*` snapshot'ta tutulur; şablona geri eklenmesi önerilir. Cevap yapıyı değiştirirse yalnız şablon + `ss_carrier_*` kaynağı etkilenir. | AÇIK |
| OQ-28 | Müşterinin form örneği "Birim Fiyatı" ve "Tutar" sütunları içeriyor; OQ-07 kararı fiyatı irsaliyeye BASMAMAK. Hangisi geçerli? | Şimdilik fiyat basılmaz (sütunlar boş kalır). Müşteri isterse snapshot'a fiyat kolonu eklenir (yeni migration; değişmezlik trigger'ı da güncellenir). | **KARAR (21 Kasım 2026):** fiyat BASILMAZ. "Birim Fiyatı" ve "Tutar" sütunları formda başlık olarak kalır, boş bırakılır (OQ-07 geçerli). Snapshot'a fiyat kolonu eklenmez. |
| OQ-29 | Formdaki "Sıra:" alanı ne? (kalem sırası mı, günlük sıra no mu?) ve form düz A4 mü, matbu mu (OQ-01)? PDF A4 dikey, düz kâğıt görünümlü ama koçan numaralı değil. | PDF A4 düz şablon kabul edilir: "İrsaliye NO" = belge numaramız, "Sıra" boş. Müşteriye sorulacak. | **KARAR (21 Kasım 2026):** "Sıra" = o günün kaçıncı irsaliyesi. Uygulama gerekir: yeni snapshot alanı (migration 016, değişmezlik trigger'ı güncellenir). **UYGULANDI** (migration 016): şirket geneli, günlük, iptaller dahil sayılır. |

