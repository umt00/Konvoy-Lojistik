-- =====================================================================================
-- 009_account_tokens.sql : DAVET VE PAROLA SIFIRLAMA BAĞLANTILARI (tek kullanımlık)
-- =====================================================================================
-- İki iş için kullanılan tek kullanımlık "bağlantı anahtarı" kaydı:
--   INVITE         : Yönetici bir çalışan ekler, çalışana e-postayla bir bağlantı gider; çalışan
--                    KENDİ parolasını belirler. Yönetici hiçbir zaman başkasının parolasını bilmez.
--   PASSWORD_RESET : "Parolamı unuttum" bağlantısı.
--
-- Güvenlik kararları:
--   * Anahtarın KENDİSİ saklanmaz, yalnızca HMAC-SHA256 özeti (token_hash) saklanır. Anahtar 256
--     bit rastgeledir (tahmin edilemez); özet, veritabanı sızsa bile çalışan bağlantıların
--     kullanılmasını engeller (gizli anahtarı da bilmek gerekir).
--   * Her anahtar TEK KULLANIMLIKTIR (consumed_at) ve kısa ömürlüdür (expires_at).
--   * Bir kullanıcının aynı amaç için aynı anda yalnızca BİR aktif anahtarı olabilir; yenisi
--     istenince eskisi uygulama tarafından iptal edilir (filtreli UNIQUE aşağıda).
--   * Satırlar silinmez: gönderim sınırı (kötüye kullanım koruması) ve denetim izi için kalır.
--
-- Zaman damgaları UTC'dir (ADR-13) ve uygulama tarafından AYNI saatten verilir.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE TABLE dbo.account_tokens (
    id           BIGINT        IDENTITY(1,1) NOT NULL,
    tenant_id    BIGINT        NOT NULL,
    user_id      BIGINT        NOT NULL,                 -- bağlantının ait olduğu kullanıcı
    purpose      NVARCHAR(20)  NOT NULL,                 -- INVITE | PASSWORD_RESET
    token_hash   CHAR(64)      NOT NULL,                 -- HMAC-SHA256, onaltılık 64 karakter
    expires_at   DATETIME2(0)  NOT NULL,
    consumed_at  DATETIME2(0)  NULL,                     -- doluysa kullanıldı ya da iptal edildi
    created_at   DATETIME2(0)  NOT NULL CONSTRAINT DF_account_tokens_created DEFAULT SYSUTCDATETIME(),
    created_by   BIGINT        NULL,                     -- daveti gönderen yönetici (sıfırlamada boş)
    CONSTRAINT PK_account_tokens PRIMARY KEY (id),
    CONSTRAINT CK_account_tokens_purpose CHECK (purpose IN ('INVITE', 'PASSWORD_RESET')),
    CONSTRAINT CK_account_tokens_hash CHECK (LEN(token_hash) = 64 AND token_hash COLLATE Latin1_General_BIN2 NOT LIKE '%[^0-9a-f]%')
);
GO

-- Şirket ve kullanıcı bağlantıları (ADR-05: bileşik FK). Anahtar, kullanıcının KENDİ şirketine bağlıdır.
ALTER TABLE dbo.account_tokens
    ADD CONSTRAINT FK_account_tokens_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.account_tokens
    ADD CONSTRAINT FK_account_tokens_user FOREIGN KEY (tenant_id, user_id) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.account_tokens
    ADD CONSTRAINT FK_account_tokens_created_by FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
GO

-- Kullanıcı + amaç başına tek aktif (tüketilmemiş) anahtar.
CREATE UNIQUE INDEX UX_account_tokens_active
    ON dbo.account_tokens (user_id, purpose) WHERE consumed_at IS NULL;

-- Bağlantıya tıklandığında anahtar yalnızca özetiyle aranır (şirket/kullanıcı henüz bilinmez).
-- Özet 256 bitlik rastgele değerden türediği için benzersizdir; indeks aramayı hızlandırır.
CREATE UNIQUE INDEX UX_account_tokens_hash
    ON dbo.account_tokens (token_hash);

-- "Son 1 saatte kaç bağlantı gönderildi?" ve "son bağlantı ne zaman?" sorguları için.
CREATE INDEX IX_account_tokens_user_created
    ON dbo.account_tokens (tenant_id, user_id, purpose, created_at);
GO

-- Uygulama rolü (008): eski kayıtların temizliği için bu tablodan silme izni (login_codes gibi).
-- Diğer yetkiler (okuma/ekleme/güncelleme) şema düzeyinde zaten verilmiştir.
GRANT DELETE ON OBJECT::dbo.account_tokens TO app_runtime;
GO
