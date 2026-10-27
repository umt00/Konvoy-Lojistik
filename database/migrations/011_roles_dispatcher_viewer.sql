-- =====================================================================================
-- 011_roles_dispatcher_viewer.sql : İKİ YENİ ROL (DISPATCHER, VIEWER)
-- =====================================================================================
-- Müşteriler farklı ekip yapısı ister. Yetkiler uygulamada izin listesi olarak tanımlıdır
-- (backend/app/core/permissions.py); veritabanı yalnızca geçerli rol kodlarını denetler.
--   DISPATCHER : irsaliye hazırlayıcı. Sefer/irsaliye girer ve yazdırır; fatura, kullanıcı yok.
--   VIEWER     : izleyici. Her şeyi görür, hiçbir şeyi değiştiremez.
-- 001'deki CHECK uygulanmış bir migration'dır, o dosyaya dokunulmaz: kısıt burada yeniden kurulur.

ALTER TABLE dbo.users DROP CONSTRAINT CK_users_role;
GO
ALTER TABLE dbo.users
    ADD CONSTRAINT CK_users_role CHECK (role IN ('ADMIN', 'OPERATOR', 'FINANCE', 'DISPATCHER', 'VIEWER'));
GO
