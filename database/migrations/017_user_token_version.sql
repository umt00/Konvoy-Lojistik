-- =====================================================================================
-- 017_user_token_version.sql : OTURUM İPTALİ İÇİN "KART SÜRÜMÜ" (SES-03)
-- =====================================================================================
-- Erişim token'ı kullanıcının o anki `token_version` değerini taşır (`ver` claim'i). Her istekte
-- token'daki değer veritabanındakiyle karşılaştırılır; eşleşmezse token geçersizdir (401).
-- Değer şu olaylarda BİR artar ve o kullanıcının TÜM açık oturumları düşer:
--   * çıkış (POST /auth/logout: tüm cihazlardan çıkış),
--   * parola değişimi / sıfırlama, rol değişimi, pasife alma ve yeniden aktifleştirme,
--   * olay müdahalesi (scripts/revoke_sessions.py).
-- Artış SQL içinde yapılır (token_version = token_version + 1): eşzamanlı iki olayda artış
-- kaybolmaz (CON-02). Değer yalnız artar; CHECK negatif değeri reddeder.

ALTER TABLE dbo.users ADD token_version INT NOT NULL
    CONSTRAINT DF_users_token_version DEFAULT 0;
GO

ALTER TABLE dbo.users ADD CONSTRAINT CK_users_token_version CHECK (token_version >= 0);
GO
