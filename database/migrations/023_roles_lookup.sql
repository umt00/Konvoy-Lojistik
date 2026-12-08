-- =====================================================================================
-- 023_roles_lookup.sql : KULLANICI ROLLERİ REFERANS TABLOSU
-- =====================================================================================
-- users.role şimdiye dek bir CHECK listesiyle (011) korunuyordu. Rolün adı ve açıklaması da
-- bir veri olduğundan rol kümesi kendi tablosuna taşınır; users.role bu tabloya FK ile bağlanır.
--   * Doğal anahtar: rol kodu (ADMIN, ...). users.role değerleri değişmez, uygulama etkilenmez.
--   * Yetkiler (hangi rol ne yapabilir) uygulamada kalır (backend/app/core/permissions.py):
--     yetki bir davranıştır, test edilen kodda durur. Tablo yalnızca rol KÜMESİNİ tanımlar.
--   * Şirketten bağımsızdır (tenant_id yok), tüm şirketler aynı rolleri kullanır; RLS dışında.
--   * Uygulama tabloyu yalnızca okur. Yeni rol bir migration ile eklenir (Role enum'u ile birlikte).

CREATE TABLE dbo.roles (
    code        NVARCHAR(20)  NOT NULL,
    name_tr     NVARCHAR(50)  NOT NULL,
    description NVARCHAR(200) NOT NULL,
    sort_order  TINYINT       NOT NULL,
    CONSTRAINT PK_roles PRIMARY KEY (code),
    CONSTRAINT UQ_roles_name_tr UNIQUE (name_tr)
);
GO

INSERT INTO dbo.roles (code, name_tr, description, sort_order) VALUES
    (N'ADMIN',      N'Yönetici',             N'Her işlemi yapar; kullanıcıları ve şirket ayarlarını yönetir.', 1),
    (N'OPERATOR',   N'Operatör',             N'Kartları, seferleri ve irsaliyeleri yönetir; fatura taslağı hazırlar.', 2),
    (N'FINANCE',    N'Finans',               N'Faturaları, cari hesabı ve masrafları yönetir.', 3),
    (N'DISPATCHER', N'İrsaliye hazırlayıcı', N'Sefer ve irsaliye girer, yazdırır; fatura ve kullanıcı işlemi yapmaz.', 4),
    (N'VIEWER',     N'İzleyici',             N'Her şeyi görür, hiçbir şeyi değiştiremez.', 5);
GO

-- Tek doğruluk kaynağı FK'dir: eski CHECK listesi kaldırılır.
ALTER TABLE dbo.users DROP CONSTRAINT CK_users_role;
GO
ALTER TABLE dbo.users
    ADD CONSTRAINT FK_users_role FOREIGN KEY (role) REFERENCES dbo.roles (code);
GO

-- Uygulama rol kümesini değiştiremez (008'deki şema GRANT'ının önüne geçer).
DENY INSERT, UPDATE, DELETE ON OBJECT::dbo.roles TO app_runtime;
GO
