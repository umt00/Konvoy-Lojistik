-- =====================================================================================
-- 021_integrity_gaps.sql : ÜÇ TUTARLILIK AÇIĞINI VERİTABANINDA KAPAT
-- =====================================================================================
-- Şema incelemesinde (Aralık 2026) üç kural yalnızca uygulama katmanında korunuyordu.
-- Uygulamada bir hata olursa veritabanı yanlış veriyi kabul ederdi. Bu dosya üçünü de
-- veritabanına taşır. Yöntem 006 ile aynıdır: tekrar tutulan bilgi, kaynağındaki gerçek
-- değerle bileşik FK üzerinden eşleşmek zorundadır.
--
-- 1) transport_notes.series_code  <->  note_series.series_code
--    İrsaliye, seri harfinin kopyasını taşır (benzersiz numara anahtarı için gerekli:
--    UQ_transport_notes_number = tenant + series_code + sequence_number). Ama FK yalnızca
--    series_id üzerindeydi; A koçanından alınan numara "B" serisi diye yazılabilirdi.
--    Artık (tenant_id, series_id, series_code) üçlüsü koçandaki gerçek üçlüyle eşleşmeli.
--    Yan etki (istenen): irsaliyesi olan bir koçanın seri harfi artık değiştirilemez.
--
-- 2) ledger_entries.party_id  <->  invoices.customer_id
--    Faturaya bağlı bir cari satırı (INVOICE borcu, ona ait REVERSAL, faturaya işaret eden
--    PAYMENT) faturanın müşterisinden başka bir firmanın carisine yazılabilirdi. Servis bunu
--    PAYMENT için kontrol ediyordu (customer_mismatch); veritabanı hiçbirini kontrol etmiyordu.
--    invoice_id boşsa (OPENING, bağımsız PAYMENT) SQL Server bileşik FK'yi kontrol etmez.
--
-- 3) parties : en az bir rol
--    Müşteri, gönderen ve alıcı bayraklarının üçü de 0 olan firma hiçbir yerde kullanılamaz.
--    Servis artık bunu PARTY_ROLE_REQUIRED kuralıyla 422 olarak reddeder; CHECK son savunmadır.
--
-- Mevcut veri: kısıtlar WITH CHECK (varsayılan) eklenir, yani eski satırlar da denetlenir ve
-- kısıt "trusted" olur. Aykırı satır varsa migration hata verip durur; sessizce veri değiştirmez.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- ---- 1) irsaliye seri kodu --------------------------------------------------------
-- FK hedefi olabilmek için üçlü benzersiz olmalı (id zaten benzersiz; veri reddedilmez).
ALTER TABLE dbo.note_series
    ADD CONSTRAINT UQ_note_series_tenant_id_code UNIQUE (tenant_id, id, series_code);
GO
ALTER TABLE dbo.transport_notes
    ADD CONSTRAINT FK_transport_notes_series_code
    FOREIGN KEY (tenant_id, series_id, series_code)
    REFERENCES dbo.note_series (tenant_id, id, series_code);
GO

-- ---- 2) cari satırın firması = faturanın müşterisi ---------------------------------
ALTER TABLE dbo.invoices
    ADD CONSTRAINT UQ_invoices_tenant_id_customer UNIQUE (tenant_id, id, customer_id);
GO
ALTER TABLE dbo.ledger_entries
    ADD CONSTRAINT FK_ledger_entries_invoice_party
    FOREIGN KEY (tenant_id, invoice_id, party_id)
    REFERENCES dbo.invoices (tenant_id, id, customer_id);
GO

-- ---- 3) firmanın en az bir rolü olmalı ---------------------------------------------
ALTER TABLE dbo.parties
    ADD CONSTRAINT CK_parties_role CHECK (is_customer = 1 OR is_shipper = 1 OR is_receiver = 1);
GO
