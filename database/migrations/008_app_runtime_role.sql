-- =====================================================================================
-- 008_app_runtime_role.sql : UYGULAMANIN KISITLI VERİTABANI ROLÜ (app_runtime)
-- =====================================================================================
-- Sorun: Uygulama şimdiye kadar veritabanına `sa` (her şeye yetkili hesap) ile bağlanıyordu.
-- Uygulamada bir açık çıkarsa saldırgan tabloları silebilir, şemayı değiştirebilir, başka
-- veritabanlarına dokunabilirdi. Ortak (paylaşımlı) ortamda bu kabul edilemez.
--
-- Çözüm: Uygulama için ayrı bir hesap kullanılır ve o hesap yalnızca bu rolün üyesidir.
-- Rol, uygulamanın GÜNLÜK İŞİ için gereken en az yetkiyi verir:
--   * Okuma, ekleme, güncelleme ve prosedür çalıştırma: `dbo` şemasındaki her nesnede.
--     (Şema düzeyinde verildiği için ileride eklenecek tablolar da otomatik kapsanır.)
--   * Silme (DELETE): yalnızca `login_codes`. İş tablolarında fiziksel silme zaten yoktur
--     (kayıtlar 5 yıl saklanır, VUK 253); iptal/ters kayıt kullanılır.
--   * Şema değiştirme (CREATE/ALTER/DROP), TRUNCATE, başka veritabanları: YOK.
--   * `schema_migrations` tablosuna yazma: YOK. Uygulama migration kaydını bozamaz.
--
-- Bu dosya GİZLİ BİLGİ İÇERMEZ. Rolü oluşturur ama bir giriş hesabı (login) oluşturmaz,
-- çünkü giriş hesabının parolası gerekir ve parola repoya yazılmaz. Hesap, `scripts/create_db_user.py`
-- ile (parola ortam değişkeninden okunarak) oluşturulur ve bu role eklenir.
--
-- Not: Migration'ları çalıştıran hesap (sahip hesabı) bu rolün DIŞINDADIR ve şemayı değiştirebilir.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- Rol zaten varsa (yeniden çalıştırma / geri yükleme sonrası) hata vermesin.
IF DATABASE_PRINCIPAL_ID(N'app_runtime') IS NULL
    CREATE ROLE app_runtime;
GO

-- dbo şemasındaki TÜM tablolarda okuma/ekleme/güncelleme, tüm prosedürlerde çalıştırma.
GRANT SELECT, INSERT, UPDATE, EXECUTE ON SCHEMA::dbo TO app_runtime;
GO

-- Migration defterini uygulama değiştiremez (yalnızca okuyabilir). DENY, yukarıdaki GRANT'ın
-- önüne geçer.
DENY INSERT, UPDATE, DELETE ON OBJECT::dbo.schema_migrations TO app_runtime;
GO

-- Süresi dolmuş doğrulama kodlarının temizliği için tek istisna: bu tablodan silme.
GRANT DELETE ON OBJECT::dbo.login_codes TO app_runtime;
GO
