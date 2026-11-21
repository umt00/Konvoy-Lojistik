-- =====================================================================================
-- 015_tenant_limits.sql : ŞİRKET BAZINDA PAKET SINIRLARI
-- =====================================================================================
-- Sözleşmede konuşulan sınırlar firma kaydında tutulur; yönetici bunları DEĞİŞTİREMEZ
-- (yalnızca biz, komut satırından: scripts/set_tenant_limits.py).
--   max_users   : aynı anda en çok kaç "koltuk" (aktif kullanıcı + daveti bekleyen). NULL = sınırsız.
--   max_admins  : bunların en çoğu kaç tanesi ADMIN olabilir. NULL = sınırsız.
--   ai_enabled  : bu firmada metinden taslak (yapay zekâ) açık mı. Sunucu düğmesi (AI_ENABLED)
--                 kapalıysa firma ayarı ne olursa olsun kapalıdır.
-- Mevcut firmalar sınırsız ve AI açık başlar (davranış değişmez).

ALTER TABLE dbo.tenants ADD
    max_users   INT NULL,
    max_admins  INT NULL,
    ai_enabled  BIT NOT NULL CONSTRAINT DF_tenants_ai_enabled DEFAULT 1;
GO

-- Yeni kolonlara başvuran kısıtlar, kolonların eklendiği batch'ten SONRA gelmelidir.
ALTER TABLE dbo.tenants ADD CONSTRAINT CK_tenants_limits CHECK (
    (max_users  IS NULL OR max_users  >= 1)
    AND (max_admins IS NULL OR max_admins >= 1)
    AND (max_users IS NULL OR max_admins IS NULL OR max_admins <= max_users)
);
GO
