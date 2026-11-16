-- =====================================================================================
-- 013_note_template_fields.sql : İRSALİYE ŞABLONU ALANLARI (PROJECT_SOURCE §2b)
-- =====================================================================================
-- Sevk irsaliyesi şablonu şu bilgileri bastırır; bunların bir kısmı için şemada yer yoktu:
--
--   * Aracı (taşıyıcı) firma LOGOSU                       -> tenants.logo_*
--   * ALICI ve GÖNDEREN: Vergi Dairesi, Vergi No, E-posta, Telefon
--                                                         -> transport_notes.ss_shipper_* / ss_receiver_*
--   * Fiili Sevk Tarihi                                   -> transport_notes.ss_dispatch_date
--   * Notlar                                              -> transport_notes.ss_notes
--   * Ürün Kodu (opsiyonel)                               -> transport_jobs.product_code + ss_product_code
--   * Taşeron/kiralık araç sahibi unvanı (opsiyonel)      -> vehicles.owner_title + ss_vehicle_owner_title
--
-- İLKE (ADR-02, BR-PRINT-01): baskıya giden her değer düzenleme anında `ss_*` kolonuna KOPYALANIR;
-- belge sonradan kart değişse de değişmez. Logo bunun dışındadır: ticari kimliktir, hukuki
-- içerik değildir; yeniden baskıda güncel logo kullanılır.
--
-- Yeni `ss_*` kolonları NULL'a izinlidir: kart verisi (VD, e-posta, telefon) zaten boş olabilir ve
-- ürün kodu / araç sahibi opsiyoneldir. Servis, düzenleme anında her zaman doldurmayı dener.
-- Mevcut satırlar (varsa) NULL kalır.
--
-- DİKKAT (D18): TR_transport_notes_immutable YALNIZCA saydığı kolonları korur. Yeni bir `ss_*`
-- kolonu trigger'a eklenmezse sessizce DEĞİŞTİRİLEBİLİR kalır. Bu yüzden aşağıda trigger
-- yeniden yazılır; entegrasyon testi (test_note_immutability.py) her `ss_*` kolonunun trigger
-- tanımında geçtiğini ve değiştirilince reddedildiğini doğrular.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- tenants: logo
------------------------------------------------------------------------------
-- Küçük bir görüntü (PNG/JPEG/SVG, en çok 512 KB). Dosya sistemi yerine veritabanında tutulur:
-- yedekle/geri yükle ile birlikte gider ve tenant silme/yedekleme tek yerde kalır.
ALTER TABLE dbo.tenants ADD
    logo_data          VARBINARY(MAX)  NULL,
    logo_content_type  NVARCHAR(50)    NULL,
    logo_updated_at    DATETIME2(0)    NULL;
GO

-- Yeni kolonlara başvuran kısıt, kolonların eklendiği batch'ten SONRA gelmelidir (derleme sırası).
ALTER TABLE dbo.tenants ADD CONSTRAINT CK_tenants_logo CHECK (
    (logo_data IS NULL AND logo_content_type IS NULL AND logo_updated_at IS NULL)
    OR
    (logo_data IS NOT NULL AND logo_updated_at IS NOT NULL
        AND logo_content_type IN ('image/png', 'image/jpeg', 'image/svg+xml')
        AND DATALENGTH(logo_data) BETWEEN 1 AND 524288)
);
GO

------------------------------------------------------------------------------
-- kartlar: iki opsiyonel alan
------------------------------------------------------------------------------
ALTER TABLE dbo.transport_jobs ADD product_code NVARCHAR(50)  NULL;   -- ürün kodu (D16)
ALTER TABLE dbo.vehicles       ADD owner_title  NVARCHAR(200) NULL;   -- taşeron/kiralık araç sahibi (D17)
GO

