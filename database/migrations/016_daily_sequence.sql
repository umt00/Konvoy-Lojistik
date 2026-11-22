-- =====================================================================================
-- 016_daily_sequence.sql : İRSALİYENİN "SIRA" NUMARASI (o günün kaçıncı irsaliyesi)
-- =====================================================================================
-- Müşterinin form örneğinde "Sıra:" alanı var (OQ-29, karar 21 Kasım 2026): o gün şirketin
-- düzenlediği irsaliyelerin kaçıncısı olduğu. Kurallar:
--   * Sayım ŞİRKET GENELİNDE ve GÜN başına (issue_date = İstanbul takvim günü); koçandan bağımsızdır.
--   * İptal edilen (bozulan) irsaliye de SAYILIR: o kâğıt harcandı, boşluk görünmesin.
--   * BOŞLUKSUZ ve ÇİFTSİZ: sayaç, irsaliye numarası gibi çağıranın transaction'ında artar; iş geri
--     alınırsa sıra da geri alınır (sp_next_daily_sequence).
--   * DEĞİŞMEZ: belgenin parçasıdır; değişmezlik trigger'ına eklenir (D18).
-- Mevcut irsaliyeler (varsa) düzenlenme sırasına göre geriye dönük numaralanır.

ALTER TABLE dbo.transport_notes ADD daily_sequence INT NULL;
GO

CREATE TABLE dbo.note_daily_counters (
    tenant_id   BIGINT  NOT NULL,
    issue_date  DATE    NOT NULL,                 -- İstanbul takvim günü
    next_value  INT     NOT NULL CONSTRAINT DF_note_daily_counters_next DEFAULT 1,  -- SIRADAKİ verilecek sıra
    CONSTRAINT PK_note_daily_counters PRIMARY KEY (tenant_id, issue_date),
    CONSTRAINT FK_note_daily_counters_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id),
    CONSTRAINT CK_note_daily_counters_next CHECK (next_value >= 1)
);
GO

-- Geriye dönük numaralama (tetikleyici henüz korumadığı için güncelleme serbest).
WITH ranked AS (
    SELECT id,
           ROW_NUMBER() OVER (PARTITION BY tenant_id, issue_date ORDER BY issued_at, id) AS rn
      FROM dbo.transport_notes
)
UPDATE n SET daily_sequence = ranked.rn
  FROM dbo.transport_notes AS n
  JOIN ranked ON ranked.id = n.id;
GO

INSERT INTO dbo.note_daily_counters (tenant_id, issue_date, next_value)
SELECT tenant_id, issue_date, MAX(daily_sequence) + 1
  FROM dbo.transport_notes
 GROUP BY tenant_id, issue_date;
GO

ALTER TABLE dbo.transport_notes ALTER COLUMN daily_sequence INT NOT NULL;
GO

ALTER TABLE dbo.transport_notes ADD CONSTRAINT CK_notes_daily_sequence CHECK (daily_sequence > 0);
GO

-- Aynı şirkette aynı günde aynı sıra iki belgeye verilemez (iptal edilenler dahil).
CREATE UNIQUE INDEX UX_transport_notes_daily_sequence
    ON dbo.transport_notes (tenant_id, issue_date, daily_sequence);
GO

CREATE OR ALTER PROCEDURE dbo.sp_next_daily_sequence
    @tenant_id   BIGINT,
    @issue_date  DATE,
    @value       INT OUTPUT      -- verilen sıra buraya yazılır
AS
BEGIN
    SET NOCOUNT ON;
    -- Dışarıda transaction yoksa sıra kalıcı harcanır ve rollback ile geri alınamaz; reddet.
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_next_daily_sequence must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    -- Sayacı bir artırır, ESKİ değeri (şimdi verilen sırayı) yazar. UPDLOCK + HOLDLOCK: aynı gün
    -- için ikinci istek ilkinin bitmesini bekler; satır yoksa aralık da kilitlenir (çift ekleme olmaz).
    UPDATE dbo.note_daily_counters WITH (UPDLOCK, HOLDLOCK)
       SET next_value = next_value + 1
    OUTPUT deleted.next_value INTO @out(n)
     WHERE tenant_id = @tenant_id AND issue_date = @issue_date;

    IF NOT EXISTS (SELECT 1 FROM @out)
    BEGIN
        INSERT INTO dbo.note_daily_counters (tenant_id, issue_date, next_value)
        VALUES (@tenant_id, @issue_date, 2);
        SET @value = 1;
    END
    ELSE
        SELECT @value = n FROM @out;
END
GO

-- Değişmezlik trigger'ı: 013'teki liste + daily_sequence (D18: yeni belge kolonu korumasız kalmasın).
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
                   i.document_number, i.issue_date, i.daily_sequence,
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
                   d.document_number, d.issue_date, d.daily_sequence,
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
        THROW 50010, 'IMMUTABLE_NOTE: number, series, issue_date, daily_sequence, job_id and ss_* columns cannot change', 1;
END
GO
