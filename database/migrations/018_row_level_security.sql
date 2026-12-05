-- =====================================================================================
-- 018_row_level_security.sql : VERİTABANI DÜZEYİNDE ŞİRKET DUVARI (RLS, yönerge TEN-03)
-- =====================================================================================
-- Sorun: "A şirketi B'nin verisini göremez" kuralını bugün YALNIZ uygulama uygular (her sorguya
-- `WHERE tenant_id = ?` ekleyen TenantRepository). Bir sorguda filtre unutulursa veritabanı itiraz
-- etmez ve başka şirketin satırlarını döndürür.
--
-- Çözüm: SQL Server Row-Level Security. Her bağlantı, o an hangi şirket adına çalıştığını oturum
-- bağlamına (SESSION_CONTEXT) yazar; güvenlik politikası her satırı bu değerle karşılaştırır:
--   * FILTER  : SELECT / UPDATE / DELETE yalnız etiketteki şirketin satırlarını görür.
--   * BLOCK   : INSERT ve UPDATE sonrası satır etiketteki şirkete ait olmalıdır (başka şirket adına
--               satır yazılamaz, satır başka şirkete taşınamaz).
--
-- Oturum bağlamı anahtarları (uygulama: app/core/tenant_scope.py):
--   tenant_id     BIGINT   isteğin şirketi
--   konvoy_scope  'system' şirket bilinmeden yapılması MEŞRU işler (girişte e-postayla kullanıcı
--                          bulma, davet anahtarını çözme, betikler, migration'lar). Dar ve testli.
-- Etiket yoksa (ikisi de NULL) şirket tablolarından HİÇBİR satır görünmez.
--
-- Sahip hesabına (sa / db_owner) MUAFİYET YOKTUR: testler ve yerel ortam sa ile bağlanır; muafiyet
-- olsaydı kural hiç sınanmamış olurdu. Veri değiştiren migration'lar sistem kapsamını açmalıdır
-- (scripts/migrate.py bunu her bağlantıda yapar).
--
-- SINIR: Bu duvar KOD HATASINA (unutulan filtre) karşıdır. Kendi SQL'ini çalıştırabilen biri
-- (SQL injection) etiketi de değiştirebilir; ona karşı koruma parametreli sorgular ve kısıtlı
-- `app_runtime` rolüdür.
--
-- Bu migration politikayı KAPALI kurar (STATE = OFF): uygulama etiketlemeyi öğrenmeden açılırsa
-- her şey kilitlenir. Açma işi ayrı migration'dadır. Acil kapatma:
--     ALTER SECURITY POLICY security.tenant_isolation WITH (STATE = OFF);
--
-- SCHEMABINDING: politikadaki tabloların `tenant_id` kolonu (ve tenants.id) politika düşürülmeden
-- değiştirilemez. Yeni şirket tablosu eklenince politikaya da eklenmelidir;
-- `tests/integration/test_row_level_security.py` bunu denetler.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE SCHEMA security AUTHORIZATION dbo;
GO

-- Satır görünür mü? Satırın şirketi etiketle aynıysa ya da oturum sistem kapsamındaysa: evet.
-- Inline table-valued function: sorgu planına gömülür (satır başına fonksiyon çağrısı yok).
CREATE FUNCTION security.fn_tenant_access (@tenant_id BIGINT)
RETURNS TABLE
WITH SCHEMABINDING
AS
RETURN
    SELECT 1 AS allowed
    WHERE @tenant_id = CAST(SESSION_CONTEXT(N'tenant_id') AS BIGINT)
       OR CAST(SESSION_CONTEXT(N'konvoy_scope') AS NVARCHAR(16)) = N'system';
GO

CREATE SECURITY POLICY security.tenant_isolation
    ADD FILTER PREDICATE security.fn_tenant_access(id)        ON dbo.tenants,
    ADD BLOCK  PREDICATE security.fn_tenant_access(id)        ON dbo.tenants AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(id)        ON dbo.tenants AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.users,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.users AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.users AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.account_tokens,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.account_tokens AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.account_tokens AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.login_codes,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.login_codes AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.login_codes AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.audit_log,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.audit_log AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.audit_log AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.parties,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.parties AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.parties AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.vehicles,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.vehicles AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.vehicles AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.drivers,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.drivers AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.drivers AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.note_series,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.note_series AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.note_series AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.note_daily_counters,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.note_daily_counters AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.note_daily_counters AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.document_counters,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.document_counters AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.document_counters AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_jobs,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_jobs AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_jobs AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_notes,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_notes AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_notes AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_note_events,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_note_events AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.transport_note_events AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.expenses,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.expenses AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.expenses AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.ledger_entries,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.ledger_entries AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.ledger_entries AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.invoices,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.invoices AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.invoices AFTER UPDATE,

    ADD FILTER PREDICATE security.fn_tenant_access(tenant_id) ON dbo.invoice_items,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.invoice_items AFTER INSERT,
    ADD BLOCK  PREDICATE security.fn_tenant_access(tenant_id) ON dbo.invoice_items AFTER UPDATE
WITH (STATE = OFF, SCHEMABINDING = ON);
GO