------------------------------------------------------------------------------
-- transport_notes: 12 yeni snapshot kolonu
------------------------------------------------------------------------------
ALTER TABLE dbo.transport_notes ADD
    ss_shipper_tax_office   NVARCHAR(100) NULL,
    ss_shipper_tax_number   NVARCHAR(11)  NULL,
    ss_shipper_email        NVARCHAR(254) NULL,
    ss_shipper_phone        NVARCHAR(30)  NULL,
    ss_receiver_tax_office  NVARCHAR(100) NULL,
    ss_receiver_tax_number  NVARCHAR(11)  NULL,
    ss_receiver_email       NVARCHAR(254) NULL,
    ss_receiver_phone       NVARCHAR(30)  NULL,
    ss_dispatch_date        DATE          NULL,      -- Fiili Sevk Tarihi
    ss_notes                NVARCHAR(1000) NULL,     -- birleşik not metni (servis üretir)
    ss_product_code         NVARCHAR(50)  NULL,
    ss_vehicle_owner_title  NVARCHAR(200) NULL;
GO

------------------------------------------------------------------------------
-- Değişmezlik trigger'ı: 004'teki liste + 12 yeni kolon
------------------------------------------------------------------------------
-- Mantık 004 ile aynıdır: eski ve yeni değerlerin INTERSECT'i boşsa (bir kolon bile farklıysa)
-- THROW. INTERSECT, NULL = NULL kabul eder; yani "NULL iken NULL kaldı" değişiklik sayılmaz
-- (yeni kolonların çoğu NULL olabilir, bu yüzden bu önemlidir).
CREATE OR ALTER TRIGGER dbo.TR_transport_notes_immutable
ON dbo.transport_notes
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE NOT EXISTS (
            SELECT i.tenant_id, i.job_id, i.series_id, i.series_code, i.sequence_number,
                   i.document_number, i.issue_date,
                   i.ss_carrier_title, i.ss_carrier_tax_office, i.ss_carrier_tax_number, i.ss_carrier_address,
                   i.ss_shipper_title, i.ss_shipper_address,
                   i.ss_shipper_tax_office, i.ss_shipper_tax_number, i.ss_shipper_email, i.ss_shipper_phone,
                   i.ss_receiver_title, i.ss_receiver_address,
                   i.ss_receiver_tax_office, i.ss_receiver_tax_number, i.ss_receiver_email, i.ss_receiver_phone,
                   i.ss_origin, i.ss_destination,
                   i.ss_vehicle_plate, i.ss_trailer_plate, i.ss_vehicle_owner_title,
                   i.ss_driver_name, i.ss_driver_identity_number,
                   i.ss_cargo_description, i.ss_quantity, i.ss_unit, i.ss_product_code,
                   i.ss_shipper_waybill_ref, i.ss_dispatch_date, i.ss_notes
            INTERSECT
            SELECT d.tenant_id, d.job_id, d.series_id, d.series_code, d.sequence_number,
                   d.document_number, d.issue_date,
                   d.ss_carrier_title, d.ss_carrier_tax_office, d.ss_carrier_tax_number, d.ss_carrier_address,
                   d.ss_shipper_title, d.ss_shipper_address,
                   d.ss_shipper_tax_office, d.ss_shipper_tax_number, d.ss_shipper_email, d.ss_shipper_phone,
                   d.ss_receiver_title, d.ss_receiver_address,
                   d.ss_receiver_tax_office, d.ss_receiver_tax_number, d.ss_receiver_email, d.ss_receiver_phone,
                   d.ss_origin, d.ss_destination,
                   d.ss_vehicle_plate, d.ss_trailer_plate, d.ss_vehicle_owner_title,
                   d.ss_driver_name, d.ss_driver_identity_number,
                   d.ss_cargo_description, d.ss_quantity, d.ss_unit, d.ss_product_code,
                   d.ss_shipper_waybill_ref, d.ss_dispatch_date, d.ss_notes
         )
    )
        THROW 50010, 'IMMUTABLE_NOTE: number, series, issue_date, job_id and ss_* columns cannot change', 1;
END
GO
