-- =====================================================================================
-- 002_constraints.sql : YABANCI ANAHTARLAR, FİLTRELİ BENZERSİZLİKLER, İNDEKSLER
-- =====================================================================================
-- 001'deki tabloları birbirine bağlar.
--
-- ADR-05 (çok kiracılı güvenlik, "veritabanı katmanı"): Alt tablolar, üst tabloya SADECE id ile
-- değil (tenant_id, id) ÇİFTİ ile bağlanır. Örnek: bir sefer, araca (tenant_id, vehicle_id) ile
-- bağlıdır. Böylece A şirketinin seferine B şirketinin aracını yazmak, uygulama kodunda hata
-- olsa bile VERİTABANI tarafından reddedilir. Bu, kodun sızdırabileceği hatalara karşı son
-- savunma hattıdır. Bunun çalışması için üst tabloda UNIQUE (tenant_id, id) bulunmalıdır
-- (001'de tanımlandı).
--
-- Silme davranışı: Tüm yabancı anahtarlar NO ACTION'dır, yani bağlı kaydı olan satır silinemez.
-- İş tablolarında zaten fiziksel silme yoktur (kayıtlar 5 yıl saklanır, VUK 253).
--
-- Not: bileşik FK'de kolonlardan biri NULL ise (ör. taslak sefer, henüz araç seçilmemiş) SQL Server
-- o FK'yi kontrol etmez. tenant_id her zaman dolu olduğu için bu istediğimiz davranıştır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- tenant_id -> tenants(id) : her tabloda "bu kayıt hangi şirkete ait" bağlantısı
------------------------------------------------------------------------------
ALTER TABLE dbo.users                 ADD CONSTRAINT FK_users_tenant                 FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.parties               ADD CONSTRAINT FK_parties_tenant               FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.vehicles              ADD CONSTRAINT FK_vehicles_tenant              FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.drivers               ADD CONSTRAINT FK_drivers_tenant               FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.note_series           ADD CONSTRAINT FK_note_series_tenant           FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.transport_jobs        ADD CONSTRAINT FK_transport_jobs_tenant        FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.transport_notes       ADD CONSTRAINT FK_transport_notes_tenant       FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.transport_note_events ADD CONSTRAINT FK_transport_note_events_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.invoices              ADD CONSTRAINT FK_invoices_tenant              FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.invoice_items         ADD CONSTRAINT FK_invoice_items_tenant         FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.ledger_entries        ADD CONSTRAINT FK_ledger_entries_tenant        FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.expenses              ADD CONSTRAINT FK_expenses_tenant              FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
GO

------------------------------------------------------------------------------
-- created_by -> users : kaydı kim oluşturdu (aynı tenant'tan bir kullanıcı olmak zorunda)
------------------------------------------------------------------------------
-- created_by boş olabilir (ilk admin hesabı, sistem tarafından açılan kayıtlar).
ALTER TABLE dbo.users           ADD CONSTRAINT FK_users_created_by           FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.parties         ADD CONSTRAINT FK_parties_created_by         FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.vehicles        ADD CONSTRAINT FK_vehicles_created_by        FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.drivers         ADD CONSTRAINT FK_drivers_created_by         FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.note_series     ADD CONSTRAINT FK_note_series_created_by     FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.transport_jobs  ADD CONSTRAINT FK_transport_jobs_created_by  FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_created_by FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.invoices        ADD CONSTRAINT FK_invoices_created_by        FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.invoice_items   ADD CONSTRAINT FK_invoice_items_created_by   FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.ledger_entries  ADD CONSTRAINT FK_ledger_entries_created_by  FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.expenses        ADD CONSTRAINT FK_expenses_created_by        FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
GO

------------------------------------------------------------------------------
-- transport_jobs : sefer -> firmalar, araç, şoför
------------------------------------------------------------------------------
-- Üç farklı firma rolü ayrı kolonlarla bağlanır: müşteri (fatura muhatabı), gönderen, alıcı.
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_customer FOREIGN KEY (tenant_id, customer_id) REFERENCES dbo.parties  (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_shipper  FOREIGN KEY (tenant_id, shipper_id)  REFERENCES dbo.parties  (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_receiver FOREIGN KEY (tenant_id, receiver_id) REFERENCES dbo.parties  (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_vehicle  FOREIGN KEY (tenant_id, vehicle_id)  REFERENCES dbo.vehicles (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_driver   FOREIGN KEY (tenant_id, driver_id)   REFERENCES dbo.drivers  (tenant_id, id);
GO

------------------------------------------------------------------------------
-- transport_notes : irsaliye -> sefer, koçan, kullanıcılar
------------------------------------------------------------------------------
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_job          FOREIGN KEY (tenant_id, job_id)          REFERENCES dbo.transport_jobs (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_series       FOREIGN KEY (tenant_id, series_id)       REFERENCES dbo.note_series    (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_issued_by    FOREIGN KEY (tenant_id, issued_by)       REFERENCES dbo.users          (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_printed_by   FOREIGN KEY (tenant_id, last_printed_by)  REFERENCES dbo.users          (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_cancelled_by FOREIGN KEY (tenant_id, cancelled_by)     REFERENCES dbo.users          (tenant_id, id);
GO

ALTER TABLE dbo.transport_note_events ADD CONSTRAINT FK_note_events_note FOREIGN KEY (tenant_id, note_id) REFERENCES dbo.transport_notes (tenant_id, id);
ALTER TABLE dbo.transport_note_events ADD CONSTRAINT FK_note_events_user FOREIGN KEY (tenant_id, user_id) REFERENCES dbo.users           (tenant_id, id);
GO

------------------------------------------------------------------------------
-- invoices ve invoice_items : fatura -> müşteri; kalem -> fatura, irsaliye, sefer
------------------------------------------------------------------------------
-- Kalem ile irsaliye/sefer arasındaki ek tutarlılık kontrolü 006 dosyasındadır.
ALTER TABLE dbo.invoices      ADD CONSTRAINT FK_invoices_customer     FOREIGN KEY (tenant_id, customer_id)       REFERENCES dbo.parties         (tenant_id, id);
ALTER TABLE dbo.invoice_items ADD CONSTRAINT FK_invoice_items_invoice FOREIGN KEY (tenant_id, invoice_id)        REFERENCES dbo.invoices        (tenant_id, id);
ALTER TABLE dbo.invoice_items ADD CONSTRAINT FK_invoice_items_note    FOREIGN KEY (tenant_id, transport_note_id) REFERENCES dbo.transport_notes (tenant_id, id);
ALTER TABLE dbo.invoice_items ADD CONSTRAINT FK_invoice_items_job     FOREIGN KEY (tenant_id, job_id)            REFERENCES dbo.transport_jobs  (tenant_id, id);
GO

------------------------------------------------------------------------------
-- ledger_entries : cari hareket -> müşteri, fatura, ters çevrilen kayıt
------------------------------------------------------------------------------
-- reversal_of_id aynı tabloya bağlanır (kendine başvuru): ters kayıt, düzelttiği kaydı gösterir.
ALTER TABLE dbo.ledger_entries ADD CONSTRAINT FK_ledger_entries_party    FOREIGN KEY (tenant_id, party_id)       REFERENCES dbo.parties        (tenant_id, id);
ALTER TABLE dbo.ledger_entries ADD CONSTRAINT FK_ledger_entries_invoice  FOREIGN KEY (tenant_id, invoice_id)     REFERENCES dbo.invoices       (tenant_id, id);
ALTER TABLE dbo.ledger_entries ADD CONSTRAINT FK_ledger_entries_reversal FOREIGN KEY (tenant_id, reversal_of_id) REFERENCES dbo.ledger_entries (tenant_id, id);
GO

------------------------------------------------------------------------------
-- expenses : gider -> araç (zorunlu), sefer (isteğe bağlı)
------------------------------------------------------------------------------
ALTER TABLE dbo.expenses ADD CONSTRAINT FK_expenses_vehicle FOREIGN KEY (tenant_id, vehicle_id) REFERENCES dbo.vehicles       (tenant_id, id);
ALTER TABLE dbo.expenses ADD CONSTRAINT FK_expenses_job     FOREIGN KEY (tenant_id, job_id)     REFERENCES dbo.transport_jobs (tenant_id, id);
GO

------------------------------------------------------------------------------
-- Filtreli UNIQUE indeksler ("yalnızca şu koşulu sağlayan satırlarda benzersiz")
------------------------------------------------------------------------------
-- Normal UNIQUE kısıtı NULL değerleri de çakışma sayar ve "yalnızca aktif olanlar" diyemez.
-- Filtreli indeks (WHERE ...) bunu çözer. Bu indekslerin oluşması ve veri eklerken çalışması
-- için bağlantıda QUOTED_IDENTIFIER ON olmalıdır (dosya başında açtık; sqlcmd ile elle
-- çalıştırırken -I seçeneği gerekir).

-- Firma vergi numarası ve şoför kimlik numarası: boş olabilir, doluysa tenant içinde benzersiz.
CREATE UNIQUE INDEX UX_parties_tenant_tax_number
    ON dbo.parties (tenant_id, tax_number) WHERE tax_number IS NOT NULL;
CREATE UNIQUE INDEX UX_drivers_tenant_identity
    ON dbo.drivers (tenant_id, identity_number) WHERE identity_number IS NOT NULL;

-- ADR-03: Aynı seri harfi için aynı anda tek aktif koçan aralığı. Eski koçan bitince önce
-- pasife alınır, sonra yenisi tanımlanır.
CREATE UNIQUE INDEX UX_note_series_active_code
    ON dbo.note_series (tenant_id, series_code) WHERE is_active = 1;

-- BR-NOTE-02: Bir seferin aynı anda yalnızca BİR aktif (ISSUED) irsaliyesi olabilir. İptal
-- edilmiş irsaliyeler filtre dışındadır, o yüzden iptalden sonra yenisi düzenlenebilir.
CREATE UNIQUE INDEX UX_transport_notes_active_job
    ON dbo.transport_notes (job_id) WHERE status = 'ISSUED';
-- BR-NOTE-06: Aynı Idempotency-Key ikinci bir belge üretemez (çift tıklama koruması).
CREATE UNIQUE INDEX UX_transport_notes_idempotency
    ON dbo.transport_notes (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

-- BR-INV-05: Bir irsaliye aynı anda yalnızca BİR aktif fatura kaleminde bulunabilir. Fatura iptal
-- edilince kalem is_active = 0 olur ve irsaliye yeniden faturalanabilir hâle gelir.
CREATE UNIQUE INDEX UX_invoice_items_active_note
    ON dbo.invoice_items (transport_note_id) WHERE is_active = 1;

-- BR-LED-01: Bir cari kayıt en fazla BİR kez ters çevrilebilir.
CREATE UNIQUE INDEX UX_ledger_entries_reversal
    ON dbo.ledger_entries (reversal_of_id) WHERE reversal_of_id IS NOT NULL;
GO

------------------------------------------------------------------------------
-- İkincil indeksler (sorguları hızlandırır)
------------------------------------------------------------------------------
-- İlk ikisi rapor (bölüm 5.4) tarafından istenir; diğerleri sık kullanılacak yabancı anahtar
-- yollarını hızlandırır. İndeks eklemek veriyi değiştirmez, yalnızca arama hızını etkiler.
CREATE INDEX IX_transport_jobs_status_date
    ON dbo.transport_jobs (tenant_id, execution_status, planned_date);   -- "açık seferler" listesi
CREATE INDEX IX_transport_jobs_customer_invoicing
    ON dbo.transport_jobs (tenant_id, customer_id, invoicing_status);    -- "faturaya hazır" sorgusu
CREATE INDEX IX_transport_notes_job
    ON dbo.transport_notes (tenant_id, job_id);
CREATE INDEX IX_note_events_note
    ON dbo.transport_note_events (tenant_id, note_id);
CREATE INDEX IX_invoices_customer_status
    ON dbo.invoices (tenant_id, customer_id, status);
CREATE INDEX IX_invoice_items_invoice
    ON dbo.invoice_items (tenant_id, invoice_id);
CREATE INDEX IX_ledger_entries_party_date
    ON dbo.ledger_entries (tenant_id, party_id, entry_date);             -- cari ekstre
CREATE INDEX IX_expenses_vehicle_date
    ON dbo.expenses (tenant_id, vehicle_id, expense_date);
CREATE INDEX IX_expenses_job
    ON dbo.expenses (tenant_id, job_id) WHERE job_id IS NOT NULL;
GO
