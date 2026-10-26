-- =====================================================================================
-- 004_triggers.sql : DEĞİŞMEZLİK KORUMALARI (trigger)
-- =====================================================================================
-- Trigger = belirli bir işlem (UPDATE, DELETE) olduğunda veritabanının otomatik çalıştırdığı kod.
--
-- Amaç: Bazı kayıtlar hukuken ve muhasebe açısından DEĞİŞMEMELİDİR. Uygulama kodu bunu zaten
-- uygular (BR-NOTE-07, BR-LED-01), ama kodda bir hata ya da biri SQL ile doğrudan müdahale
-- ederse veri bozulabilir. Trigger, "ikinci savunma hattı" olarak bunu VERİTABANI düzeyinde
-- engeller.
--
--   transport_notes        : numara, seri, tarih, sefer ve ss_* kolonları değiştirilemez; satır silinemez.
--                            (Baskı sayısı, iptal alanları gibi kolonlar değişebilir.)
--   ledger_entries         : hiçbir satır değiştirilemez ya da silinemez. Düzeltme = ters kayıt ekle.
--   transport_note_events  : yalnızca ekleme; değiştirilemez ya da silinemez.
--
-- OQ-14 notu (ORM için): SQL Server, AFTER trigger'ı olan bir tabloda "OUTPUT" (INTO'suz)
-- içeren UPDATE/INSERT'e izin vermez. ORM modelinde transport_notes için
-- `implicit_returning = False` ayarlanmalıdır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- İrsaliyenin değişmez alanlarını koru (UPDATE sonrası çalışır)
------------------------------------------------------------------------------
-- `inserted` = güncellemeden SONRAKİ satırlar, `deleted` = güncellemeden ÖNCEKİ satırlar.
-- Korunan kolonlardan biri değiştiyse THROW ile hata fırlatılır ve güncelleme geri alınır.
CREATE OR ALTER TRIGGER dbo.TR_transport_notes_immutable
ON dbo.transport_notes
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- INTERSECT, iki satırdaki değerleri karşılaştırırken NULL = NULL kabul eder. Bu önemli:
    -- ss_trailer_plate gibi boş olabilen kolonlarda "NULL iken NULL kaldı" değişiklik sayılmamalı.
    -- Mantık: "eski ile yeni değerlerin kesişimi YOKSA (yani bir kolon bile farklıysa) hata ver".
    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE NOT EXISTS (
            SELECT i.tenant_id, i.job_id, i.series_id, i.series_code, i.sequence_number,
                   i.document_number, i.issue_date,
                   i.ss_carrier_title, i.ss_carrier_tax_office, i.ss_carrier_tax_number, i.ss_carrier_address,
                   i.ss_shipper_title, i.ss_shipper_address,
                   i.ss_receiver_title, i.ss_receiver_address,
                   i.ss_origin, i.ss_destination,
                   i.ss_vehicle_plate, i.ss_trailer_plate,
                   i.ss_driver_name, i.ss_driver_identity_number,
                   i.ss_cargo_description, i.ss_quantity, i.ss_unit, i.ss_shipper_waybill_ref
            INTERSECT
            SELECT d.tenant_id, d.job_id, d.series_id, d.series_code, d.sequence_number,
                   d.document_number, d.issue_date,
                   d.ss_carrier_title, d.ss_carrier_tax_office, d.ss_carrier_tax_number, d.ss_carrier_address,
                   d.ss_shipper_title, d.ss_shipper_address,
                   d.ss_receiver_title, d.ss_receiver_address,
                   d.ss_origin, d.ss_destination,
                   d.ss_vehicle_plate, d.ss_trailer_plate,
                   d.ss_driver_name, d.ss_driver_identity_number,
                   d.ss_cargo_description, d.ss_quantity, d.ss_unit, d.ss_shipper_waybill_ref
         )
    )
        THROW 50010, 'IMMUTABLE_NOTE: number, series, issue_date, job_id and ss_* columns cannot change', 1;
END
GO

------------------------------------------------------------------------------
-- İrsaliye satırı silinemez
------------------------------------------------------------------------------
-- INSTEAD OF = "silme işlemi yapılacağına bunu çalıştır". Silme hiç gerçekleşmez, hata döner.
-- Hatalı belge silinmez; iptal edilir (status = CANCELLED) ve ofiste saklanır.
CREATE OR ALTER TRIGGER dbo.TR_transport_notes_no_delete
ON dbo.transport_notes
INSTEAD OF DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50011, 'IMMUTABLE_NOTE: transport_notes rows cannot be deleted (cancel the note instead)', 1;
END
GO

------------------------------------------------------------------------------
-- Cari hareketler yalnızca eklenir
------------------------------------------------------------------------------
-- Muhasebe kuralı: yanlış girilen kayıt silinmez/değiştirilmez, "ters kayıt" ile düzeltilir.
-- Böylece geçmiş her zaman izlenebilir kalır ve bakiye geriye dönük sessizce değişemez.
CREATE OR ALTER TRIGGER dbo.TR_ledger_entries_append_only
ON dbo.ledger_entries
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50020, 'APPEND_ONLY: ledger_entries rows cannot be updated or deleted (add a REVERSAL row)', 1;
END
GO

------------------------------------------------------------------------------
-- İrsaliye olay geçmişi yalnızca eklenir
------------------------------------------------------------------------------
-- Denetim izi (audit trail) güvenilir olsun diye geçmiş olaylar sonradan değiştirilemez.
CREATE OR ALTER TRIGGER dbo.TR_transport_note_events_append_only
ON dbo.transport_note_events
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50030, 'APPEND_ONLY: transport_note_events rows cannot be updated or deleted', 1;
END
GO
