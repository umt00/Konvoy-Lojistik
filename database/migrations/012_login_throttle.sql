-- =====================================================================================
-- 012_login_throttle.sql : PAROLA DENEME SINIRI (kaba kuvvet koruması, OQ-21)
-- =====================================================================================
-- Giriş ekranında yanlış parola denemelerini sayar; eşik aşılınca o e-posta (ve o IP) bir süre
-- kilitlenir. Kilitliyken DOĞRU parola da kabul edilmez.
--
-- Tasarım kararları:
--   * Tablo tenant'sızdır ve kullanıcıya bağlı DEĞİLDİR: giriş anında şirket henüz bilinmez ve
--     KAYITLI OLMAYAN e-postalar da aynı sayaca girer. Böylece "bu e-posta kayıtlı mı?" sorusu
--     kilit davranışından anlaşılamaz (hesap sayımı/enumeration yok).
--   * Anahtar ham e-posta/IP değil, HMAC özetidir (key_hash): veritabanı sızsa bile kimin
--     denendiği okunamaz. Anahtarlar "email:<adres>" ve "ip:<adres>" biçiminde özetlenir.
--   * Sayaç pencere (window_started_at) içinde artar; pencere dolunca sıfırlanır. Eşik aşılınca
--     locked_until dolar. Doğru parola e-posta sayacını sıfırlar; parola sıfırlama kilidi kaldırır.
--   * Eski satırlar uygulama tarafından temizlenir (DELETE yetkisi aşağıda verilir).
--
-- Zaman damgaları UTC'dir (ADR-13) ve uygulama tarafından verilir.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE TABLE dbo.login_throttle (
    key_hash           CHAR(64)      NOT NULL,            -- HMAC-SHA256, onaltılık 64 karakter
    failures           INT           NOT NULL,            -- penceredeki başarısız deneme sayısı
    window_started_at  DATETIME2(0)  NOT NULL,
    locked_until       DATETIME2(0)  NULL,                -- doluysa ve gelecekteyse kilitli
    updated_at         DATETIME2(0)  NOT NULL,
    CONSTRAINT PK_login_throttle PRIMARY KEY (key_hash),
    CONSTRAINT CK_login_throttle_hash CHECK (LEN(key_hash) = 64 AND key_hash COLLATE Latin1_General_BIN2 NOT LIKE '%[^0-9a-f]%'),
    CONSTRAINT CK_login_throttle_failures CHECK (failures >= 0)
);
GO

-- Eski satırların temizliği: "güncellenmesi en eski olanlar".
CREATE INDEX IX_login_throttle_updated ON dbo.login_throttle (updated_at);
GO

-- Uygulama hesabı (008): eski kayıtları temizlemek için bu tablodan silebilir (login_codes gibi).
GRANT DELETE ON OBJECT::dbo.login_throttle TO app_runtime;
GO
