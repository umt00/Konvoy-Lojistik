-- =====================================================================================
-- 019_enable_row_level_security.sql : ŞİRKET DUVARINI (RLS) AÇAR (yönerge TEN-03)
-- =====================================================================================
-- 018 politikayı KAPALI kurmuştu. Uygulama artık her transaction'da şirket etiketini yazıyor
-- (app/core/tenant_scope.py) ve şirket bilinmeden yapılan meşru işler (giriş araması, davet/
-- sıfırlama bağlantısı, betikler, migration'lar) sistem kapsamını açıkça açıyor.
--
-- Bundan sonra:
--   * Etiketsiz bir bağlantı şirket tablolarında HİÇBİR satır görmez ve yazamaz.
--   * Uygulama bir sorguda `tenant_id` filtresini unutsa bile veritabanı yalnız etiketteki şirketin
--     satırlarını döndürür; başka şirket adına satır yazılamaz.
--   * Elle sorgu (SSMS, sqlcmd) yapan yönetici önce kapsam açmalıdır:
--         EXEC sys.sp_set_session_context N'konvoy_scope', N'system';
--     ya da yalnız bir şirket için:
--         EXEC sys.sp_set_session_context N'tenant_id', 7;
--
-- ACİL KAPATMA (olay müdahale planı §9): uygulama beklenmedik biçimde boş sonuç görürse
--     ALTER SECURITY POLICY security.tenant_isolation WITH (STATE = OFF);
-- Kapatmak ikinci duvarı kaldırır, uygulamanın kendi filtresi çalışmaya devam eder. Sorun
-- giderilince yeniden açılır (STATE = ON).

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

ALTER SECURITY POLICY security.tenant_isolation WITH (STATE = ON);
GO
