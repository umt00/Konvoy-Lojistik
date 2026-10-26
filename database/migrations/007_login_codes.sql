-- =====================================================================================
-- 007_login_codes.sql : 2 ADIMLI DOĞRULAMA KODLARI (e-postaya gelen 6 haneli kod)
-- =====================================================================================
-- Giriş akışı: 1) e-posta + parola  2) e-postaya gelen kod. Bu tablo, gönderilen kodların
-- GÜVENLİ kaydıdır. (Rapor dışı özellik; karar kaydı: product/open-questions.md OQ-22.)
--
-- Güvenlik kararları:
--   * Kodun KENDİSİ saklanmaz, yalnızca HMAC-SHA256 özeti (code_hash) saklanır. 6 haneli bir kod
--     sadece bir milyon ihtimaldir; düz özet (SHA-256) saklansaydı veritabanı sızdığında saniyeler
--     içinde çözülürdü. HMAC, sunucudaki gizli anahtarla (JWT_SECRET'tan türetilir) hesaplandığı
--     için veritabanını ele geçiren biri anahtarı da bilmeden kodu bulamaz.
--   * Kod kısa ömürlüdür (expires_at) ve sınırlı denemeye sahiptir (attempts). Deneme sınırı
--     dolunca kod "yakılır" (consumed_at doldurulur); yeni kod için yeniden parola girilmelidir.
--   * Bir kullanıcının aynı anda yalnızca BİR aktif kodu olabilir (aşağıdaki filtreli UNIQUE).
--     Yeni kod istenince eskisi uygulama tarafından iptal edilir.
--
-- Satırlar silinmez; tüketilmiş/süresi dolmuş kayıtlar denetim izi ve saatlik gönderim sınırı
-- (kötüye kullanım koruması) için kalır. İleride eski kayıtları temizleyen bir bakım işi eklenebilir.
--
-- Zaman damgaları UTC'dir (ADR-13) ve uygulama tarafından AYNI saatten verilir (created_at,
-- expires_at): veritabanı saati ile uygulama saati arasındaki fark bekleme/süre hesabını bozmasın.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE TABLE dbo.login_codes (
    id           BIGINT        IDENTITY(1,1) NOT NULL,
    tenant_id    BIGINT        NOT NULL,
    user_id      BIGINT        NOT NULL,
    code_hash    CHAR(64)      NOT NULL,                 -- HMAC-SHA256, onaltılık (hex) 64 karakter
    expires_at   DATETIME2(0)  NOT NULL,                 -- bu andan sonra kod geçersiz
    attempts     INT           NOT NULL CONSTRAINT DF_login_codes_attempts DEFAULT 0,  -- yanlış deneme sayısı
    consumed_at  DATETIME2(0)  NULL,                     -- doluysa kod artık kullanılamaz (doğrulandı, iptal edildi ya da yakıldı)
    created_at   DATETIME2(0)  NOT NULL CONSTRAINT DF_login_codes_created DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_login_codes PRIMARY KEY (id),
    CONSTRAINT CK_login_codes_attempts CHECK (attempts >= 0),
    -- Özet 64 karakterlik onaltılık metin olmalı (yanlışlıkla düz kod yazılmasını engeller).
    CONSTRAINT CK_login_codes_hash CHECK (LEN(code_hash) = 64 AND code_hash COLLATE Latin1_General_BIN2 NOT LIKE '%[^0-9a-f]%')
);
GO

-- Şirket bağlantısı ve kullanıcı bağlantısı (ADR-05: bileşik FK). Kod, kullanıcının KENDİ
-- şirketindeki kullanıcıya bağlanmak zorundadır.
ALTER TABLE dbo.login_codes
    ADD CONSTRAINT FK_login_codes_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.login_codes
    ADD CONSTRAINT FK_login_codes_user FOREIGN KEY (tenant_id, user_id) REFERENCES dbo.users (tenant_id, id);
GO

-- Bir kullanıcının aynı anda yalnızca BİR aktif (tüketilmemiş) kodu olabilir. Filtreli indeks,
-- tüketilmiş eski kodları dışarıda bırakır; böylece geçmiş kodlar sınırsız birikebilir.
CREATE UNIQUE INDEX UX_login_codes_active_user
    ON dbo.login_codes (user_id) WHERE consumed_at IS NULL;

-- "Son 1 saatte kaç kod gönderildi?" ve "son kod ne zaman gönderildi?" sorguları için.
CREATE INDEX IX_login_codes_user_created
    ON dbo.login_codes (tenant_id, user_id, created_at);
GO
