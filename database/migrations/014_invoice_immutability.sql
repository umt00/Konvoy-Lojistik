-- =====================================================================================
-- 014_invoice_immutability.sql : DÜZENLENMİŞ FATURANIN VERİTABANI DÜZEYİNDE DONDURULMASI
-- =====================================================================================
-- Sorun: `ledger_entries` ve `transport_notes` trigger ile korunuyor, ama `invoices` ve
-- `invoice_items` korunmuyordu. Hatalı bir kod ya da elle yazılmış bir UPDATE, düzenlenmiş (ISSUED)
-- bir faturanın tutarını sessizce değiştirebilir; cari borç ile fatura toplamı birbirini
-- yalanlar. Fatura, vergi belgesine dayanak olan bir kayıttır: düzeltme "iptal + yeni fatura"dır.
--
-- Çözüm (BR-INV-06/07/09, savunma derinliği; uygulama kuralları zaten aynısını yapar):
--   * CANCELLED fatura HİÇ değişmez.
--   * Durum yalnızca ileri gider: DRAFT -> ISSUED | CANCELLED, ISSUED -> CANCELLED.
--   * ISSUED faturada müşteri, numara, tarih, dönem, para birimi, oranlar ve TÜM tutarlar donuktur.
--     Değişebilenler: `external_invoice_number` (BR-INV-09) ile iptal alanları (durum, cancelled_at,
--     cancel_reason).
--   * Kalem anlık görüntüsü (`ss_*`, tutar, irsaliye, sefer) değişmez; kalem yalnızca serbest
--     bırakılabilir (`is_active` 1 -> 0). Bırakılan kalem yeniden etkinleştirilemez.
--   * Kalem yalnızca TASLAK faturaya eklenebilir.
--
-- DİKKAT (D18'e benzer): trigger YALNIZCA saydığı kolonları korur. Faturaya yeni bir finansal kolon
-- eklenirse trigger da yeni migration'da güncellenmelidir; `test_invoice_immutability.py` her
-- kolonun ya korunduğunu ya da bilinçli olarak serbest listede olduğunu doğrular.
--
-- Hata numaraları: 50011 (fatura), 50012 (fatura kalemi). Fiziksel silme bu migration'da
-- engellenmez (uygulama zaten silmez; test temizliği kullanır).
--
-- ORM notu (OQ-14): AFTER trigger'lı tablolarda `OUTPUT` (INTO'suz) kullanılamaz; ORM modellerinde
-- `implicit_returning = False` ayarlanmıştır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE OR ALTER TRIGGER dbo.TR_invoices_immutable
ON dbo.invoices
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- 1) İptal edilmiş fatura hiçbir şekilde değişmez.
    IF EXISTS (
        SELECT 1 FROM inserted AS i JOIN deleted AS d ON d.id = i.id
         WHERE d.status = 'CANCELLED'
    )
        THROW 50011, 'IMMUTABLE_INVOICE: a cancelled invoice cannot change', 1;

    -- 2) Durum yalnızca ileri gider.
    IF EXISTS (
        SELECT 1 FROM inserted AS i JOIN deleted AS d ON d.id = i.id
         WHERE d.status <> i.status
           AND NOT (   (d.status = 'DRAFT'  AND i.status IN ('ISSUED', 'CANCELLED'))
                    OR (d.status = 'ISSUED' AND i.status = 'CANCELLED'))
    )
        THROW 50011, 'IMMUTABLE_INVOICE: invalid status transition', 1;

    -- 3) Düzenlenmiş faturanın finansal ve kimlik kolonları donuktur.
    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE d.status = 'ISSUED'
           AND NOT EXISTS (
                SELECT i.tenant_id, i.customer_id, i.invoice_number, i.invoice_date,
                       i.period_start, i.period_end, i.currency,
                       i.subtotal, i.vat_rate, i.vat_amount,
                       i.withholding_rate, i.withholding_amount,
                       i.grand_total, i.payable_total,
                       i.issued_at, i.created_at, i.created_by
                INTERSECT
                SELECT d.tenant_id, d.customer_id, d.invoice_number, d.invoice_date,
                       d.period_start, d.period_end, d.currency,
                       d.subtotal, d.vat_rate, d.vat_amount,
                       d.withholding_rate, d.withholding_amount,
                       d.grand_total, d.payable_total,
                       d.issued_at, d.created_at, d.created_by
           )
    )
        THROW 50011, 'IMMUTABLE_INVOICE: an issued invoice cannot change amounts, customer, number or dates', 1;
END
GO

CREATE OR ALTER TRIGGER dbo.TR_invoice_items_immutable
ON dbo.invoice_items
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- Kalem anlık görüntüsü değişmez (yalnızca is_active değişebilir).
    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE NOT EXISTS (
                SELECT i.tenant_id, i.invoice_id, i.transport_note_id, i.job_id,
                       i.ss_description, i.ss_quantity, i.ss_unit, i.ss_unit_price, i.line_total,
                       i.created_at, i.created_by
                INTERSECT
                SELECT d.tenant_id, d.invoice_id, d.transport_note_id, d.job_id,
                       d.ss_description, d.ss_quantity, d.ss_unit, d.ss_unit_price, d.line_total,
                       d.created_at, d.created_by
           )
    )
        THROW 50012, 'IMMUTABLE_INVOICE_ITEM: item snapshot columns cannot change', 1;

    -- Serbest bırakılan kalem (is_active = 0) geri açılamaz; yeni kalem yeni faturayla gelir.
    IF EXISTS (
        SELECT 1 FROM inserted AS i JOIN deleted AS d ON d.id = i.id
         WHERE d.is_active = 0 AND i.is_active = 1
    )
        THROW 50012, 'IMMUTABLE_INVOICE_ITEM: a released item cannot be re-activated', 1;
END
GO

CREATE OR ALTER TRIGGER dbo.TR_invoice_items_draft_only
ON dbo.invoice_items
AFTER INSERT
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN dbo.invoices AS v ON v.tenant_id = i.tenant_id AND v.id = i.invoice_id
         WHERE v.status <> 'DRAFT'
    )
        THROW 50012, 'IMMUTABLE_INVOICE_ITEM: items can only be added to a draft invoice', 1;
END
GO
