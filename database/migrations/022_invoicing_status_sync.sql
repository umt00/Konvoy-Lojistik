-- =====================================================================================
-- 022_invoicing_status_sync.sql : SEFERİN FATURA DURUMUNU VERİTABANI GÜNCEL TUTAR
-- =====================================================================================
-- Sorun: transport_jobs.invoicing_status ("bu sefer faturalandı mı?") türetilmiş bir bilgidir.
-- Gerçek cevap fatura tablolarındadır: seferin, KESİLMİŞ (ISSUED) bir faturada AKTİF bir kalemi
-- var mı? Bu kolonu şimdiye kadar yalnızca servis güncelliyordu. Servisi atlayan bir yol (yeni bir
-- özellikte unutulan satır, elle çalıştırılan SQL) fatura tarafını değiştirip seferi eski
-- durumda bırakabilirdi. Sonuç: sefer "faturalandı" görünür, "faturaya hazır" listesine hiç
-- düşmez ve hiç faturalanmaz (sessiz gelir kaybı).
--
-- Çözüm: Tek yazar veritabanıdır. invoice_items ya da invoices değişince, etkilenen seferlerin
-- invoicing_status değeri gerçek kaynaktan yeniden hesaplanır. Servis bu kolona artık yazmaz
-- (iki yazar olsaydı, SQLAlchemy'nin row_version kilidi birbirinin değişikliğini çakışma sayardı).
--
-- Değer yalnızca gerçekten değiştiğinde yazılır: aksi hâlde row_version gereksiz yere artar ve
-- o seferi düzenleyen kullanıcı boş yere "eşzamanlı değişiklik" hatası alırdı.
--
-- Kapsam dışı (bilerek): transport_jobs.invoicing_status kolonunun DOĞRUDAN elle güncellenmesi.
-- Bunu scripts/check_derived_drift.py gece raporu yakalar. Testler durum hazırlamak için bu
-- kolonu doğrudan yazar; kolona kilit koymak onları gereksiz yere kırardı.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- Tek doğru tanım: sefer INVOICED <=> kesilmiş bir faturada aktif kalemi var.
-- Satır içi (inline) tablo fonksiyonu: trigger'larda CROSS APPLY ile, plan içine gömülür.
CREATE OR ALTER FUNCTION dbo.fn_job_invoicing_status (@job_id BIGINT)
RETURNS TABLE
AS
RETURN
    SELECT CASE WHEN EXISTS (
                SELECT 1
                  FROM dbo.invoice_items AS ii
                  JOIN dbo.invoices AS i ON i.id = ii.invoice_id
                 WHERE ii.job_id = @job_id AND ii.is_active = 1 AND i.status = N'ISSUED')
           THEN N'INVOICED' ELSE N'UNBILLED' END AS invoicing_status;
GO

-- Fatura kalemi eklendi, pasife alındı ya da silindi (test temizliği): etkilenen seferler.
CREATE OR ALTER TRIGGER dbo.TR_invoice_items_sync_invoicing_status
ON dbo.invoice_items
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    WITH affected AS (
        SELECT job_id FROM inserted
        UNION
        SELECT job_id FROM deleted
    )
    UPDATE j
       SET invoicing_status = s.invoicing_status,
           updated_at = SYSUTCDATETIME()
      FROM dbo.transport_jobs AS j
      JOIN affected AS a ON a.job_id = j.id
     CROSS APPLY dbo.fn_job_invoicing_status(j.id) AS s
     WHERE j.invoicing_status <> s.invoicing_status;
END
GO

-- Fatura durumu değişti (DRAFT -> ISSUED, ISSUED -> CANCELLED): o faturanın kalemlerindeki seferler.
CREATE OR ALTER TRIGGER dbo.TR_invoices_sync_invoicing_status
ON dbo.invoices
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(status) RETURN;
    WITH affected AS (
        SELECT DISTINCT ii.job_id
          FROM inserted AS i
          JOIN deleted AS d ON d.id = i.id
          JOIN dbo.invoice_items AS ii ON ii.invoice_id = i.id
         WHERE i.status <> d.status
    )
    UPDATE j
       SET invoicing_status = s.invoicing_status,
           updated_at = SYSUTCDATETIME()
      FROM dbo.transport_jobs AS j
      JOIN affected AS a ON a.job_id = j.id
     CROSS APPLY dbo.fn_job_invoicing_status(j.id) AS s
     WHERE j.invoicing_status <> s.invoicing_status;
END
GO
