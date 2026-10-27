-- =====================================================================================
-- 010_audit_log.sql : DEĞİŞMEZ DENETİM İZİ ("kim, ne zaman, neyi, eski -> yeni değer")
-- =====================================================================================
-- `created_by` yalnızca "kim OLUŞTURDU" sorusunu yanıtlar. Bu tablo "kim DEĞİŞTİRDİ, kim İPTAL
-- ETTİ, kim kimi davet etti, kim giriş yaptı / başarısız oldu" sorularını yanıtlar.
--
-- Tasarım kararları:
--   * Yalnızca EKLENİR. UPDATE/DELETE trigger ile reddedilir (004'teki desen) ve uygulama
--     hesabına (app_runtime) ayrıca DENY verilir: çift koruma. SINIR: veritabanı sahibi (sa)
--     trigger'ı kapatabilir. Bu iz uygulama içi hesap verebilirliktir, hukuki delil değildir.
--   * actor_email / actor_name ANLIK KOPYADIR: kişi işten ayrılsa ya da e-postası değişse de
--     kayıt "o gün kim yaptı" sorusunu kendi başına yanıtlar.
--   * actor_user_id boş olabilir (sistem işlemi, betik). Başarısız girişte bilinen kullanıcı
--     varsa dolar; bilinmeyen e-posta bu tabloya yazılmaz (tenant'ı belli değil).
--   * changes: yalnızca DEĞİŞEN alanlar, JSON {"alan": {"old": ..., "new": ...}}. Parola özeti,
--     token ve kod gibi gizli alanlar uygulama tarafında süzülür ve buraya HİÇ girmez.
--
-- Zaman damgası UTC'dir (ADR-13).

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE TABLE dbo.audit_log (
    id             BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id      BIGINT         NOT NULL,
    occurred_at    DATETIME2(0)   NOT NULL CONSTRAINT DF_audit_log_at DEFAULT SYSUTCDATETIME(),
    actor_user_id  BIGINT         NULL,                      -- işlemi yapan kullanıcı (sistemse boş)
    actor_email    NVARCHAR(254)  NULL,                      -- o andaki e-posta (anlık kopya)
    actor_name     NVARCHAR(150)  NULL,                      -- o andaki ad (anlık kopya)
    action         NVARCHAR(50)   NOT NULL,                  -- örn. USER_INVITED, LOGIN_FAILED
    entity_type    NVARCHAR(50)   NOT NULL,                  -- örn. user, session
    entity_id      BIGINT         NULL,
    changes        NVARCHAR(MAX)  NULL,                      -- JSON: değişen alanlar (eski -> yeni)
    request_id     NVARCHAR(64)   NULL,                      -- API zarfındaki meta.request_id
    ip             NVARCHAR(45)   NULL,
    CONSTRAINT PK_audit_log PRIMARY KEY (id),
    CONSTRAINT CK_audit_log_changes CHECK (changes IS NULL OR ISJSON(changes) = 1)
);
GO

ALTER TABLE dbo.audit_log
    ADD CONSTRAINT FK_audit_log_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
-- Aktör, kayıtla AYNI şirketin kullanıcısı olmak zorundadır (ADR-05: bileşik FK).
ALTER TABLE dbo.audit_log
    ADD CONSTRAINT FK_audit_log_actor FOREIGN KEY (tenant_id, actor_user_id) REFERENCES dbo.users (tenant_id, id);
GO

-- Sorgular: zaman çizelgesi, "bu kayda ne oldu", "bu kişi ne yaptı".
CREATE INDEX IX_audit_log_time   ON dbo.audit_log (tenant_id, occurred_at);
CREATE INDEX IX_audit_log_entity ON dbo.audit_log (tenant_id, entity_type, entity_id);
CREATE INDEX IX_audit_log_actor  ON dbo.audit_log (tenant_id, actor_user_id, occurred_at);
GO

CREATE OR ALTER TRIGGER dbo.TR_audit_log_append_only
ON dbo.audit_log
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50040, 'APPEND_ONLY: audit_log rows cannot be updated or deleted', 1;
END
GO

-- Uygulama hesabı (008) şema düzeyinde UPDATE alabildiği için bu tabloda açıkça yasaklanır.
-- (DELETE zaten verilmemiştir; DENY niyeti açıkça belgeler ve ileride gelecek bir GRANT'ı ezer.)
DENY UPDATE, DELETE ON OBJECT::dbo.audit_log TO app_runtime;
GO
