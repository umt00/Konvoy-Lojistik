-- =====================================================================================
-- 006_invoice_item_job_consistency.sql : FATURA KALEMİ <-> SEFER TUTARLILIĞI
-- =====================================================================================
-- Sorun: invoice_items tablosunda hem transport_note_id (irsaliye) hem job_id (sefer) var.
-- Irsaliye zaten tek bir sefere aittir, yani job_id bilgisi tekrardır. Rapor bunu "kolay
-- sorgu için" bilerek tutar (bölüm 5.4): fatura kaleminden sefere irsaliye tablosuna uğramadan
-- ulaşılır. Ama tekrar edilen bilgi birbirini yalanlayabilir: bir kalemde irsaliye A seferinin,
-- job_id ise B seferinin olabilir ve hiçbir kural bunu yakalamaz.
--
-- Çözüm: Kalem, (irsaliye, sefer) İKİLİSİNİ irsaliye tablosundaki gerçek ikiliyle eşleştirmek
-- zorundadır. Veritabanı artık "bu irsaliye bu seferin değil" diyen kalemi reddeder.
--
-- Bu kopyanın zamanla bozulmaması için: transport_notes.job_id kolonu değiştirilemez
-- (004'teki TR_transport_notes_immutable). Yani irsaliyenin seferi sonradan farklılaşamaz.
--
-- Bu bir ek korumadır; mevcut bağlantılar (FK_invoice_items_note, FK_invoice_items_job) aynen kalır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- Bileşik FK'nin başvurabilmesi için hedef tabloda bu kolon üçlüsü benzersiz olmalıdır.
-- (id zaten tek başına benzersiz olduğu için bu kısıt hiçbir veriyi reddetmez; yalnızca
-- "FK'nin hedefi olabilme" şartını sağlar.)
ALTER TABLE dbo.transport_notes
    ADD CONSTRAINT UQ_transport_notes_tenant_id_job UNIQUE (tenant_id, id, job_id);
GO

ALTER TABLE dbo.invoice_items
    ADD CONSTRAINT FK_invoice_items_note_job
    FOREIGN KEY (tenant_id, transport_note_id, job_id)
    REFERENCES dbo.transport_notes (tenant_id, id, job_id);
GO
