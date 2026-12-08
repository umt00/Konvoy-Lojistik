-- OTOMATİK ÜRETİLDİ (backend/scripts/build_sql_bundle.py). ELLE DEĞİŞTİRME.
-- Konvoy şeması: migration 001..N sırayla. SQL Server 2019+ (T-SQL).
-- Veritabanı collation: Turkish_100_CI_AS; READ_COMMITTED_SNAPSHOT ON önerilir.

IF OBJECT_ID(N'dbo.schema_migrations', N'U') IS NULL
    CREATE TABLE dbo.schema_migrations (
        version     INT            NOT NULL CONSTRAINT PK_schema_migrations PRIMARY KEY,
        name        NVARCHAR(200)  NOT NULL,
        checksum    CHAR(64)       NOT NULL,
        applied_at  DATETIME2(0)   NOT NULL
                    CONSTRAINT DF_schema_migrations_at DEFAULT SYSUTCDATETIME()
    );
GO

-- ===== 001_init.sql =====
-- =====================================================================================
-- 001_init.sql : TABLOLAR
-- =====================================================================================
-- Bu dosya 13 iş tablosunu oluşturur: kolonlar, birincil anahtarlar, varsayılan değerler,
-- UNIQUE (tenant_id, id) kısıtları ve CHECK kısıtları.
--
-- Tablolar arası bağlantılar (yabancı anahtarlar) ve indeksler bilerek BURADA DEĞİL,
-- 002_constraints.sql dosyasındadır. Sebep: tablolar birbirine başvurur (ör. users <-> tenants);
-- önce hepsini kurup sonra bağlamak sıra sorununu ortadan kaldırır.
--
-- Kaynak: docs/PROJECT_SOURCE.md bölüm 5.4 ve ADR-13 (tipler, saat, para standartları).
--
-- KURAL: Bu dosya uygulandıktan sonra DÜZENLENMEZ (AGENTS.md). Değişiklik gerekirse yeni
-- numaralı bir dosya eklenir. migrate.py, değişmiş dosyayı checksum ile fark edip durur.
--
-- Ortak kolonlar (neredeyse her tabloda):
--   id          BIGINT IDENTITY : otomatik artan kayıt numarası
--   tenant_id   hangi nakliye şirketine (kiracıya) ait olduğu (ADR-05, multi-tenancy)
--   created_at  UTC zaman damgası (SYSUTCDATETIME), ADR-13: saatler UTC tutulur
--   created_by  kaydı oluşturan kullanıcı (boş olabilir: ilk admin, sistem kayıtları)
--
-- Tip standartları (ADR-13): para DECIMAL(18,2), miktar DECIMAL(18,3), oran DECIMAL(5,4)
-- (0.2000 = %20), metinler NVARCHAR (Türkçe karakter için), para birimi şimdilik yalnızca 'TRY'.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- tenants : kiracı = bir nakliye şirketi
------------------------------------------------------------------------------
-- Sistemi kullanan her nakliye firması bir satırdır. Unvan, vergi ve adres bilgileri
-- irsaliyede "taşıyıcı" olarak basıldığı için zorunludur. Bu tablo tenant_id taşımaz,
-- çünkü kendisi tenant'tır.
CREATE TABLE dbo.tenants (
    id                        BIGINT         IDENTITY(1,1) NOT NULL,
    code                      NVARCHAR(20)   NOT NULL,        -- kısa kod, benzersiz (ör. "ACME")
    title                     NVARCHAR(200)  NOT NULL,        -- taşıyıcı unvanı, irsaliyeye basılır
    tax_office                NVARCHAR(100)  NOT NULL,
    tax_number                NVARCHAR(11)   NOT NULL,        -- VKN (10 hane) veya TCKN (11 hane)
    address                   NVARCHAR(500)  NOT NULL,
    phone                     NVARCHAR(30)   NULL,
    -- Varsayılan KDV ve tevkifat oranları. Faturaya kopyalanır; kodun içine gömülmez (BR-INV-04).
    default_vat_rate          DECIMAL(5,4)   NOT NULL CONSTRAINT DF_tenants_vat DEFAULT 0.2000,
    default_withholding_rate  DECIMAL(5,4)   NOT NULL CONSTRAINT DF_tenants_wh  DEFAULT 0.2000,  -- 2/10 tevkifat
    is_active                 BIT            NOT NULL CONSTRAINT DF_tenants_active DEFAULT 1,
    created_at                DATETIME2(0)   NOT NULL CONSTRAINT DF_tenants_created DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_tenants PRIMARY KEY (id),
    CONSTRAINT UQ_tenants_code UNIQUE (code),
    -- Vergi numarası yalnızca rakam ve 10 ya da 11 hane olmalı.
    CONSTRAINT CK_tenants_tax_number CHECK (LEN(tax_number) IN (10, 11) AND tax_number NOT LIKE '%[^0-9]%'),
    -- Oranlar 0 ile 1 arasında (0.2000 = %20).
    CONSTRAINT CK_tenants_vat CHECK (default_vat_rate BETWEEN 0 AND 1),
    CONSTRAINT CK_tenants_wh CHECK (default_withholding_rate BETWEEN 0 AND 1)
);
GO

------------------------------------------------------------------------------
-- users : sisteme giriş yapan kişiler (ADR-09)
------------------------------------------------------------------------------
-- Her kullanıcı tek bir tenant'a bağlıdır. Rol, ne yapabileceğini belirler:
--   ADMIN    her şey + kullanıcı ve koçan yönetimi
--   OPERATOR kartlar, sefer, irsaliye, baskı, gider
--   FINANCE  fatura, tahsilat, ekstre (sefer/irsaliye yalnızca okur)
-- UNIQUE (tenant_id, id): başka tabloların "bu kullanıcı AYNI tenant'tan mı" diye
-- bileşik FK ile doğrulayabilmesi için gerekir (002 dosyasına bak).
CREATE TABLE dbo.users (
    id             BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id      BIGINT         NOT NULL,
    email          NVARCHAR(254)  NOT NULL,                   -- giriş e-postayla, TÜM sistemde benzersiz
    password_hash  NVARCHAR(255)  NOT NULL,                   -- Argon2 özeti; düz şifre ASLA saklanmaz
    full_name      NVARCHAR(150)  NOT NULL,
    role           NVARCHAR(20)   NOT NULL,
    is_active      BIT            NOT NULL CONSTRAINT DF_users_active DEFAULT 1,
    last_login_at  DATETIME2(0)   NULL,
    created_at     DATETIME2(0)   NOT NULL CONSTRAINT DF_users_created DEFAULT SYSUTCDATETIME(),
    created_by     BIGINT         NULL,
    CONSTRAINT PK_users PRIMARY KEY (id),
    CONSTRAINT UQ_users_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT UQ_users_email UNIQUE (email),
    CONSTRAINT CK_users_role CHECK (role IN ('ADMIN', 'OPERATOR', 'FINANCE'))
);
GO

------------------------------------------------------------------------------
-- parties : firmalar (müşteri, gönderen, alıcı)
------------------------------------------------------------------------------
-- Aynı firma hem müşteri hem gönderen olabilir; bu yüzden tek "rol" kolonu yerine üç bayrak
-- vardır (sorgulaması kolay). Fatura muhatabı (müşteri), malı gönderen ve alan firmadan
-- farklı olabilir.
CREATE TABLE dbo.parties (
    id                    BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id             BIGINT         NOT NULL,
    name                  NVARCHAR(200)  NOT NULL,            -- unvan
    tax_office            NVARCHAR(100)  NULL,
    tax_number            NVARCHAR(11)   NULL,                -- boş olabilir; doluysa tenant içinde benzersiz (002)
    address               NVARCHAR(500)  NULL,                -- irsaliye düzenlerken gönderen/alıcı için zorunlu (serviste kontrol)
    city                  NVARCHAR(50)   NULL,
    phone                 NVARCHAR(30)   NULL,
    email                 NVARCHAR(254)  NULL,
    is_customer           BIT            NOT NULL CONSTRAINT DF_parties_customer DEFAULT 0,  -- fatura muhatabı olabilir
    is_shipper            BIT            NOT NULL CONSTRAINT DF_parties_shipper DEFAULT 0,   -- malı gönderen
    is_receiver           BIT            NOT NULL CONSTRAINT DF_parties_receiver DEFAULT 0,  -- malı teslim alan
    withholding_applies   BIT            NOT NULL CONSTRAINT DF_parties_wh DEFAULT 1,        -- KDV tevkifatı uygulanır mı (OQ-04)
    is_active             BIT            NOT NULL CONSTRAINT DF_parties_active DEFAULT 1,
    created_at            DATETIME2(0)   NOT NULL CONSTRAINT DF_parties_created DEFAULT SYSUTCDATETIME(),
    created_by            BIGINT         NULL,
    CONSTRAINT PK_parties PRIMARY KEY (id),
    CONSTRAINT UQ_parties_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT CK_parties_tax_number CHECK (tax_number IS NULL OR (LEN(tax_number) IN (10, 11) AND tax_number NOT LIKE '%[^0-9]%'))
);
GO

------------------------------------------------------------------------------
-- vehicles : araçlar (çekici / kamyon)
------------------------------------------------------------------------------
-- Plaka kuralı (BR-JOB-07): BÜYÜK harf ve rakam, boşluksuz, Türkçe karaktersiz (34ABC123).
-- CHECK'te `Latin1_General_BIN2` (ikili karşılaştırma) kullanılır; çünkü veritabanının
-- Türkçe collation'ında harf aralıkları ([A-Z]) beklenmedik karakterleri de kapsayabilir.
CREATE TABLE dbo.vehicles (
    id                     BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id              BIGINT         NOT NULL,
    plate_number           NVARCHAR(15)   NOT NULL,
    vehicle_type           NVARCHAR(20)   NOT NULL,           -- TRUCK = kamyon, TRACTOR = çekici
    ownership_type         NVARCHAR(20)   NOT NULL,           -- OWNED = öz mal, LEASED = kiralık
    default_trailer_plate  NVARCHAR(15)   NULL,               -- çekiciye genelde bağlı dorse
    is_active              BIT            NOT NULL CONSTRAINT DF_vehicles_active DEFAULT 1,
    created_at             DATETIME2(0)   NOT NULL CONSTRAINT DF_vehicles_created DEFAULT SYSUTCDATETIME(),
    created_by             BIGINT         NULL,
    CONSTRAINT PK_vehicles PRIMARY KEY (id),
    CONSTRAINT UQ_vehicles_tenant_id UNIQUE (tenant_id, id),
    -- Aynı plaka AYNI tenant'ta bir kez; farklı tenant'larda tekrar olabilir.
    CONSTRAINT UQ_vehicles_tenant_plate UNIQUE (tenant_id, plate_number),
    CONSTRAINT CK_vehicles_plate CHECK (LEN(plate_number) > 0 AND plate_number COLLATE Latin1_General_BIN2 NOT LIKE '%[^A-Z0-9]%'),
    CONSTRAINT CK_vehicles_trailer CHECK (default_trailer_plate IS NULL OR (LEN(default_trailer_plate) > 0 AND default_trailer_plate COLLATE Latin1_General_BIN2 NOT LIKE '%[^A-Z0-9]%')),
    CONSTRAINT CK_vehicles_type CHECK (vehicle_type IN ('TRUCK', 'TRACTOR')),
    CONSTRAINT CK_vehicles_ownership CHECK (ownership_type IN ('OWNED', 'LEASED'))
);
GO

------------------------------------------------------------------------------
-- drivers : şoförler
------------------------------------------------------------------------------
-- KVKK: identity_number (TC kimlik no) kişisel veridir. Listelerde maskelenir, LLM'e
-- gönderilmez, log'a yazılmaz (PROJECT_SOURCE 2.1). Bu kurallar uygulama katmanındadır.
CREATE TABLE dbo.drivers (
    id               BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id        BIGINT         NOT NULL,
    full_name        NVARCHAR(150)  NOT NULL,
    identity_number  NVARCHAR(11)   NULL,                     -- TCKN; doluysa tenant içinde benzersiz (002)
    phone            NVARCHAR(30)   NULL,
    is_active        BIT            NOT NULL CONSTRAINT DF_drivers_active DEFAULT 1,
    created_at       DATETIME2(0)   NOT NULL CONSTRAINT DF_drivers_created DEFAULT SYSUTCDATETIME(),
    created_by       BIGINT         NULL,
    CONSTRAINT PK_drivers PRIMARY KEY (id),
    CONSTRAINT UQ_drivers_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT CK_drivers_identity CHECK (identity_number IS NULL OR (LEN(identity_number) = 11 AND identity_number NOT LIKE '%[^0-9]%'))
);
GO

------------------------------------------------------------------------------
-- note_series : irsaliye numarası / koçan aralığı (ADR-03)
------------------------------------------------------------------------------
-- Matbaadan gelen önceden numaralı irsaliye defteridir. Sistem numara "uydurmaz"; bu aralıktaki
-- sıradaki numarayı verir. Örnek: seri A, 1..500, sıradaki 1. Numara almak için
-- sp_allocate_note_number prosedürü kullanılır (003 dosyası), asla elle UPDATE edilmez.
CREATE TABLE dbo.note_series (
    id            BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id     BIGINT         NOT NULL,
    series_code   NVARCHAR(10)   NOT NULL,                    -- seri harfi (ör. "A")
    start_number  INT            NOT NULL,
    end_number    INT            NOT NULL,
    next_number   INT            NOT NULL,                    -- SIRADAKİ KULLANILACAK numara
    number_width  TINYINT        NOT NULL CONSTRAINT DF_note_series_width DEFAULT 6,  -- sıfır dolgusu: 000123
    description   NVARCHAR(200)  NULL,
    is_active     BIT            NOT NULL CONSTRAINT DF_note_series_active DEFAULT 1,
    created_at    DATETIME2(0)   NOT NULL CONSTRAINT DF_note_series_created DEFAULT SYSUTCDATETIME(),
    created_by    BIGINT         NULL,
    CONSTRAINT PK_note_series PRIMARY KEY (id),
    CONSTRAINT UQ_note_series_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT UQ_note_series_range UNIQUE (tenant_id, series_code, start_number),
    CONSTRAINT CK_note_series_start CHECK (start_number > 0),
    CONSTRAINT CK_note_series_end CHECK (end_number >= start_number),
    -- next_number, end_number + 1 olabilir: bu "koçan bitti" demektir.
    CONSTRAINT CK_note_series_next CHECK (next_number >= start_number AND next_number <= end_number + 1),
    CONSTRAINT CK_note_series_width CHECK (number_width BETWEEN 1 AND 12)
);
GO

------------------------------------------------------------------------------
-- transport_jobs : seferler (değişebilen operasyon kaydı, ADR-02)
------------------------------------------------------------------------------
-- Bir yük taşıma işi. Taslakken eksik alanla kaydedilebilir (BR-JOB-01), bu yüzden birçok
-- kolon NULL olabilir. Resmi belge (irsaliye) ayrı tablodadır ve değişmez; sefer ise
-- durumuna göre değişir.
--
-- İki ayrı durum vardır:
--   execution_status : DRAFT -> DISPATCHED -> DELIVERED  (veya CANCELLED)
--   invoicing_status : UNBILLED <-> INVOICED
CREATE TABLE dbo.transport_jobs (
    id                    BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id             BIGINT         NOT NULL,
    job_number            NVARCHAR(20)   NOT NULL,            -- iç referans (S-2026-000123); irsaliye numarası DEĞİLDİR
    customer_id           BIGINT         NULL,                -- fatura muhatabı
    shipper_id            BIGINT         NULL,                -- malı gönderen
    receiver_id           BIGINT         NULL,                -- malı alan
    origin_address        NVARCHAR(500)  NULL,
    destination_address   NVARCHAR(500)  NULL,
    vehicle_id            BIGINT         NULL,
    trailer_plate         NVARCHAR(15)   NULL,                -- dorse plakası
    driver_id             BIGINT         NULL,
    cargo_description     NVARCHAR(500)  NULL,                -- malın cinsi
    actual_quantity       DECIMAL(18,3)  NULL,                -- fiilen taşınan miktar, irsaliyeye basılır
    unit                  NVARCHAR(10)   NULL,
    price_type            NVARCHAR(20)   NOT NULL CONSTRAINT DF_jobs_price_type DEFAULT 'PER_UNIT',  -- sefer başı mı, birim başı mı
    billable_quantity     DECIMAL(18,3)  NULL,                -- FATURALANACAK miktar (asgari tonaj vb.), BR-JOB-05
    unit_price            DECIMAL(18,2)  NULL,                -- PER_UNIT: birim fiyat, PER_TRIP: sefer bedeli
    currency              CHAR(3)        NOT NULL CONSTRAINT DF_jobs_currency DEFAULT 'TRY',
    shipper_waybill_ref   NVARCHAR(100)  NULL,                -- fabrika sevk irsaliye no (yalnızca metin, takip edilmez)
    planned_date          DATE           NULL,
    delivered_at          DATETIME2(0)   NULL,
    execution_status      NVARCHAR(20)   NOT NULL CONSTRAINT DF_jobs_exec DEFAULT 'DRAFT',
    invoicing_status      NVARCHAR(20)   NOT NULL CONSTRAINT DF_jobs_invoicing DEFAULT 'UNBILLED',
    cancel_reason         NVARCHAR(500)  NULL,
    notes                 NVARCHAR(1000) NULL,
    created_at            DATETIME2(0)   NOT NULL CONSTRAINT DF_jobs_created DEFAULT SYSUTCDATETIME(),
    created_by            BIGINT         NULL,
    updated_at            DATETIME2(0)   NULL,
    -- row_version: kayıt her değiştiğinde SQL Server'ın otomatik güncellediği sürüm numarası.
    -- İki operatör aynı taslağı düzenlerse ikincisi "CONCURRENT_MODIFICATION" alır (iyimser kilit).
    row_version           ROWVERSION     NOT NULL,
    CONSTRAINT PK_transport_jobs PRIMARY KEY (id),
    CONSTRAINT UQ_transport_jobs_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT UQ_transport_jobs_number UNIQUE (tenant_id, job_number),
    CONSTRAINT CK_jobs_trailer CHECK (trailer_plate IS NULL OR (LEN(trailer_plate) > 0 AND trailer_plate COLLATE Latin1_General_BIN2 NOT LIKE '%[^A-Z0-9]%')),
    CONSTRAINT CK_jobs_unit CHECK (unit IS NULL OR unit IN ('TON', 'KG', 'PIECE', 'PALLET', 'M3')),
    CONSTRAINT CK_jobs_price_type CHECK (price_type IN ('PER_TRIP', 'PER_UNIT')),
    CONSTRAINT CK_jobs_quantities CHECK ((actual_quantity IS NULL OR actual_quantity >= 0) AND (billable_quantity IS NULL OR billable_quantity >= 0)),
    CONSTRAINT CK_jobs_unit_price CHECK (unit_price IS NULL OR unit_price >= 0),
    CONSTRAINT CK_jobs_currency CHECK (currency = 'TRY'),    -- MVP'de yalnızca TL (ADR-13)
    CONSTRAINT CK_jobs_exec CHECK (execution_status IN ('DRAFT', 'DISPATCHED', 'DELIVERED', 'CANCELLED')),
    CONSTRAINT CK_jobs_invoicing CHECK (invoicing_status IN ('UNBILLED', 'INVOICED'))
);
GO

------------------------------------------------------------------------------
-- transport_notes : taşıma irsaliyesi (DEĞİŞMEZ resmi belge, ADR-02)
------------------------------------------------------------------------------
-- Bir sefer için düzenlenen resmi belge. Üzerinde basılan her bilgi düzenleme anında
-- `ss_` (snapshot) kolonlarına KOPYALANIR. Sonradan araç plakası ya da firma unvanı değişse
-- bile basılmış belge değişmez. Baskı ve yeniden baskı yalnızca bu kolonlardan üretilir.
-- 004_triggers.sql, bu kolonların değiştirilmesini ve satırın silinmesini veritabanı
-- seviyesinde engeller.
CREATE TABLE dbo.transport_notes (
    id                          BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id                   BIGINT         NOT NULL,
    job_id                      BIGINT         NOT NULL,
    series_id                   BIGINT         NOT NULL,      -- hangi koçandan
    series_code                 NVARCHAR(10)   NOT NULL,      -- seri harfinin kopyası
    sequence_number             INT            NOT NULL,      -- koçandaki sıra numarası
    document_number             NVARCHAR(30)   NOT NULL,      -- A-000123
    status                      NVARCHAR(20)   NOT NULL CONSTRAINT DF_notes_status DEFAULT 'ISSUED',
    issue_date                  DATE           NOT NULL,      -- düzenleme tarihi (yerel tarih)
    issued_at                   DATETIME2(0)   NOT NULL CONSTRAINT DF_notes_issued_at DEFAULT SYSUTCDATETIME(),
    issued_by                   BIGINT         NOT NULL,
    print_count                 INT            NOT NULL CONSTRAINT DF_notes_print_count DEFAULT 0,
    last_printed_at             DATETIME2(0)   NULL,
    last_printed_by             BIGINT         NULL,
    cancel_reason_code          NVARCHAR(20)   NULL,
    cancel_reason_text          NVARCHAR(500)  NULL,
    cancelled_at                DATETIME2(0)   NULL,
    cancelled_by                BIGINT         NULL,
    idempotency_key             NVARCHAR(64)   NULL,          -- çift tıklamada ikinci belge çıkmasın diye (BR-NOTE-06)
    template_version            NVARCHAR(20)   NOT NULL,      -- hangi baskı şablonu (ör. matbu-v1)
    -- ---- Snapshot (ss_*): düzenleme anında kopyalanır, sonra DEĞİŞMEZ ----
    ss_carrier_title            NVARCHAR(200)  NOT NULL,      -- taşıyıcı bilgileri (tenant'tan)
    ss_carrier_tax_office       NVARCHAR(100)  NOT NULL,
    ss_carrier_tax_number       NVARCHAR(11)   NOT NULL,
    ss_carrier_address          NVARCHAR(500)  NOT NULL,
    ss_shipper_title            NVARCHAR(200)  NOT NULL,      -- gönderen
    ss_shipper_address          NVARCHAR(500)  NOT NULL,
    ss_receiver_title           NVARCHAR(200)  NOT NULL,      -- alıcı
    ss_receiver_address         NVARCHAR(500)  NOT NULL,
    ss_origin                   NVARCHAR(500)  NOT NULL,      -- yükleme yeri
    ss_destination              NVARCHAR(500)  NOT NULL,      -- teslim yeri
    ss_vehicle_plate            NVARCHAR(15)   NOT NULL,
    ss_trailer_plate            NVARCHAR(15)   NULL,
    ss_driver_name              NVARCHAR(150)  NOT NULL,
    ss_driver_identity_number   NVARCHAR(11)   NULL,          -- yalnızca form gerektiriyorsa (OQ-05, KVKK)
    ss_cargo_description        NVARCHAR(500)  NOT NULL,
    ss_quantity                 DECIMAL(18,3)  NOT NULL,      -- sefer.actual_quantity
    ss_unit                     NVARCHAR(10)   NOT NULL,
    ss_shipper_waybill_ref      NVARCHAR(100)  NULL,
    created_at                  DATETIME2(0)   NOT NULL CONSTRAINT DF_notes_created DEFAULT SYSUTCDATETIME(),
    created_by                  BIGINT         NULL,
    CONSTRAINT PK_transport_notes PRIMARY KEY (id),
    CONSTRAINT UQ_transport_notes_tenant_id UNIQUE (tenant_id, id),
    -- BR-NOTE-08: İptal edilmiş irsaliyeler de bu anahtarda kalır. Bir numara asla ikinci kez verilmez.
    CONSTRAINT UQ_transport_notes_number UNIQUE (tenant_id, series_code, sequence_number),
    CONSTRAINT CK_notes_sequence CHECK (sequence_number > 0),
    CONSTRAINT CK_notes_status CHECK (status IN ('ISSUED', 'CANCELLED')),
    CONSTRAINT CK_notes_print_count CHECK (print_count >= 0),
    CONSTRAINT CK_notes_cancel_code CHECK (cancel_reason_code IS NULL OR cancel_reason_code IN ('SPOILED_FORM', 'WRONG_DATA', 'JOB_CANCELLED', 'OTHER')),
    -- BR-NOTE-09: Aktif (ISSUED) irsaliyede iptal alanları boştur. İptal edilmişte gerekçe kodu,
    -- zaman ve iptal eden kullanıcı dolu olmalı; gerekçe "OTHER" ise açıklama metni de zorunludur.
    CONSTRAINT CK_notes_cancel_state CHECK (
        (status = 'ISSUED' AND cancel_reason_code IS NULL AND cancelled_at IS NULL AND cancelled_by IS NULL)
        OR
        (status = 'CANCELLED' AND cancel_reason_code IS NOT NULL AND cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL
            AND (cancel_reason_code <> 'OTHER' OR cancel_reason_text IS NOT NULL))
    ),
    CONSTRAINT CK_notes_ss_quantity CHECK (ss_quantity > 0),
    CONSTRAINT CK_notes_ss_unit CHECK (ss_unit IN ('TON', 'KG', 'PIECE', 'PALLET', 'M3'))
);
GO

------------------------------------------------------------------------------
-- transport_note_events : irsaliye olay geçmişi (denetim izi, yalnızca ekleme)
------------------------------------------------------------------------------
-- "Kim, ne zaman, bu irsaliyeyle ne yaptı": düzenlendi, basıldı, tekrar basıldı, iptal edildi.
-- Bu tablo yalnızca INSERT alır; UPDATE ve DELETE 004_triggers.sql ile engellenir.
-- Ortak kolonlardan created_at/created_by yoktur: kendi occurred_at/user_id kolonları aynı işi görür.
CREATE TABLE dbo.transport_note_events (
    id           BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id    BIGINT         NOT NULL,
    note_id      BIGINT         NOT NULL,
    event_type   NVARCHAR(20)   NOT NULL,
    user_id      BIGINT         NOT NULL,
    occurred_at  DATETIME2(0)   NOT NULL CONSTRAINT DF_note_events_at DEFAULT SYSUTCDATETIME(),
    detail       NVARCHAR(500)  NULL,
    CONSTRAINT PK_transport_note_events PRIMARY KEY (id),
    CONSTRAINT CK_note_events_type CHECK (event_type IN ('ISSUED', 'PRINTED', 'REPRINTED', 'CANCELLED'))
);
GO

------------------------------------------------------------------------------
-- invoices : faturalama kaydı
------------------------------------------------------------------------------
-- DİKKAT: Bu tablo resmi e-Fatura/e-Arşiv DEĞİLDİR; ay sonu faturalama kaydıdır. Resmi fatura
-- muhasebe programında kesilir, numarası external_invoice_number'a geri yazılır (BR-INV-09).
--
-- Durum makinesi (bölüm 6.4): DRAFT -> ISSUED -> CANCELLED, ya da DRAFT -> CANCELLED.
-- payable_total (müşterinin ödeyeceği tutar) cari hesaba BORÇ olarak yazılan tutardır.
CREATE TABLE dbo.invoices (
    id                       BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id                BIGINT         NOT NULL,
    customer_id              BIGINT         NOT NULL,
    invoice_number           NVARCHAR(30)   NOT NULL,         -- iç numara (F-2026-0001)
    external_invoice_number  NVARCHAR(30)   NULL,             -- resmi e-Fatura/e-Arşiv numarası
    invoice_date             DATE           NOT NULL,
    period_start             DATE           NULL,             -- ay sonu dönemi
    period_end               DATE           NULL,
    currency                 CHAR(3)        NOT NULL CONSTRAINT DF_invoices_currency DEFAULT 'TRY',
    subtotal                 DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_subtotal DEFAULT 0,       -- kalem toplamı
    vat_rate                 DECIMAL(5,4)   NOT NULL,
    vat_amount               DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_vat_amount DEFAULT 0,
    withholding_rate         DECIMAL(5,4)   NOT NULL CONSTRAINT DF_invoices_wh_rate DEFAULT 0,        -- 0 veya 0.2000
    withholding_amount       DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_wh_amount DEFAULT 0,
    grand_total              DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_grand DEFAULT 0,          -- subtotal + KDV
    payable_total            DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_payable DEFAULT 0,        -- grand_total - tevkifat
    status                   NVARCHAR(20)   NOT NULL CONSTRAINT DF_invoices_status DEFAULT 'DRAFT',
    issued_at                DATETIME2(0)   NULL,
    cancelled_at             DATETIME2(0)   NULL,
    cancel_reason            NVARCHAR(500)  NULL,
    created_at               DATETIME2(0)   NOT NULL CONSTRAINT DF_invoices_created DEFAULT SYSUTCDATETIME(),
    created_by               BIGINT         NULL,
    CONSTRAINT PK_invoices PRIMARY KEY (id),
    CONSTRAINT UQ_invoices_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT UQ_invoices_number UNIQUE (tenant_id, invoice_number),
    CONSTRAINT CK_invoices_currency CHECK (currency = 'TRY'),
    CONSTRAINT CK_invoices_status CHECK (status IN ('DRAFT', 'ISSUED', 'CANCELLED')),
    CONSTRAINT CK_invoices_rates CHECK (vat_rate BETWEEN 0 AND 1 AND withholding_rate BETWEEN 0 AND 1),
    CONSTRAINT CK_invoices_amounts CHECK (subtotal >= 0 AND vat_amount >= 0 AND withholding_amount >= 0 AND grand_total >= 0 AND payable_total >= 0),
    CONSTRAINT CK_invoices_period CHECK (period_start IS NULL OR period_end IS NULL OR period_end >= period_start),
    -- Durum ile tarih alanlarının tutarlılığı: taslakta ikisi de boş, kesilmişte issued_at dolu,
    -- iptalde cancelled_at dolu (taslak iptalinde issued_at boş kalabilir).
    CONSTRAINT CK_invoices_state CHECK (
        (status = 'DRAFT' AND issued_at IS NULL AND cancelled_at IS NULL)
        OR (status = 'ISSUED' AND issued_at IS NOT NULL AND cancelled_at IS NULL)
        OR (status = 'CANCELLED' AND cancelled_at IS NOT NULL)
    )
);
GO

------------------------------------------------------------------------------
-- invoice_items : fatura kalemleri (irsaliye <-> fatura)
------------------------------------------------------------------------------
-- Bir fatura birden çok irsaliyeyi kapsayabilir (ay sonu birleştirme). Kalem değerleri oluşturma
-- anında `ss_` kolonlarına kopyalanır. Fatura iptal edilirse kalemler SİLİNMEZ, is_active = 0
-- yapılır; böylece aynı irsaliye daha sonra yeni bir faturaya girebilir (002'deki filtreli UNIQUE).
CREATE TABLE dbo.invoice_items (
    id                  BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id           BIGINT         NOT NULL,
    invoice_id          BIGINT         NOT NULL,
    transport_note_id   BIGINT         NOT NULL,
    job_id              BIGINT         NOT NULL,              -- kolay sorgu için tekrar (006 ile tutarlılığı kilitlenir)
    ss_description      NVARCHAR(500)  NOT NULL,              -- "A-000123 · İzmit → Ankara · Çimento"
    ss_quantity         DECIMAL(18,3)  NOT NULL,              -- faturalanan miktar (PER_TRIP'te 1)
    ss_unit             NVARCHAR(10)   NOT NULL,              -- PER_TRIP'te 'TRIP'
    ss_unit_price       DECIMAL(18,2)  NOT NULL,
    line_total          DECIMAL(18,2)  NOT NULL,              -- ROUND(miktar x birim fiyat, 2)
    is_active           BIT            NOT NULL CONSTRAINT DF_items_active DEFAULT 1,
    created_at          DATETIME2(0)   NOT NULL CONSTRAINT DF_items_created DEFAULT SYSUTCDATETIME(),
    created_by          BIGINT         NULL,
    CONSTRAINT PK_invoice_items PRIMARY KEY (id),
    CONSTRAINT CK_items_amounts CHECK (ss_quantity > 0 AND ss_unit_price >= 0 AND line_total >= 0),
    CONSTRAINT CK_items_unit CHECK (ss_unit IN ('TON', 'KG', 'PIECE', 'PALLET', 'M3', 'TRIP'))
);
GO

------------------------------------------------------------------------------
-- ledger_entries : cari hareketler (müşteri borç/alacak defteri, yalnızca ekleme)
------------------------------------------------------------------------------
-- Bakiye saklanmaz, HESAPLANIR: toplam borç (debit) - toplam alacak (credit) (BR-LED-02).
-- Satırlar silinmez ve değiştirilmez (004 trigger'ı). Hata düzeltme = "REVERSAL" tipinde
-- ters kayıt eklemek. Bir satır ya borçtur ya alacak; ikisi birden olamaz.
CREATE TABLE dbo.ledger_entries (
    id                   BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id            BIGINT         NOT NULL,
    party_id             BIGINT         NOT NULL,             -- hangi müşterinin carisi
    entry_type           NVARCHAR(20)   NOT NULL,
    invoice_id           BIGINT         NULL,
    reversal_of_id       BIGINT         NULL,                 -- bu kayıt hangi kaydı ters çeviriyor
    entry_date           DATE           NOT NULL,
    debit                DECIMAL(18,2)  NOT NULL CONSTRAINT DF_ledger_debit DEFAULT 0,    -- borç
    credit               DECIMAL(18,2)  NOT NULL CONSTRAINT DF_ledger_credit DEFAULT 0,   -- alacak
    currency             CHAR(3)        NOT NULL CONSTRAINT DF_ledger_currency DEFAULT 'TRY',
    payment_method       NVARCHAR(20)   NULL,
    document_reference   NVARCHAR(100)  NULL,                 -- dekont no vb.
    description          NVARCHAR(500)  NULL,
    created_at           DATETIME2(0)   NOT NULL CONSTRAINT DF_ledger_created DEFAULT SYSUTCDATETIME(),
    created_by           BIGINT         NULL,
    CONSTRAINT PK_ledger_entries PRIMARY KEY (id),
    -- 5.4'te listelenmemiş ama gerekli: reversal_of_id aynı tenant'taki bir satıra bileşik FK ile bağlanır.
    CONSTRAINT UQ_ledger_entries_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT CK_ledger_type CHECK (entry_type IN ('OPENING', 'INVOICE', 'PAYMENT', 'REVERSAL', 'ADJUSTMENT')),
    CONSTRAINT CK_ledger_currency CHECK (currency = 'TRY'),
    CONSTRAINT CK_ledger_payment_method CHECK (payment_method IS NULL OR payment_method IN ('CASH', 'BANK_TRANSFER', 'CHEQUE', 'CARD', 'OTHER')),
    -- Negatif olamaz, ikisi birden dolu olamaz, ikisi birden sıfır olamaz.
    CONSTRAINT CK_ledger_amounts CHECK (debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0) AND debit + credit > 0),
    -- REVERSAL tipi mutlaka hangi kaydı ters çevirdiğini söyler; başka tip söylemez.
    CONSTRAINT CK_ledger_reversal CHECK (
        (entry_type = 'REVERSAL' AND reversal_of_id IS NOT NULL)
        OR (entry_type <> 'REVERSAL' AND reversal_of_id IS NULL)
    ),
    -- INVOICE tipi hangi faturaya ait olduğunu bilmek zorundadır.
    CONSTRAINT CK_ledger_invoice CHECK (entry_type <> 'INVOICE' OR invoice_id IS NOT NULL)
);
GO

------------------------------------------------------------------------------
-- expenses : giderler (yakıt, HGS, bakım...)
------------------------------------------------------------------------------
-- Gider araca bağlıdır; sefer isteğe bağlıdır (bakım gibi seferden bağımsız giderler olur,
-- BR-EXP-01). Gider ASLA müşteri faturasına veya carisine yazılmaz (BR-EXP-02). Silinmez,
-- iptal edilirse is_cancelled = 1 olur (BR-EXP-03).
CREATE TABLE dbo.expenses (
    id                  BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id           BIGINT         NOT NULL,
    vehicle_id          BIGINT         NOT NULL,
    job_id              BIGINT         NULL,
    expense_type        NVARCHAR(20)   NOT NULL,
    amount              DECIMAL(18,2)  NOT NULL,              -- KDV dahil
    currency            CHAR(3)        NOT NULL CONSTRAINT DF_expenses_currency DEFAULT 'TRY',
    expense_date        DATE           NOT NULL,
    document_reference  NVARCHAR(100)  NULL,                  -- fiş/fatura no
    description         NVARCHAR(500)  NULL,
    is_cancelled        BIT            NOT NULL CONSTRAINT DF_expenses_cancelled DEFAULT 0,
    created_at          DATETIME2(0)   NOT NULL CONSTRAINT DF_expenses_created DEFAULT SYSUTCDATETIME(),
    created_by          BIGINT         NULL,
    CONSTRAINT PK_expenses PRIMARY KEY (id),
    CONSTRAINT CK_expenses_type CHECK (expense_type IN ('FUEL', 'TOLL', 'MAINTENANCE', 'REPAIR', 'TIRE', 'DRIVER_ADVANCE', 'OTHER')),
    CONSTRAINT CK_expenses_amount CHECK (amount > 0),
    CONSTRAINT CK_expenses_currency CHECK (currency = 'TRY')
);
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (1, N'001_init', '60de9ad90154255ea71cab4191111ec36f93b92134b0b40d26aa12f78a8faac3');
GO

-- ===== 002_constraints.sql =====
-- =====================================================================================
-- 002_constraints.sql : YABANCI ANAHTARLAR, FİLTRELİ BENZERSİZLİKLER, İNDEKSLER
-- =====================================================================================
-- 001'deki tabloları birbirine bağlar.
--
-- ADR-05 (çok kiracılı güvenlik, "veritabanı katmanı"): Alt tablolar, üst tabloya SADECE id ile
-- değil (tenant_id, id) ÇİFTİ ile bağlanır. Örnek: bir sefer, araca (tenant_id, vehicle_id) ile
-- bağlıdır. Böylece A şirketinin seferine B şirketinin aracını yazmak, uygulama kodunda hata
-- olsa bile VERİTABANI tarafından reddedilir. Bu, kodun sızdırabileceği hatalara karşı son
-- savunma hattıdır. Bunun çalışması için üst tabloda UNIQUE (tenant_id, id) bulunmalıdır
-- (001'de tanımlandı).
--
-- Silme davranışı: Tüm yabancı anahtarlar NO ACTION'dır, yani bağlı kaydı olan satır silinemez.
-- İş tablolarında zaten fiziksel silme yoktur (kayıtlar 5 yıl saklanır, VUK 253).
--
-- Not: bileşik FK'de kolonlardan biri NULL ise (ör. taslak sefer, henüz araç seçilmemiş) SQL Server
-- o FK'yi kontrol etmez. tenant_id her zaman dolu olduğu için bu istediğimiz davranıştır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- tenant_id -> tenants(id) : her tabloda "bu kayıt hangi şirkete ait" bağlantısı
------------------------------------------------------------------------------
ALTER TABLE dbo.users                 ADD CONSTRAINT FK_users_tenant                 FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.parties               ADD CONSTRAINT FK_parties_tenant               FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.vehicles              ADD CONSTRAINT FK_vehicles_tenant              FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.drivers               ADD CONSTRAINT FK_drivers_tenant               FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.note_series           ADD CONSTRAINT FK_note_series_tenant           FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.transport_jobs        ADD CONSTRAINT FK_transport_jobs_tenant        FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.transport_notes       ADD CONSTRAINT FK_transport_notes_tenant       FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.transport_note_events ADD CONSTRAINT FK_transport_note_events_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.invoices              ADD CONSTRAINT FK_invoices_tenant              FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.invoice_items         ADD CONSTRAINT FK_invoice_items_tenant         FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.ledger_entries        ADD CONSTRAINT FK_ledger_entries_tenant        FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
ALTER TABLE dbo.expenses              ADD CONSTRAINT FK_expenses_tenant              FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id);
GO

------------------------------------------------------------------------------
-- created_by -> users : kaydı kim oluşturdu (aynı tenant'tan bir kullanıcı olmak zorunda)
------------------------------------------------------------------------------
-- created_by boş olabilir (ilk admin hesabı, sistem tarafından açılan kayıtlar).
ALTER TABLE dbo.users           ADD CONSTRAINT FK_users_created_by           FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.parties         ADD CONSTRAINT FK_parties_created_by         FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.vehicles        ADD CONSTRAINT FK_vehicles_created_by        FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.drivers         ADD CONSTRAINT FK_drivers_created_by         FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.note_series     ADD CONSTRAINT FK_note_series_created_by     FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.transport_jobs  ADD CONSTRAINT FK_transport_jobs_created_by  FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_created_by FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.invoices        ADD CONSTRAINT FK_invoices_created_by        FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.invoice_items   ADD CONSTRAINT FK_invoice_items_created_by   FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.ledger_entries  ADD CONSTRAINT FK_ledger_entries_created_by  FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
ALTER TABLE dbo.expenses        ADD CONSTRAINT FK_expenses_created_by        FOREIGN KEY (tenant_id, created_by) REFERENCES dbo.users (tenant_id, id);
GO

------------------------------------------------------------------------------
-- transport_jobs : sefer -> firmalar, araç, şoför
------------------------------------------------------------------------------
-- Üç farklı firma rolü ayrı kolonlarla bağlanır: müşteri (fatura muhatabı), gönderen, alıcı.
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_customer FOREIGN KEY (tenant_id, customer_id) REFERENCES dbo.parties  (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_shipper  FOREIGN KEY (tenant_id, shipper_id)  REFERENCES dbo.parties  (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_receiver FOREIGN KEY (tenant_id, receiver_id) REFERENCES dbo.parties  (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_vehicle  FOREIGN KEY (tenant_id, vehicle_id)  REFERENCES dbo.vehicles (tenant_id, id);
ALTER TABLE dbo.transport_jobs ADD CONSTRAINT FK_transport_jobs_driver   FOREIGN KEY (tenant_id, driver_id)   REFERENCES dbo.drivers  (tenant_id, id);
GO

------------------------------------------------------------------------------
-- transport_notes : irsaliye -> sefer, koçan, kullanıcılar
------------------------------------------------------------------------------
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_job          FOREIGN KEY (tenant_id, job_id)          REFERENCES dbo.transport_jobs (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_series       FOREIGN KEY (tenant_id, series_id)       REFERENCES dbo.note_series    (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_issued_by    FOREIGN KEY (tenant_id, issued_by)       REFERENCES dbo.users          (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_printed_by   FOREIGN KEY (tenant_id, last_printed_by)  REFERENCES dbo.users          (tenant_id, id);
ALTER TABLE dbo.transport_notes ADD CONSTRAINT FK_transport_notes_cancelled_by FOREIGN KEY (tenant_id, cancelled_by)     REFERENCES dbo.users          (tenant_id, id);
GO

ALTER TABLE dbo.transport_note_events ADD CONSTRAINT FK_note_events_note FOREIGN KEY (tenant_id, note_id) REFERENCES dbo.transport_notes (tenant_id, id);
ALTER TABLE dbo.transport_note_events ADD CONSTRAINT FK_note_events_user FOREIGN KEY (tenant_id, user_id) REFERENCES dbo.users           (tenant_id, id);
GO

------------------------------------------------------------------------------
-- invoices ve invoice_items : fatura -> müşteri; kalem -> fatura, irsaliye, sefer
------------------------------------------------------------------------------
-- Kalem ile irsaliye/sefer arasındaki ek tutarlılık kontrolü 006 dosyasındadır.
ALTER TABLE dbo.invoices      ADD CONSTRAINT FK_invoices_customer     FOREIGN KEY (tenant_id, customer_id)       REFERENCES dbo.parties         (tenant_id, id);
ALTER TABLE dbo.invoice_items ADD CONSTRAINT FK_invoice_items_invoice FOREIGN KEY (tenant_id, invoice_id)        REFERENCES dbo.invoices        (tenant_id, id);
ALTER TABLE dbo.invoice_items ADD CONSTRAINT FK_invoice_items_note    FOREIGN KEY (tenant_id, transport_note_id) REFERENCES dbo.transport_notes (tenant_id, id);
ALTER TABLE dbo.invoice_items ADD CONSTRAINT FK_invoice_items_job     FOREIGN KEY (tenant_id, job_id)            REFERENCES dbo.transport_jobs  (tenant_id, id);
GO

------------------------------------------------------------------------------
-- ledger_entries : cari hareket -> müşteri, fatura, ters çevrilen kayıt
------------------------------------------------------------------------------
-- reversal_of_id aynı tabloya bağlanır (kendine başvuru): ters kayıt, düzelttiği kaydı gösterir.
ALTER TABLE dbo.ledger_entries ADD CONSTRAINT FK_ledger_entries_party    FOREIGN KEY (tenant_id, party_id)       REFERENCES dbo.parties        (tenant_id, id);
ALTER TABLE dbo.ledger_entries ADD CONSTRAINT FK_ledger_entries_invoice  FOREIGN KEY (tenant_id, invoice_id)     REFERENCES dbo.invoices       (tenant_id, id);
ALTER TABLE dbo.ledger_entries ADD CONSTRAINT FK_ledger_entries_reversal FOREIGN KEY (tenant_id, reversal_of_id) REFERENCES dbo.ledger_entries (tenant_id, id);
GO

------------------------------------------------------------------------------
-- expenses : gider -> araç (zorunlu), sefer (isteğe bağlı)
------------------------------------------------------------------------------
ALTER TABLE dbo.expenses ADD CONSTRAINT FK_expenses_vehicle FOREIGN KEY (tenant_id, vehicle_id) REFERENCES dbo.vehicles       (tenant_id, id);
ALTER TABLE dbo.expenses ADD CONSTRAINT FK_expenses_job     FOREIGN KEY (tenant_id, job_id)     REFERENCES dbo.transport_jobs (tenant_id, id);
GO

------------------------------------------------------------------------------
-- Filtreli UNIQUE indeksler ("yalnızca şu koşulu sağlayan satırlarda benzersiz")
------------------------------------------------------------------------------
-- Normal UNIQUE kısıtı NULL değerleri de çakışma sayar ve "yalnızca aktif olanlar" diyemez.
-- Filtreli indeks (WHERE ...) bunu çözer. Bu indekslerin oluşması ve veri eklerken çalışması
-- için bağlantıda QUOTED_IDENTIFIER ON olmalıdır (dosya başında açtık; sqlcmd ile elle
-- çalıştırırken -I seçeneği gerekir).

-- Firma vergi numarası ve şoför kimlik numarası: boş olabilir, doluysa tenant içinde benzersiz.
CREATE UNIQUE INDEX UX_parties_tenant_tax_number
    ON dbo.parties (tenant_id, tax_number) WHERE tax_number IS NOT NULL;
CREATE UNIQUE INDEX UX_drivers_tenant_identity
    ON dbo.drivers (tenant_id, identity_number) WHERE identity_number IS NOT NULL;

-- ADR-03: Aynı seri harfi için aynı anda tek aktif koçan aralığı. Eski koçan bitince önce
-- pasife alınır, sonra yenisi tanımlanır.
CREATE UNIQUE INDEX UX_note_series_active_code
    ON dbo.note_series (tenant_id, series_code) WHERE is_active = 1;

-- BR-NOTE-02: Bir seferin aynı anda yalnızca BİR aktif (ISSUED) irsaliyesi olabilir. İptal
-- edilmiş irsaliyeler filtre dışındadır, o yüzden iptalden sonra yenisi düzenlenebilir.
CREATE UNIQUE INDEX UX_transport_notes_active_job
    ON dbo.transport_notes (job_id) WHERE status = 'ISSUED';
-- BR-NOTE-06: Aynı Idempotency-Key ikinci bir belge üretemez (çift tıklama koruması).
CREATE UNIQUE INDEX UX_transport_notes_idempotency
    ON dbo.transport_notes (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

-- BR-INV-05: Bir irsaliye aynı anda yalnızca BİR aktif fatura kaleminde bulunabilir. Fatura iptal
-- edilince kalem is_active = 0 olur ve irsaliye yeniden faturalanabilir hâle gelir.
CREATE UNIQUE INDEX UX_invoice_items_active_note
    ON dbo.invoice_items (transport_note_id) WHERE is_active = 1;

-- BR-LED-01: Bir cari kayıt en fazla BİR kez ters çevrilebilir.
CREATE UNIQUE INDEX UX_ledger_entries_reversal
    ON dbo.ledger_entries (reversal_of_id) WHERE reversal_of_id IS NOT NULL;
GO

------------------------------------------------------------------------------
-- İkincil indeksler (sorguları hızlandırır)
------------------------------------------------------------------------------
-- İlk ikisi rapor (bölüm 5.4) tarafından istenir; diğerleri sık kullanılacak yabancı anahtar
-- yollarını hızlandırır. İndeks eklemek veriyi değiştirmez, yalnızca arama hızını etkiler.
CREATE INDEX IX_transport_jobs_status_date
    ON dbo.transport_jobs (tenant_id, execution_status, planned_date);   -- "açık seferler" listesi
CREATE INDEX IX_transport_jobs_customer_invoicing
    ON dbo.transport_jobs (tenant_id, customer_id, invoicing_status);    -- "faturaya hazır" sorgusu
CREATE INDEX IX_transport_notes_job
    ON dbo.transport_notes (tenant_id, job_id);
CREATE INDEX IX_note_events_note
    ON dbo.transport_note_events (tenant_id, note_id);
CREATE INDEX IX_invoices_customer_status
    ON dbo.invoices (tenant_id, customer_id, status);
CREATE INDEX IX_invoice_items_invoice
    ON dbo.invoice_items (tenant_id, invoice_id);
CREATE INDEX IX_ledger_entries_party_date
    ON dbo.ledger_entries (tenant_id, party_id, entry_date);             -- cari ekstre
CREATE INDEX IX_expenses_vehicle_date
    ON dbo.expenses (tenant_id, vehicle_id, expense_date);
CREATE INDEX IX_expenses_job
    ON dbo.expenses (tenant_id, job_id) WHERE job_id IS NOT NULL;
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (2, N'002_constraints', '1a61e50ab3f0bf8293372d1371c045302683b70c81870a2fffd30dd3381f3fa2');
GO

-- ===== 003_sp_allocate.sql =====
-- =====================================================================================
-- 003_sp_allocate.sql : BOŞLUKSUZ İRSALİYE NUMARASI (ADR-04)
-- =====================================================================================
-- Sorun: İrsaliye numaraları matbu koçanda önceden basılıdır ve ATLAMADAN ilerlemelidir
-- (1, 2, 3 ...). Aynı anda iki operatör "düzenle" tuşuna basarsa ikisi de aynı numarayı
-- almamalı, ve işlem yarıda hata verirse numara boşa harcanmamalıdır.
--
-- Çözüm: Numarayı, irsaliye kaydını yazan transaction'ın İÇİNDE tek bir UPDATE ile alırız.
--   * UPDATE ... OUTPUT tek ifadedir ve kilitliyken çalışır (atomik): iki istek aynı numarayı alamaz.
--   * Transaction geri alınırsa sayaç da geri alınır, yani numarada BOŞLUK oluşmaz.
-- Bu yüzden SEQUENCE, IDENTITY ve MAX()+1 yöntemleri KULLANILMAZ: üçü de rollback'te numarayı
-- geri vermez ya da yarış koşulu üretir.
--
-- Önemli: Prosedür KENDİ transaction'ını açmaz. Transaction'ı çağıran kod açar; çünkü numaranın
-- irsaliye kaydıyla AYNI transaction'da olması gerekir. Dışarıda transaction yoksa hata verir.
--
-- Kullanım örneği (uygulama kodunda):
--   BEGIN TRAN;
--     EXEC dbo.sp_allocate_note_number @tenant_id, @series_id, @n OUTPUT;
--     INSERT INTO transport_notes (...sequence_number = @n...);
--   COMMIT;

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE OR ALTER PROCEDURE dbo.sp_allocate_note_number
    @tenant_id BIGINT,     -- hangi şirketin koçanı (başka şirketin serisi kullanılamaz)
    @series_id BIGINT,     -- hangi koçan aralığı
    @allocated INT OUTPUT  -- verilen numara buraya yazılır
AS
BEGIN
    SET NOCOUNT ON;
    -- Dışarıda transaction yoksa numara kalıcı harcanır ve rollback ile geri alınamaz; reddet.
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_allocate_note_number must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    -- Sayacı bir artırır ve ESKİ değeri (yani şimdi verilen numarayı) @out'a yazar.
    -- UPDLOCK + ROWLOCK: satırı güncelleme amaçlı kilitler, başkası araya giremez.
    -- Koşullar: doğru tenant, aktif seri ve koçan bitmemiş (next_number <= end_number).
    UPDATE dbo.note_series WITH (UPDLOCK, ROWLOCK)
       SET next_number = next_number + 1
    OUTPUT deleted.next_number INTO @out(n)
     WHERE id = @series_id
       AND tenant_id = @tenant_id
       AND is_active = 1
       AND next_number <= end_number;

    -- Hiç satır güncellenmediyse: seri yok, pasif, başka tenant'ın veya koçan bitti.
    IF NOT EXISTS (SELECT 1 FROM @out)
        THROW 50002, 'SERIES_EXHAUSTED_OR_INACTIVE', 1;

    SELECT @allocated = n FROM @out;
END
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (3, N'003_sp_allocate', '0117c327ed3170239c0dabde3971e75cee8c931c67b13beb4a333a9950733cc9');
GO

-- ===== 004_triggers.sql =====
-- =====================================================================================
-- 004_triggers.sql : DEĞİŞMEZLİK KORUMALARI (trigger)
-- =====================================================================================
-- Trigger = belirli bir işlem (UPDATE, DELETE) olduğunda veritabanının otomatik çalıştırdığı kod.
--
-- Amaç: Bazı kayıtlar hukuken ve muhasebe açısından DEĞİŞMEMELİDİR. Uygulama kodu bunu zaten
-- uygular (BR-NOTE-07, BR-LED-01), ama kodda bir hata ya da biri SQL ile doğrudan müdahale
-- ederse veri bozulabilir. Trigger, "ikinci savunma hattı" olarak bunu VERİTABANI düzeyinde
-- engeller.
--
--   transport_notes        : numara, seri, tarih, sefer ve ss_* kolonları değiştirilemez; satır silinemez.
--                            (Baskı sayısı, iptal alanları gibi kolonlar değişebilir.)
--   ledger_entries         : hiçbir satır değiştirilemez ya da silinemez. Düzeltme = ters kayıt ekle.
--   transport_note_events  : yalnızca ekleme; değiştirilemez ya da silinemez.
--
-- OQ-14 notu (ORM için): SQL Server, AFTER trigger'ı olan bir tabloda "OUTPUT" (INTO'suz)
-- içeren UPDATE/INSERT'e izin vermez. ORM modelinde transport_notes için
-- `implicit_returning = False` ayarlanmalıdır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- İrsaliyenin değişmez alanlarını koru (UPDATE sonrası çalışır)
------------------------------------------------------------------------------
-- `inserted` = güncellemeden SONRAKİ satırlar, `deleted` = güncellemeden ÖNCEKİ satırlar.
-- Korunan kolonlardan biri değiştiyse THROW ile hata fırlatılır ve güncelleme geri alınır.
CREATE OR ALTER TRIGGER dbo.TR_transport_notes_immutable
ON dbo.transport_notes
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- INTERSECT, iki satırdaki değerleri karşılaştırırken NULL = NULL kabul eder. Bu önemli:
    -- ss_trailer_plate gibi boş olabilen kolonlarda "NULL iken NULL kaldı" değişiklik sayılmamalı.
    -- Mantık: "eski ile yeni değerlerin kesişimi YOKSA (yani bir kolon bile farklıysa) hata ver".
    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE NOT EXISTS (
            SELECT i.tenant_id, i.job_id, i.series_id, i.series_code, i.sequence_number,
                   i.document_number, i.issue_date,
                   i.ss_carrier_title, i.ss_carrier_tax_office, i.ss_carrier_tax_number, i.ss_carrier_address,
                   i.ss_shipper_title, i.ss_shipper_address,
                   i.ss_receiver_title, i.ss_receiver_address,
                   i.ss_origin, i.ss_destination,
                   i.ss_vehicle_plate, i.ss_trailer_plate,
                   i.ss_driver_name, i.ss_driver_identity_number,
                   i.ss_cargo_description, i.ss_quantity, i.ss_unit, i.ss_shipper_waybill_ref
            INTERSECT
            SELECT d.tenant_id, d.job_id, d.series_id, d.series_code, d.sequence_number,
                   d.document_number, d.issue_date,
                   d.ss_carrier_title, d.ss_carrier_tax_office, d.ss_carrier_tax_number, d.ss_carrier_address,
                   d.ss_shipper_title, d.ss_shipper_address,
                   d.ss_receiver_title, d.ss_receiver_address,
                   d.ss_origin, d.ss_destination,
                   d.ss_vehicle_plate, d.ss_trailer_plate,
                   d.ss_driver_name, d.ss_driver_identity_number,
                   d.ss_cargo_description, d.ss_quantity, d.ss_unit, d.ss_shipper_waybill_ref
         )
    )
        THROW 50010, 'IMMUTABLE_NOTE: number, series, issue_date, job_id and ss_* columns cannot change', 1;
END
GO

------------------------------------------------------------------------------
-- İrsaliye satırı silinemez
------------------------------------------------------------------------------
-- INSTEAD OF = "silme işlemi yapılacağına bunu çalıştır". Silme hiç gerçekleşmez, hata döner.
-- Hatalı belge silinmez; iptal edilir (status = CANCELLED) ve ofiste saklanır.
CREATE OR ALTER TRIGGER dbo.TR_transport_notes_no_delete
ON dbo.transport_notes
INSTEAD OF DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50011, 'IMMUTABLE_NOTE: transport_notes rows cannot be deleted (cancel the note instead)', 1;
END
GO

------------------------------------------------------------------------------
-- Cari hareketler yalnızca eklenir
------------------------------------------------------------------------------
-- Muhasebe kuralı: yanlış girilen kayıt silinmez/değiştirilmez, "ters kayıt" ile düzeltilir.
-- Böylece geçmiş her zaman izlenebilir kalır ve bakiye geriye dönük sessizce değişemez.
CREATE OR ALTER TRIGGER dbo.TR_ledger_entries_append_only
ON dbo.ledger_entries
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50020, 'APPEND_ONLY: ledger_entries rows cannot be updated or deleted (add a REVERSAL row)', 1;
END
GO

------------------------------------------------------------------------------
-- İrsaliye olay geçmişi yalnızca eklenir
------------------------------------------------------------------------------
-- Denetim izi (audit trail) güvenilir olsun diye geçmiş olaylar sonradan değiştirilemez.
CREATE OR ALTER TRIGGER dbo.TR_transport_note_events_append_only
ON dbo.transport_note_events
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50030, 'APPEND_ONLY: transport_note_events rows cannot be updated or deleted', 1;
END
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (4, N'004_triggers', '28612e87002e0ff7ac95ce8b6e1f3c9e3cf1b53e879548bebf4b20ca13b8b880');
GO

-- ===== 005_document_counters.sql =====
-- =====================================================================================
-- 005_document_counters.sql : İÇ NUMARA SAYAÇLARI (OQ-12)
-- =====================================================================================
-- Sefer numarası (S-2026-000123) ve fatura numarası (F-2026-0001) iç referanstır. İrsaliye
-- numarasından farklı olarak bunlarda BOŞLUK olabilir (hata alan işlemde numara harcanırsa
-- sorun değil), ama iki isteğin AYNI numarayı almaması şarttır.
--
-- Neden MAX()+1 değil? İki istek aynı anda en büyük numarayı okur, ikisi de aynı değeri üretir
-- (yarış koşulu). Bunun yerine her (şirket, tür, yıl) için bir SAYAÇ satırı tutulur ve
-- kilitlenerek artırılır.
--
-- Bu dosya rapordaki "açık soru" OQ-12'nin önerilen varsayılan çözümüdür. Numaranın görünümü
-- (S-yıl-6 hane, F-yıl-4 hane) uygulama katmanında biçimlendirilir; veritabanı yalnızca
-- sıra değerini verir.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- Sayaç tablosu: her (tenant, tür, yıl) için sıradaki değer. Yeni yıl = yeni satır = numara 1'den başlar.
CREATE TABLE dbo.document_counters (
    tenant_id     BIGINT        NOT NULL,
    counter_type  NVARCHAR(20)  NOT NULL,   -- JOB = sefer numarası, INVOICE = fatura numarası
    [year]        SMALLINT      NOT NULL,   -- numaranın ait olduğu yıl
    next_value    INT           NOT NULL CONSTRAINT DF_document_counters_next DEFAULT 1,  -- SIRADAKİ verilecek değer
    CONSTRAINT PK_document_counters PRIMARY KEY (tenant_id, counter_type, [year]),
    CONSTRAINT FK_document_counters_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id),
    CONSTRAINT CK_document_counters_type CHECK (counter_type IN ('JOB', 'INVOICE')),
    CONSTRAINT CK_document_counters_year CHECK ([year] BETWEEN 2000 AND 2999),
    CONSTRAINT CK_document_counters_next CHECK (next_value >= 1)
);
GO

-- Sıradaki numarayı verir ve sayacı ilerletir. Satır yoksa (o yılın ilk numarası) oluşturur.
--
-- UPDLOCK + HOLDLOCK: "olmayan satırı da kilitle" demektir (anahtar aralığı kilidi). İki istek
-- aynı anda ilk numarayı almaya çalışırsa ikisi birden INSERT yapamaz; biri bekler ve ikincisi
-- sayaç satırını hazır bulur. Bu kilit olmasa ikinci INSERT birincil anahtar hatası verirdi.
--
-- 003'teki prosedür gibi, bu da çağıranın transaction'ı içinde çalışır (kilit ve geri alma
-- davranışı buna bağlıdır), dışarıda transaction yoksa hata verir.
CREATE OR ALTER PROCEDURE dbo.sp_next_document_number
    @tenant_id     BIGINT,
    @counter_type  NVARCHAR(20),   -- 'JOB' veya 'INVOICE'
    @year          SMALLINT,
    @value         INT OUTPUT      -- verilen numara buraya yazılır
AS
BEGIN
    SET NOCOUNT ON;
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_next_document_number must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    -- Sayaç satırı varsa: bir artır ve eski değeri (şimdi verilecek numarayı) al.
    UPDATE dbo.document_counters WITH (UPDLOCK, HOLDLOCK)
       SET next_value = next_value + 1
    OUTPUT deleted.next_value INTO @out(n)
     WHERE tenant_id = @tenant_id AND counter_type = @counter_type AND [year] = @year;

    IF NOT EXISTS (SELECT 1 FROM @out)
    BEGIN
        -- Satır yok: bu yılın ilk numarası. 1 verilir, sıradaki değer 2 olarak kaydedilir.
        INSERT INTO dbo.document_counters (tenant_id, counter_type, [year], next_value)
        VALUES (@tenant_id, @counter_type, @year, 2);
        SET @value = 1;
    END
    ELSE
        SELECT @value = n FROM @out;
END
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (5, N'005_document_counters', '6239df86d4e198eb71e9c151996eb39cdd69654fabee690460f06a6bfb1465a9');
GO

-- ===== 006_invoice_item_job_consistency.sql =====
-- =====================================================================================
-- 006_invoice_item_job_consistency.sql : FATURA KALEMİ <-> SEFER TUTARLILIĞI
-- =====================================================================================
-- Sorun: invoice_items tablosunda hem transport_note_id (irsaliye) hem job_id (sefer) var.
-- Irsaliye zaten tek bir sefere aittir, yani job_id bilgisi tekrardır. Rapor bunu "kolay
-- sorgu için" bilerek tutar (bölüm 5.4): fatura kaleminden sefere irsaliye tablosuna uğramadan
-- ulaşılır. Ama tekrar edilen bilgi birbirini yalanlayabilir: bir kalemde irsaliye A seferinin,
-- job_id ise B seferinin olabilir ve hiçbir kural bunu yakalamaz.
--
-- Çözüm: Kalem, (irsaliye, sefer) İKİLİSİNİ irsaliye tablosundaki gerçek ikiliyle eşleştirmek
-- zorundadır. Veritabanı artık "bu irsaliye bu seferin değil" diyen kalemi reddeder.
--
-- Bu kopyanın zamanla bozulmaması için: transport_notes.job_id kolonu değiştirilemez
-- (004'teki TR_transport_notes_immutable). Yani irsaliyenin seferi sonradan farklılaşamaz.
--
-- Bu bir ek korumadır; mevcut bağlantılar (FK_invoice_items_note, FK_invoice_items_job) aynen kalır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- Bileşik FK'nin başvurabilmesi için hedef tabloda bu kolon üçlüsü benzersiz olmalıdır.
-- (id zaten tek başına benzersiz olduğu için bu kısıt hiçbir veriyi reddetmez; yalnızca
-- "FK'nin hedefi olabilme" şartını sağlar.)
ALTER TABLE dbo.transport_notes
    ADD CONSTRAINT UQ_transport_notes_tenant_id_job UNIQUE (tenant_id, id, job_id);
GO

ALTER TABLE dbo.invoice_items
    ADD CONSTRAINT FK_invoice_items_note_job
    FOREIGN KEY (tenant_id, transport_note_id, job_id)
    REFERENCES dbo.transport_notes (tenant_id, id, job_id);
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (6, N'006_invoice_item_job_consistency', 'ffc369554ab507e6361a4688794753b04b924c5b0525f04c666b590bf1abf1de');
GO

-- ===== 007_login_codes.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (7, N'007_login_codes', 'cd7a16a2805ec2ebc3cfcf309541758c00530687640a30aa7e99d9876b29f1bb');
GO

-- ===== 008_app_runtime_role.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (8, N'008_app_runtime_role', '89fd091b9c5528b0ccd16eb8ffde20a44ca4c6dff5a5a95fe97dd1a092f35c0e');
GO

-- ===== 009_account_tokens.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (9, N'009_account_tokens', '1dbe197250f5b82dd9b3aa17e8bf6ca09957c35e254a5a2b1dd27c5ccc8b97b2');
GO

-- ===== 010_audit_log.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (10, N'010_audit_log', '55addf0b94012bb041e181435560a4a82ae75fd1e882e35f97718023dfd1765d');
GO

-- ===== 011_roles_dispatcher_viewer.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (11, N'011_roles_dispatcher_viewer', '1bd3b48e88f72f63ed06a83aa01b50319d29183155178f2ae23d1f8e0995f590');
GO

-- ===== 012_login_throttle.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (12, N'012_login_throttle', 'e25408c6ec26a979c0e20a4a5cf360dfd4f9dabe365b777233296c5bb689bbdb');
GO

-- ===== 013_note_template_fields.sql =====
-- =====================================================================================
-- 013_note_template_fields.sql : İRSALİYE ŞABLONU ALANLARI (PROJECT_SOURCE §2b)
-- =====================================================================================
-- Sevk irsaliyesi şablonu şu bilgileri bastırır; bunların bir kısmı için şemada yer yoktu:
--
--   * Aracı (taşıyıcı) firma LOGOSU                       -> tenants.logo_*
--   * ALICI ve GÖNDEREN: Vergi Dairesi, Vergi No, E-posta, Telefon
--                                                         -> transport_notes.ss_shipper_* / ss_receiver_*
--   * Fiili Sevk Tarihi                                   -> transport_notes.ss_dispatch_date
--   * Notlar                                              -> transport_notes.ss_notes
--   * Ürün Kodu (opsiyonel)                               -> transport_jobs.product_code + ss_product_code
--   * Taşeron/kiralık araç sahibi unvanı (opsiyonel)      -> vehicles.owner_title + ss_vehicle_owner_title
--
-- İLKE (ADR-02, BR-PRINT-01): baskıya giden her değer düzenleme anında `ss_*` kolonuna KOPYALANIR;
-- belge sonradan kart değişse de değişmez. Logo bunun dışındadır: ticari kimliktir, hukuki
-- içerik değildir; yeniden baskıda güncel logo kullanılır.
--
-- Yeni `ss_*` kolonları NULL'a izinlidir: kart verisi (VD, e-posta, telefon) zaten boş olabilir ve
-- ürün kodu / araç sahibi opsiyoneldir. Servis, düzenleme anında her zaman doldurmayı dener.
-- Mevcut satırlar (varsa) NULL kalır.
--
-- DİKKAT (D18): TR_transport_notes_immutable YALNIZCA saydığı kolonları korur. Yeni bir `ss_*`
-- kolonu trigger'a eklenmezse sessizce DEĞİŞTİRİLEBİLİR kalır. Bu yüzden aşağıda trigger
-- yeniden yazılır; entegrasyon testi (test_note_immutability.py) her `ss_*` kolonunun trigger
-- tanımında geçtiğini ve değiştirilince reddedildiğini doğrular.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- tenants: logo
------------------------------------------------------------------------------
-- Küçük bir görüntü (PNG/JPEG/SVG, en çok 512 KB). Dosya sistemi yerine veritabanında tutulur:
-- yedekle/geri yükle ile birlikte gider ve tenant silme/yedekleme tek yerde kalır.
ALTER TABLE dbo.tenants ADD
    logo_data          VARBINARY(MAX)  NULL,
    logo_content_type  NVARCHAR(50)    NULL,
    logo_updated_at    DATETIME2(0)    NULL;
GO

-- Yeni kolonlara başvuran kısıt, kolonların eklendiği batch'ten SONRA gelmelidir (derleme sırası).
ALTER TABLE dbo.tenants ADD CONSTRAINT CK_tenants_logo CHECK (
    (logo_data IS NULL AND logo_content_type IS NULL AND logo_updated_at IS NULL)
    OR
    (logo_data IS NOT NULL AND logo_updated_at IS NOT NULL
        AND logo_content_type IN ('image/png', 'image/jpeg', 'image/svg+xml')
        AND DATALENGTH(logo_data) BETWEEN 1 AND 524288)
);
GO

------------------------------------------------------------------------------
-- kartlar: iki opsiyonel alan
------------------------------------------------------------------------------
ALTER TABLE dbo.transport_jobs ADD product_code NVARCHAR(50)  NULL;   -- ürün kodu (D16)
ALTER TABLE dbo.vehicles       ADD owner_title  NVARCHAR(200) NULL;   -- taşeron/kiralık araç sahibi (D17)
GO

------------------------------------------------------------------------------
-- transport_notes: 12 yeni snapshot kolonu
------------------------------------------------------------------------------
ALTER TABLE dbo.transport_notes ADD
    ss_shipper_tax_office   NVARCHAR(100) NULL,
    ss_shipper_tax_number   NVARCHAR(11)  NULL,
    ss_shipper_email        NVARCHAR(254) NULL,
    ss_shipper_phone        NVARCHAR(30)  NULL,
    ss_receiver_tax_office  NVARCHAR(100) NULL,
    ss_receiver_tax_number  NVARCHAR(11)  NULL,
    ss_receiver_email       NVARCHAR(254) NULL,
    ss_receiver_phone       NVARCHAR(30)  NULL,
    ss_dispatch_date        DATE          NULL,      -- Fiili Sevk Tarihi
    ss_notes                NVARCHAR(1000) NULL,     -- birleşik not metni (servis üretir)
    ss_product_code         NVARCHAR(50)  NULL,
    ss_vehicle_owner_title  NVARCHAR(200) NULL;
GO

------------------------------------------------------------------------------
-- Değişmezlik trigger'ı: 004'teki liste + 12 yeni kolon
------------------------------------------------------------------------------
-- Mantık 004 ile aynıdır: eski ve yeni değerlerin INTERSECT'i boşsa (bir kolon bile farklıysa)
-- THROW. INTERSECT, NULL = NULL kabul eder; yani "NULL iken NULL kaldı" değişiklik sayılmaz
-- (yeni kolonların çoğu NULL olabilir, bu yüzden bu önemlidir).
CREATE OR ALTER TRIGGER dbo.TR_transport_notes_immutable
ON dbo.transport_notes
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE NOT EXISTS (
            SELECT i.tenant_id, i.job_id, i.series_id, i.series_code, i.sequence_number,
                   i.document_number, i.issue_date,
                   i.ss_carrier_title, i.ss_carrier_tax_office, i.ss_carrier_tax_number, i.ss_carrier_address,
                   i.ss_shipper_title, i.ss_shipper_address,
                   i.ss_shipper_tax_office, i.ss_shipper_tax_number, i.ss_shipper_email, i.ss_shipper_phone,
                   i.ss_receiver_title, i.ss_receiver_address,
                   i.ss_receiver_tax_office, i.ss_receiver_tax_number, i.ss_receiver_email, i.ss_receiver_phone,
                   i.ss_origin, i.ss_destination,
                   i.ss_vehicle_plate, i.ss_trailer_plate, i.ss_vehicle_owner_title,
                   i.ss_driver_name, i.ss_driver_identity_number,
                   i.ss_cargo_description, i.ss_quantity, i.ss_unit, i.ss_product_code,
                   i.ss_shipper_waybill_ref, i.ss_dispatch_date, i.ss_notes
            INTERSECT
            SELECT d.tenant_id, d.job_id, d.series_id, d.series_code, d.sequence_number,
                   d.document_number, d.issue_date,
                   d.ss_carrier_title, d.ss_carrier_tax_office, d.ss_carrier_tax_number, d.ss_carrier_address,
                   d.ss_shipper_title, d.ss_shipper_address,
                   d.ss_shipper_tax_office, d.ss_shipper_tax_number, d.ss_shipper_email, d.ss_shipper_phone,
                   d.ss_receiver_title, d.ss_receiver_address,
                   d.ss_receiver_tax_office, d.ss_receiver_tax_number, d.ss_receiver_email, d.ss_receiver_phone,
                   d.ss_origin, d.ss_destination,
                   d.ss_vehicle_plate, d.ss_trailer_plate, d.ss_vehicle_owner_title,
                   d.ss_driver_name, d.ss_driver_identity_number,
                   d.ss_cargo_description, d.ss_quantity, d.ss_unit, d.ss_product_code,
                   d.ss_shipper_waybill_ref, d.ss_dispatch_date, d.ss_notes
         )
    )
        THROW 50010, 'IMMUTABLE_NOTE: number, series, issue_date, job_id and ss_* columns cannot change', 1;
END
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (13, N'013_note_template_fields', 'b744086ad345d6fb73a94b90cb5dc664072f7b6dd4349e6f1265268a63dccfea');
GO

-- ===== 014_invoice_immutability.sql =====
-- =====================================================================================
-- 014_invoice_immutability.sql : DÜZENLENMİŞ FATURANIN VERİTABANI DÜZEYİNDE DONDURULMASI
-- =====================================================================================
-- Sorun: `ledger_entries` ve `transport_notes` trigger ile korunuyor, ama `invoices` ve
-- `invoice_items` korunmuyordu. Hatalı bir kod ya da elle yazılmış bir UPDATE, düzenlenmiş (ISSUED)
-- bir faturanın tutarını sessizce değiştirebilir; cari borç ile fatura toplamı birbirini
-- yalanlar. Fatura, vergi belgesine dayanak olan bir kayıttır: düzeltme "iptal + yeni fatura"dır.
--
-- Çözüm (BR-INV-06/07/09, savunma derinliği; uygulama kuralları zaten aynısını yapar):
--   * CANCELLED fatura HİÇ değişmez.
--   * Durum yalnızca ileri gider: DRAFT -> ISSUED | CANCELLED, ISSUED -> CANCELLED.
--   * ISSUED faturada müşteri, numara, tarih, dönem, para birimi, oranlar ve TÜM tutarlar donuktur.
--     Değişebilenler: `external_invoice_number` (BR-INV-09) ile iptal alanları (durum, cancelled_at,
--     cancel_reason).
--   * Kalem anlık görüntüsü (`ss_*`, tutar, irsaliye, sefer) değişmez; kalem yalnızca serbest
--     bırakılabilir (`is_active` 1 -> 0). Bırakılan kalem yeniden etkinleştirilemez.
--   * Kalem yalnızca TASLAK faturaya eklenebilir.
--
-- DİKKAT (D18'e benzer): trigger YALNIZCA saydığı kolonları korur. Faturaya yeni bir finansal kolon
-- eklenirse trigger da yeni migration'da güncellenmelidir; `test_invoice_immutability.py` her
-- kolonun ya korunduğunu ya da bilinçli olarak serbest listede olduğunu doğrular.
--
-- Hata numaraları: 50011 (fatura), 50012 (fatura kalemi). Fiziksel silme bu migration'da
-- engellenmez (uygulama zaten silmez; test temizliği kullanır).
--
-- ORM notu (OQ-14): AFTER trigger'lı tablolarda `OUTPUT` (INTO'suz) kullanılamaz; ORM modellerinde
-- `implicit_returning = False` ayarlanmıştır.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE OR ALTER TRIGGER dbo.TR_invoices_immutable
ON dbo.invoices
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- 1) İptal edilmiş fatura hiçbir şekilde değişmez.
    IF EXISTS (
        SELECT 1 FROM inserted AS i JOIN deleted AS d ON d.id = i.id
         WHERE d.status = 'CANCELLED'
    )
        THROW 50011, 'IMMUTABLE_INVOICE: a cancelled invoice cannot change', 1;

    -- 2) Durum yalnızca ileri gider.
    IF EXISTS (
        SELECT 1 FROM inserted AS i JOIN deleted AS d ON d.id = i.id
         WHERE d.status <> i.status
           AND NOT (   (d.status = 'DRAFT'  AND i.status IN ('ISSUED', 'CANCELLED'))
                    OR (d.status = 'ISSUED' AND i.status = 'CANCELLED'))
    )
        THROW 50011, 'IMMUTABLE_INVOICE: invalid status transition', 1;

    -- 3) Düzenlenmiş faturanın finansal ve kimlik kolonları donuktur.
    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE d.status = 'ISSUED'
           AND NOT EXISTS (
                SELECT i.tenant_id, i.customer_id, i.invoice_number, i.invoice_date,
                       i.period_start, i.period_end, i.currency,
                       i.subtotal, i.vat_rate, i.vat_amount,
                       i.withholding_rate, i.withholding_amount,
                       i.grand_total, i.payable_total,
                       i.issued_at, i.created_at, i.created_by
                INTERSECT
                SELECT d.tenant_id, d.customer_id, d.invoice_number, d.invoice_date,
                       d.period_start, d.period_end, d.currency,
                       d.subtotal, d.vat_rate, d.vat_amount,
                       d.withholding_rate, d.withholding_amount,
                       d.grand_total, d.payable_total,
                       d.issued_at, d.created_at, d.created_by
           )
    )
        THROW 50011, 'IMMUTABLE_INVOICE: an issued invoice cannot change amounts, customer, number or dates', 1;
END
GO

CREATE OR ALTER TRIGGER dbo.TR_invoice_items_immutable
ON dbo.invoice_items
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- Kalem anlık görüntüsü değişmez (yalnızca is_active değişebilir).
    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE NOT EXISTS (
                SELECT i.tenant_id, i.invoice_id, i.transport_note_id, i.job_id,
                       i.ss_description, i.ss_quantity, i.ss_unit, i.ss_unit_price, i.line_total,
                       i.created_at, i.created_by
                INTERSECT
                SELECT d.tenant_id, d.invoice_id, d.transport_note_id, d.job_id,
                       d.ss_description, d.ss_quantity, d.ss_unit, d.ss_unit_price, d.line_total,
                       d.created_at, d.created_by
           )
    )
        THROW 50012, 'IMMUTABLE_INVOICE_ITEM: item snapshot columns cannot change', 1;

    -- Serbest bırakılan kalem (is_active = 0) geri açılamaz; yeni kalem yeni faturayla gelir.
    IF EXISTS (
        SELECT 1 FROM inserted AS i JOIN deleted AS d ON d.id = i.id
         WHERE d.is_active = 0 AND i.is_active = 1
    )
        THROW 50012, 'IMMUTABLE_INVOICE_ITEM: a released item cannot be re-activated', 1;
END
GO

CREATE OR ALTER TRIGGER dbo.TR_invoice_items_draft_only
ON dbo.invoice_items
AFTER INSERT
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN dbo.invoices AS v ON v.tenant_id = i.tenant_id AND v.id = i.invoice_id
         WHERE v.status <> 'DRAFT'
    )
        THROW 50012, 'IMMUTABLE_INVOICE_ITEM: items can only be added to a draft invoice', 1;
END
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (14, N'014_invoice_immutability', '989a9814d27051b473fbafdad46dc4b99128a97bf798e37f697c2bc0c655888c');
GO

-- ===== 015_tenant_limits.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (15, N'015_tenant_limits', 'b5a132ea1889332f7a6de707119ac7d25145d563769e1e9bcae3a1bcfa0791c0');
GO

-- ===== 016_daily_sequence.sql =====
-- =====================================================================================
-- 016_daily_sequence.sql : İRSALİYENİN "SIRA" NUMARASI (o günün kaçıncı irsaliyesi)
-- =====================================================================================
-- Müşterinin form örneğinde "Sıra:" alanı var (OQ-29, karar 21 Kasım 2026): o gün şirketin
-- düzenlediği irsaliyelerin kaçıncısı olduğu. Kurallar:
--   * Sayım ŞİRKET GENELİNDE ve GÜN başına (issue_date = İstanbul takvim günü); koçandan bağımsızdır.
--   * İptal edilen (bozulan) irsaliye de SAYILIR: o kâğıt harcandı, boşluk görünmesin.
--   * BOŞLUKSUZ ve ÇİFTSİZ: sayaç, irsaliye numarası gibi çağıranın transaction'ında artar; iş geri
--     alınırsa sıra da geri alınır (sp_next_daily_sequence).
--   * DEĞİŞMEZ: belgenin parçasıdır; değişmezlik trigger'ına eklenir (D18).
-- Mevcut irsaliyeler (varsa) düzenlenme sırasına göre geriye dönük numaralanır.

ALTER TABLE dbo.transport_notes ADD daily_sequence INT NULL;
GO

CREATE TABLE dbo.note_daily_counters (
    tenant_id   BIGINT  NOT NULL,
    issue_date  DATE    NOT NULL,                 -- İstanbul takvim günü
    next_value  INT     NOT NULL CONSTRAINT DF_note_daily_counters_next DEFAULT 1,  -- SIRADAKİ verilecek sıra
    CONSTRAINT PK_note_daily_counters PRIMARY KEY (tenant_id, issue_date),
    CONSTRAINT FK_note_daily_counters_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id),
    CONSTRAINT CK_note_daily_counters_next CHECK (next_value >= 1)
);
GO

-- Geriye dönük numaralama (tetikleyici henüz korumadığı için güncelleme serbest).
WITH ranked AS (
    SELECT id,
           ROW_NUMBER() OVER (PARTITION BY tenant_id, issue_date ORDER BY issued_at, id) AS rn
      FROM dbo.transport_notes
)
UPDATE n SET daily_sequence = ranked.rn
  FROM dbo.transport_notes AS n
  JOIN ranked ON ranked.id = n.id;
GO

INSERT INTO dbo.note_daily_counters (tenant_id, issue_date, next_value)
SELECT tenant_id, issue_date, MAX(daily_sequence) + 1
  FROM dbo.transport_notes
 GROUP BY tenant_id, issue_date;
GO

ALTER TABLE dbo.transport_notes ALTER COLUMN daily_sequence INT NOT NULL;
GO

ALTER TABLE dbo.transport_notes ADD CONSTRAINT CK_notes_daily_sequence CHECK (daily_sequence > 0);
GO

-- Aynı şirkette aynı günde aynı sıra iki belgeye verilemez (iptal edilenler dahil).
CREATE UNIQUE INDEX UX_transport_notes_daily_sequence
    ON dbo.transport_notes (tenant_id, issue_date, daily_sequence);
GO

CREATE OR ALTER PROCEDURE dbo.sp_next_daily_sequence
    @tenant_id   BIGINT,
    @issue_date  DATE,
    @value       INT OUTPUT      -- verilen sıra buraya yazılır
AS
BEGIN
    SET NOCOUNT ON;
    -- Dışarıda transaction yoksa sıra kalıcı harcanır ve rollback ile geri alınamaz; reddet.
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_next_daily_sequence must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    -- Sayacı bir artırır, ESKİ değeri (şimdi verilen sırayı) yazar. UPDLOCK + HOLDLOCK: aynı gün
    -- için ikinci istek ilkinin bitmesini bekler; satır yoksa aralık da kilitlenir (çift ekleme olmaz).
    UPDATE dbo.note_daily_counters WITH (UPDLOCK, HOLDLOCK)
       SET next_value = next_value + 1
    OUTPUT deleted.next_value INTO @out(n)
     WHERE tenant_id = @tenant_id AND issue_date = @issue_date;

    IF NOT EXISTS (SELECT 1 FROM @out)
    BEGIN
        INSERT INTO dbo.note_daily_counters (tenant_id, issue_date, next_value)
        VALUES (@tenant_id, @issue_date, 2);
        SET @value = 1;
    END
    ELSE
        SELECT @value = n FROM @out;
END
GO

-- Değişmezlik trigger'ı: 013'teki liste + daily_sequence (D18: yeni belge kolonu korumasız kalmasın).
CREATE OR ALTER TRIGGER dbo.TR_transport_notes_immutable
ON dbo.transport_notes
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
          FROM inserted AS i
          JOIN deleted  AS d ON d.id = i.id
         WHERE NOT EXISTS (
            SELECT i.tenant_id, i.job_id, i.series_id, i.series_code, i.sequence_number,
                   i.document_number, i.issue_date, i.daily_sequence,
                   i.ss_carrier_title, i.ss_carrier_tax_office, i.ss_carrier_tax_number, i.ss_carrier_address,
                   i.ss_shipper_title, i.ss_shipper_address,
                   i.ss_shipper_tax_office, i.ss_shipper_tax_number, i.ss_shipper_email, i.ss_shipper_phone,
                   i.ss_receiver_title, i.ss_receiver_address,
                   i.ss_receiver_tax_office, i.ss_receiver_tax_number, i.ss_receiver_email, i.ss_receiver_phone,
                   i.ss_origin, i.ss_destination,
                   i.ss_vehicle_plate, i.ss_trailer_plate, i.ss_vehicle_owner_title,
                   i.ss_driver_name, i.ss_driver_identity_number,
                   i.ss_cargo_description, i.ss_quantity, i.ss_unit, i.ss_product_code,
                   i.ss_shipper_waybill_ref, i.ss_dispatch_date, i.ss_notes
            INTERSECT
            SELECT d.tenant_id, d.job_id, d.series_id, d.series_code, d.sequence_number,
                   d.document_number, d.issue_date, d.daily_sequence,
                   d.ss_carrier_title, d.ss_carrier_tax_office, d.ss_carrier_tax_number, d.ss_carrier_address,
                   d.ss_shipper_title, d.ss_shipper_address,
                   d.ss_shipper_tax_office, d.ss_shipper_tax_number, d.ss_shipper_email, d.ss_shipper_phone,
                   d.ss_receiver_title, d.ss_receiver_address,
                   d.ss_receiver_tax_office, d.ss_receiver_tax_number, d.ss_receiver_email, d.ss_receiver_phone,
                   d.ss_origin, d.ss_destination,
                   d.ss_vehicle_plate, d.ss_trailer_plate, d.ss_vehicle_owner_title,
                   d.ss_driver_name, d.ss_driver_identity_number,
                   d.ss_cargo_description, d.ss_quantity, d.ss_unit, d.ss_product_code,
                   d.ss_shipper_waybill_ref, d.ss_dispatch_date, d.ss_notes
         )
    )
        THROW 50010, 'IMMUTABLE_NOTE: number, series, issue_date, daily_sequence, job_id and ss_* columns cannot change', 1;
END
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (16, N'016_daily_sequence', 'd119c77c698b7a5c02e89343eb63ca50bffd8f504e2efc7bfd53adf481b5b237');
GO

-- ===== 017_user_token_version.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (17, N'017_user_token_version', '1dbadae2f90967465a57c40c66be47e26b7d8b006fba72949f1301398509f1b6');
GO

-- ===== 018_row_level_security.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (18, N'018_row_level_security', '8aea79d60f2cc08beea496ddcfb3acc56f94f5a27ead3f36bea80f5398ba9100');
GO

-- ===== 019_enable_row_level_security.sql =====
-- =====================================================================================
-- 019_enable_row_level_security.sql : ŞİRKET DUVARINI (RLS) AÇAR (yönerge TEN-03)
-- =====================================================================================
-- 018 politikayı KAPALI kurmuştu. Uygulama artık her transaction'da şirket etiketini yazıyor
-- (app/core/tenant_scope.py) ve şirket bilinmeden yapılan meşru işler (giriş araması, davet/
-- sıfırlama bağlantısı, betikler, migration'lar) sistem kapsamını açıkça açıyor.
--
-- Bundan sonra:
--   * Etiketsiz bir bağlantı şirket tablolarında HİÇBİR satır görmez ve yazamaz.
--   * Uygulama bir sorguda `tenant_id` filtresini unutsa bile veritabanı yalnız etiketteki şirketin
--     satırlarını döndürür; başka şirket adına satır yazılamaz.
--   * Elle sorgu (SSMS, sqlcmd) yapan yönetici önce kapsam açmalıdır:
--         EXEC sys.sp_set_session_context N'konvoy_scope', N'system';
--     ya da yalnız bir şirket için:
--         EXEC sys.sp_set_session_context N'tenant_id', 7;
--
-- ACİL KAPATMA (olay müdahale planı §9): uygulama beklenmedik biçimde boş sonuç görürse
--     ALTER SECURITY POLICY security.tenant_isolation WITH (STATE = OFF);
-- Kapatmak ikinci duvarı kaldırır, uygulamanın kendi filtresi çalışmaya devam eder. Sorun
-- giderilince yeniden açılır (STATE = ON).

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

ALTER SECURITY POLICY security.tenant_isolation WITH (STATE = ON);
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (19, N'019_enable_row_level_security', 'fb05f124c1584b97c0559863d636294c03e850a35f0f0333cf88226fb7c560ba');
GO

-- ===== 020_print_confirmation.sql =====
-- BR-PRINT-04: physical print confirmation is separate from the print request.
ALTER TABLE dbo.transport_note_events DROP CONSTRAINT CK_note_events_type;
ALTER TABLE dbo.transport_note_events WITH CHECK ADD CONSTRAINT CK_note_events_type
    CHECK (event_type IN ('ISSUED', 'PRINTED', 'REPRINTED', 'PRINT_CONFIRMED', 'CANCELLED'));
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (20, N'020_print_confirmation', 'c5af9d536c57d4f532c454b799d964e38fa5226d6c2e73a69d7e4498d852b826');
GO

-- ===== 021_integrity_gaps.sql =====
-- =====================================================================================
-- 021_integrity_gaps.sql : ÜÇ TUTARLILIK AÇIĞINI VERİTABANINDA KAPAT
-- =====================================================================================
-- Şema incelemesinde (Aralık 2026) üç kural yalnızca uygulama katmanında korunuyordu.
-- Uygulamada bir hata olursa veritabanı yanlış veriyi kabul ederdi. Bu dosya üçünü de
-- veritabanına taşır. Yöntem 006 ile aynıdır: tekrar tutulan bilgi, kaynağındaki gerçek
-- değerle bileşik FK üzerinden eşleşmek zorundadır.
--
-- 1) transport_notes.series_code  <->  note_series.series_code
--    İrsaliye, seri harfinin kopyasını taşır (benzersiz numara anahtarı için gerekli:
--    UQ_transport_notes_number = tenant + series_code + sequence_number). Ama FK yalnızca
--    series_id üzerindeydi; A koçanından alınan numara "B" serisi diye yazılabilirdi.
--    Artık (tenant_id, series_id, series_code) üçlüsü koçandaki gerçek üçlüyle eşleşmeli.
--    Yan etki (istenen): irsaliyesi olan bir koçanın seri harfi artık değiştirilemez.
--
-- 2) ledger_entries.party_id  <->  invoices.customer_id
--    Faturaya bağlı bir cari satırı (INVOICE borcu, ona ait REVERSAL, faturaya işaret eden
--    PAYMENT) faturanın müşterisinden başka bir firmanın carisine yazılabilirdi. Servis bunu
--    PAYMENT için kontrol ediyordu (customer_mismatch); veritabanı hiçbirini kontrol etmiyordu.
--    invoice_id boşsa (OPENING, bağımsız PAYMENT) SQL Server bileşik FK'yi kontrol etmez.
--
-- 3) parties : en az bir rol
--    Müşteri, gönderen ve alıcı bayraklarının üçü de 0 olan firma hiçbir yerde kullanılamaz.
--    Servis artık bunu PARTY_ROLE_REQUIRED kuralıyla 422 olarak reddeder; CHECK son savunmadır.
--
-- Mevcut veri: kısıtlar WITH CHECK (varsayılan) eklenir, yani eski satırlar da denetlenir ve
-- kısıt "trusted" olur. Aykırı satır varsa migration hata verip durur; sessizce veri değiştirmez.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- ---- 1) irsaliye seri kodu --------------------------------------------------------
-- FK hedefi olabilmek için üçlü benzersiz olmalı (id zaten benzersiz; veri reddedilmez).
ALTER TABLE dbo.note_series
    ADD CONSTRAINT UQ_note_series_tenant_id_code UNIQUE (tenant_id, id, series_code);
GO
ALTER TABLE dbo.transport_notes
    ADD CONSTRAINT FK_transport_notes_series_code
    FOREIGN KEY (tenant_id, series_id, series_code)
    REFERENCES dbo.note_series (tenant_id, id, series_code);
GO

-- ---- 2) cari satırın firması = faturanın müşterisi ---------------------------------
ALTER TABLE dbo.invoices
    ADD CONSTRAINT UQ_invoices_tenant_id_customer UNIQUE (tenant_id, id, customer_id);
GO
ALTER TABLE dbo.ledger_entries
    ADD CONSTRAINT FK_ledger_entries_invoice_party
    FOREIGN KEY (tenant_id, invoice_id, party_id)
    REFERENCES dbo.invoices (tenant_id, id, customer_id);
GO

-- ---- 3) firmanın en az bir rolü olmalı ---------------------------------------------
ALTER TABLE dbo.parties
    ADD CONSTRAINT CK_parties_role CHECK (is_customer = 1 OR is_shipper = 1 OR is_receiver = 1);
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (21, N'021_integrity_gaps', 'c406120eb0de7a6e2210b89571bf402a8180177075029afb2ada20d401f94b94');
GO

-- ===== 022_invoicing_status_sync.sql =====
-- =====================================================================================
-- 022_invoicing_status_sync.sql : SEFERİN FATURA DURUMUNU VERİTABANI GÜNCEL TUTAR
-- =====================================================================================
-- Sorun: transport_jobs.invoicing_status ("bu sefer faturalandı mı?") türetilmiş bir bilgidir.
-- Gerçek cevap fatura tablolarındadır: seferin, KESİLMİŞ (ISSUED) bir faturada AKTİF bir kalemi
-- var mı? Bu kolonu şimdiye kadar yalnızca servis güncelliyordu. Servisi atlayan bir yol (yeni bir
-- özellikte unutulan satır, elle çalıştırılan SQL) fatura tarafını değiştirip seferi eski
-- durumda bırakabilirdi. Sonuç: sefer "faturalandı" görünür, "faturaya hazır" listesine hiç
-- düşmez ve hiç faturalanmaz (sessiz gelir kaybı).
--
-- Çözüm: Tek yazar veritabanıdır. invoice_items ya da invoices değişince, etkilenen seferlerin
-- invoicing_status değeri gerçek kaynaktan yeniden hesaplanır. Servis bu kolona artık yazmaz
-- (iki yazar olsaydı, SQLAlchemy'nin row_version kilidi birbirinin değişikliğini çakışma sayardı).
--
-- Değer yalnızca gerçekten değiştiğinde yazılır: aksi hâlde row_version gereksiz yere artar ve
-- o seferi düzenleyen kullanıcı boş yere "eşzamanlı değişiklik" hatası alırdı.
--
-- Kapsam dışı (bilerek): transport_jobs.invoicing_status kolonunun DOĞRUDAN elle güncellenmesi.
-- Bunu scripts/check_derived_drift.py gece raporu yakalar. Testler durum hazırlamak için bu
-- kolonu doğrudan yazar; kolona kilit koymak onları gereksiz yere kırardı.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

-- Tek doğru tanım: sefer INVOICED <=> kesilmiş bir faturada aktif kalemi var.
-- Satır içi (inline) tablo fonksiyonu: trigger'larda CROSS APPLY ile, plan içine gömülür.
CREATE OR ALTER FUNCTION dbo.fn_job_invoicing_status (@job_id BIGINT)
RETURNS TABLE
AS
RETURN
    SELECT CASE WHEN EXISTS (
                SELECT 1
                  FROM dbo.invoice_items AS ii
                  JOIN dbo.invoices AS i ON i.id = ii.invoice_id
                 WHERE ii.job_id = @job_id AND ii.is_active = 1 AND i.status = N'ISSUED')
           THEN N'INVOICED' ELSE N'UNBILLED' END AS invoicing_status;
GO

-- Fatura kalemi eklendi, pasife alındı ya da silindi (test temizliği): etkilenen seferler.
CREATE OR ALTER TRIGGER dbo.TR_invoice_items_sync_invoicing_status
ON dbo.invoice_items
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    WITH affected AS (
        SELECT job_id FROM inserted
        UNION
        SELECT job_id FROM deleted
    )
    UPDATE j
       SET invoicing_status = s.invoicing_status,
           updated_at = SYSUTCDATETIME()
      FROM dbo.transport_jobs AS j
      JOIN affected AS a ON a.job_id = j.id
     CROSS APPLY dbo.fn_job_invoicing_status(j.id) AS s
     WHERE j.invoicing_status <> s.invoicing_status;
END
GO

-- Fatura durumu değişti (DRAFT -> ISSUED, ISSUED -> CANCELLED): o faturanın kalemlerindeki seferler.
CREATE OR ALTER TRIGGER dbo.TR_invoices_sync_invoicing_status
ON dbo.invoices
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(status) RETURN;
    WITH affected AS (
        SELECT DISTINCT ii.job_id
          FROM inserted AS i
          JOIN deleted AS d ON d.id = i.id
          JOIN dbo.invoice_items AS ii ON ii.invoice_id = i.id
         WHERE i.status <> d.status
    )
    UPDATE j
       SET invoicing_status = s.invoicing_status,
           updated_at = SYSUTCDATETIME()
      FROM dbo.transport_jobs AS j
      JOIN affected AS a ON a.job_id = j.id
     CROSS APPLY dbo.fn_job_invoicing_status(j.id) AS s
     WHERE j.invoicing_status <> s.invoicing_status;
END
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (22, N'022_invoicing_status_sync', 'a6be55ace2173fcd3f839ce7a89f83c3e3029fdcbc8270fad092eecbd8357fa2');
GO

-- ===== 023_roles_lookup.sql =====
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
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (23, N'023_roles_lookup', 'df36ce2a22c51d05a82a0dbf74d72925451b1f49616903ff601b8c4bc2a61a9d');
GO

-- ===== 024_tr_locations.sql =====
-- =====================================================================================
-- 024_tr_locations.sql : TÜRKİYE İL / İLÇE REFERANS TABLOLARI
-- =====================================================================================
-- OTOMATİK ÜRETİLDİ (backend/scripts/build_location_migration.py). ELLE DEĞİŞTİRME.
-- Kaynak: database/reference/tr_provinces_districts.csv (81 il, 973 ilçe; kaynak notu README'de).
--
-- Firma adresindeki il ve ilçe serbest yazı yerine bu listeden SEÇİLİR (025): "İstanbul",
-- "istanbul", "İST" gibi farklı yazımlar oluşamaz.
--   * provinces.code  : plaka kodu (doğal anahtar, 1-81).
--   * districts.id    : NVİ/MAKS ilçe kodu (ör. Gebze = 1338).
--   * UQ_districts_province_id: firma kartında (il, ilçe) çiftini tek FK ile bağlamak için;
--     böylece ilçe başka bir ile ait olamaz.
--   * Şirketten bağımsızdır (tenant_id yok, RLS dışında); uygulama yalnızca okur.

CREATE TABLE dbo.provinces (
    code TINYINT      NOT NULL,
    name NVARCHAR(30) NOT NULL,
    CONSTRAINT PK_provinces PRIMARY KEY (code),
    CONSTRAINT UQ_provinces_name UNIQUE (name),
    CONSTRAINT CK_provinces_code CHECK (code BETWEEN 1 AND 81)
);
GO

CREATE TABLE dbo.districts (
    id            SMALLINT     NOT NULL,
    province_code TINYINT      NOT NULL,
    name          NVARCHAR(40) NOT NULL,
    CONSTRAINT PK_districts PRIMARY KEY (id),
    CONSTRAINT FK_districts_province FOREIGN KEY (province_code) REFERENCES dbo.provinces (code),
    CONSTRAINT UQ_districts_province_name UNIQUE (province_code, name),
    CONSTRAINT UQ_districts_province_id UNIQUE (province_code, id)
);
GO

INSERT INTO dbo.provinces (code, name) VALUES
    (1, N'Adana'),
    (2, N'Adıyaman'),
    (3, N'Afyonkarahisar'),
    (4, N'Ağrı'),
    (5, N'Amasya'),
    (6, N'Ankara'),
    (7, N'Antalya'),
    (8, N'Artvin'),
    (9, N'Aydın'),
    (10, N'Balıkesir'),
    (11, N'Bilecik'),
    (12, N'Bingöl'),
    (13, N'Bitlis'),
    (14, N'Bolu'),
    (15, N'Burdur'),
    (16, N'Bursa'),
    (17, N'Çanakkale'),
    (18, N'Çankırı'),
    (19, N'Çorum'),
    (20, N'Denizli'),
    (21, N'Diyarbakır'),
    (22, N'Edirne'),
    (23, N'Elazığ'),
    (24, N'Erzincan'),
    (25, N'Erzurum'),
    (26, N'Eskişehir'),
    (27, N'Gaziantep'),
    (28, N'Giresun'),
    (29, N'Gümüşhane'),
    (30, N'Hakkari'),
    (31, N'Hatay'),
    (32, N'Isparta'),
    (33, N'Mersin'),
    (34, N'İstanbul'),
    (35, N'İzmir'),
    (36, N'Kars'),
    (37, N'Kastamonu'),
    (38, N'Kayseri'),
    (39, N'Kırklareli'),
    (40, N'Kırşehir'),
    (41, N'Kocaeli'),
    (42, N'Konya'),
    (43, N'Kütahya'),
    (44, N'Malatya'),
    (45, N'Manisa'),
    (46, N'Kahramanmaraş'),
    (47, N'Mardin'),
    (48, N'Muğla'),
    (49, N'Muş'),
    (50, N'Nevşehir'),
    (51, N'Niğde'),
    (52, N'Ordu'),
    (53, N'Rize'),
    (54, N'Sakarya'),
    (55, N'Samsun'),
    (56, N'Siirt'),
    (57, N'Sinop'),
    (58, N'Sivas'),
    (59, N'Tekirdağ'),
    (60, N'Tokat'),
    (61, N'Trabzon'),
    (62, N'Tunceli'),
    (63, N'Şanlıurfa'),
    (64, N'Uşak'),
    (65, N'Van'),
    (66, N'Yozgat'),
    (67, N'Zonguldak'),
    (68, N'Aksaray'),
    (69, N'Bayburt'),
    (70, N'Karaman'),
    (71, N'Kırıkkale'),
    (72, N'Batman'),
    (73, N'Şırnak'),
    (74, N'Bartın'),
    (75, N'Ardahan'),
    (76, N'Iğdır'),
    (77, N'Yalova'),
    (78, N'Karabük'),
    (79, N'Kilis'),
    (80, N'Osmaniye'),
    (81, N'Düzce');
GO

INSERT INTO dbo.districts (id, province_code, name) VALUES
    (1104, 1, N'Seyhan'),
    (1219, 1, N'Ceyhan'),
    (1329, 1, N'Feke'),
    (1437, 1, N'Karaisalı'),
    (1443, 1, N'Karataş'),
    (1486, 1, N'Kozan'),
    (1580, 1, N'Pozantı'),
    (1588, 1, N'Saimbeyli'),
    (1687, 1, N'Tufanbeyli'),
    (1734, 1, N'Yumurtalık'),
    (1748, 1, N'Yüreğir'),
    (1757, 1, N'Aladağ'),
    (1806, 1, N'İmamoğlu'),
    (2032, 1, N'Sarıçam'),
    (2033, 1, N'Çukurova'),
    (1105, 2, N'Merkez'),
    (1182, 2, N'Besni'),
    (1246, 2, N'Çelikhan'),
    (1347, 2, N'Gerger'),
    (1354, 2, N'Gölbaşı'),
    (1425, 2, N'Kahta'),
    (1592, 2, N'Samsat'),
    (1985, 2, N'Sincik'),
    (1989, 2, N'Tut'),
    (1108, 3, N'Merkez'),
    (1200, 3, N'Bolvadin'),
    (1239, 3, N'Çay'),
    (1267, 3, N'Dazkırı'),
    (1281, 3, N'Dinar'),
    (1306, 3, N'Emirdağ'),
    (1404, 3, N'İhsaniye'),
    (1594, 3, N'Sandıklı'),
    (1626, 3, N'Sinanpaşa'),
    (1639, 3, N'Sultandağı'),
    (1664, 3, N'Şuhut'),
    (1771, 3, N'Başmakçı'),
    (1773, 3, N'Bayat'),
    (1809, 3, N'İscehisar'),
    (1906, 3, N'Çobanlar'),
    (1923, 3, N'Evciler'),
    (1944, 3, N'Hocalar'),
    (1961, 3, N'Kızılören'),
    (1111, 4, N'Merkez'),
    (1283, 4, N'Diyadin'),
    (1287, 4, N'Doğubayazıt'),
    (1301, 4, N'Eleşkirt'),
    (1379, 4, N'Hamur'),
    (1568, 4, N'Patnos'),
    (1667, 4, N'Taşlıçay'),
    (1691, 4, N'Tutak'),
    (1134, 5, N'Merkez'),
    (1363, 5, N'Göynücek'),
    (1368, 5, N'Gümüşhacıköy'),
    (1524, 5, N'Merzifon'),
    (1641, 5, N'Suluova'),
    (1668, 5, N'Taşova'),
    (1938, 5, N'Hamamözü'),
    (1130, 6, N'Altındağ'),
    (1157, 6, N'Ayaş'),
    (1167, 6, N'Bala'),
    (1187, 6, N'Beypazarı'),
    (1227, 6, N'Çamlıdere'),
    (1231, 6, N'Çankaya'),
    (1260, 6, N'Çubuk'),
    (1302, 6, N'Elmadağ'),
    (1365, 6, N'Güdül'),
    (1387, 6, N'Haymana'),
    (1427, 6, N'Kalecik'),
    (1473, 6, N'Kızılcahamam'),
    (1539, 6, N'Nallıhan'),
    (1578, 6, N'Polatlı'),
    (1658, 6, N'Şereflikoçhisar'),
    (1723, 6, N'Yenimahalle'),
    (1744, 6, N'Gölbaşı'),
    (1745, 6, N'Keçiören'),
    (1746, 6, N'Mamak'),
    (1747, 6, N'Sincan'),
    (1815, 6, N'Kahramankazan'),
    (1872, 6, N'Akyurt'),
    (1922, 6, N'Etimesgut'),
    (1924, 6, N'Evren'),
    (2034, 6, N'Pursaklar'),
    (1121, 7, N'Akseki'),
    (1126, 7, N'Alanya'),
    (1303, 7, N'Elmalı'),
    (1333, 7, N'Finike'),
    (1337, 7, N'Gazipaşa'),
    (1370, 7, N'Gündoğmuş'),
    (1451, 7, N'Kaş'),
    (1483, 7, N'Korkuteli'),
    (1492, 7, N'Kumluca'),
    (1512, 7, N'Manavgat'),
    (1616, 7, N'Serik'),
    (1811, 7, N'Demre'),
    (1946, 7, N'İbradı'),
    (1959, 7, N'Kemer'),
    (2035, 7, N'Aksu'),
    (2036, 7, N'Döşemealtı'),
    (2037, 7, N'Kepez'),
    (2038, 7, N'Konyaaltı'),
    (2039, 7, N'Muratpaşa'),
    (1145, 8, N'Ardanuç'),
    (1147, 8, N'Arhavi'),
    (1152, 8, N'Merkez'),
    (1202, 8, N'Borçka'),
    (1395, 8, N'Hopa'),
    (1653, 8, N'Şavşat'),
    (1736, 8, N'Yusufeli'),
    (1828, 8, N'Murgul'),
    (2105, 8, N'Kemalpaşa'),
    (1206, 9, N'Bozdoğan'),
    (1256, 9, N'Çine'),
    (1348, 9, N'Germencik'),
    (1435, 9, N'Karacasu'),
    (1479, 9, N'Koçarlı'),
    (1497, 9, N'Kuşadası'),
    (1498, 9, N'Kuyucak'),
    (1542, 9, N'Nazilli'),
    (1637, 9, N'Söke'),
    (1640, 9, N'Sultanhisar'),
    (1724, 9, N'Yenipazar'),
    (1781, 9, N'Buharkent'),
    (1807, 9, N'İncirliova'),
    (1957, 9, N'Karpuzlu'),
    (1968, 9, N'Köşk'),
    (2000, 9, N'Didim'),
    (2076, 9, N'Efeler'),
    (1161, 10, N'Ayvalık'),
    (1169, 10, N'Balya'),
    (1171, 10, N'Bandırma'),
    (1191, 10, N'Bigadiç'),
    (1216, 10, N'Burhaniye'),
    (1291, 10, N'Dursunbey'),
    (1294, 10, N'Edremit'),
    (1310, 10, N'Erdek'),
    (1360, 10, N'Gönen'),
    (1384, 10, N'Havran'),
    (1418, 10, N'İvrindi'),
    (1462, 10, N'Kepsut'),
    (1514, 10, N'Manyas'),
    (1608, 10, N'Savaştepe'),
    (1619, 10, N'Sındırgı'),
    (1644, 10, N'Susurluk'),
    (1824, 10, N'Marmara'),
    (1928, 10, N'Gömeç'),
    (2077, 10, N'Altıeylül'),
    (2078, 10, N'Karesi'),
    (1192, 11, N'Merkez'),
    (1210, 11, N'Bozüyük'),
    (1359, 11, N'Gölpazarı'),
    (1559, 11, N'Osmaneli'),
    (1571, 11, N'Pazaryeri'),
    (1636, 11, N'Söğüt'),
    (1857, 11, N'Yenipazar'),
    (1948, 11, N'İnhisar'),
    (1193, 12, N'Merkez'),
    (1344, 12, N'Genç'),
    (1446, 12, N'Karlıova'),
    (1475, 12, N'Kiğı'),
    (1633, 12, N'Solhan'),
    (1750, 12, N'Adaklı'),
    (1855, 12, N'Yayladere'),
    (1996, 12, N'Yedisu'),
    (1106, 13, N'Adilcevaz'),
    (1112, 13, N'Ahlat'),
    (1196, 13, N'Merkez'),
    (1394, 13, N'Hizan'),
    (1537, 13, N'Mutki'),
    (1669, 13, N'Tatvan'),
    (1798, 13, N'Güroymak'),
    (1199, 14, N'Merkez'),
    (1346, 14, N'Gerede'),
    (1364, 14, N'Göynük'),
    (1466, 14, N'Kıbrıscık'),
    (1522, 14, N'Mengen'),
    (1531, 14, N'Mudurnu'),
    (1610, 14, N'Seben'),
    (1916, 14, N'Dörtdivan'),
    (1997, 14, N'Yeniçağa'),
    (1109, 15, N'Ağlasun'),
    (1211, 15, N'Bucak'),
    (1215, 15, N'Merkez'),
    (1357, 15, N'Gölhisar'),
    (1672, 15, N'Tefenni'),
    (1728, 15, N'Yeşilova'),
    (1813, 15, N'Karamanlı'),
    (1816, 15, N'Kemer'),
    (1874, 15, N'Altınyayla'),
    (1899, 15, N'Çavdır'),
    (1903, 15, N'Çeltikçi'),
    (1343, 16, N'Gemlik'),
    (1411, 16, N'İnegöl'),
    (1420, 16, N'İznik'),
    (1434, 16, N'Karacabey'),
    (1457, 16, N'Keles'),
    (1530, 16, N'Mudanya'),
    (1535, 16, N'Mustafakemalpaşa'),
    (1553, 16, N'Orhaneli'),
    (1554, 16, N'Orhangazi'),
    (1725, 16, N'Yenişehir');
GO

INSERT INTO dbo.districts (id, province_code, name) VALUES
    (1783, 16, N'Büyükorhan'),
    (1799, 16, N'Harmancık'),
    (1829, 16, N'Nilüfer'),
    (1832, 16, N'Osmangazi'),
    (1859, 16, N'Yıldırım'),
    (1935, 16, N'Gürsu'),
    (1960, 16, N'Kestel'),
    (1160, 17, N'Ayvacık'),
    (1180, 17, N'Bayramiç'),
    (1190, 17, N'Biga'),
    (1205, 17, N'Bozcaada'),
    (1229, 17, N'Çan'),
    (1230, 17, N'Merkez'),
    (1293, 17, N'Eceabat'),
    (1326, 17, N'Ezine'),
    (1340, 17, N'Gelibolu'),
    (1408, 17, N'Gökçeada'),
    (1503, 17, N'Lapseki'),
    (1722, 17, N'Yenice'),
    (1232, 18, N'Merkez'),
    (1248, 18, N'Çerkeş'),
    (1300, 18, N'Eldivan'),
    (1399, 18, N'Ilgaz'),
    (1494, 18, N'Kurşunlu'),
    (1555, 18, N'Orta'),
    (1649, 18, N'Şabanözü'),
    (1718, 18, N'Yapraklı'),
    (1765, 18, N'Atkaracalar'),
    (1817, 18, N'Kızılırmak'),
    (1885, 18, N'Bayramören'),
    (1963, 18, N'Korgun'),
    (1124, 19, N'Alaca'),
    (1177, 19, N'Bayat'),
    (1259, 19, N'Merkez'),
    (1414, 19, N'İskilip'),
    (1445, 19, N'Kargı'),
    (1520, 19, N'Mecitözü'),
    (1556, 19, N'Ortaköy'),
    (1558, 19, N'Osmancık'),
    (1642, 19, N'Sungurlu'),
    (1778, 19, N'Boğazkale'),
    (1850, 19, N'Uğurludağ'),
    (1911, 19, N'Dodurga'),
    (1972, 19, N'Laçin'),
    (1976, 19, N'Oğuzlar'),
    (1102, 20, N'Acıpayam'),
    (1214, 20, N'Buldan'),
    (1224, 20, N'Çal'),
    (1226, 20, N'Çameli'),
    (1233, 20, N'Çardak'),
    (1257, 20, N'Çivril'),
    (1371, 20, N'Güney'),
    (1426, 20, N'Kale'),
    (1597, 20, N'Sarayköy'),
    (1670, 20, N'Tavas'),
    (1769, 20, N'Babadağ'),
    (1774, 20, N'Bekilli'),
    (1803, 20, N'Honaz'),
    (1840, 20, N'Serinhisar'),
    (1871, 20, N'Pamukkale'),
    (1881, 20, N'Baklan'),
    (1888, 20, N'Beyağaç'),
    (1889, 20, N'Bozkurt'),
    (2079, 20, N'Merkezefendi'),
    (1195, 21, N'Bismil'),
    (1249, 21, N'Çermik'),
    (1253, 21, N'Çınar'),
    (1263, 21, N'Çüngüş'),
    (1278, 21, N'Dicle'),
    (1315, 21, N'Ergani'),
    (1381, 21, N'Hani'),
    (1389, 21, N'Hazro'),
    (1490, 21, N'Kulp'),
    (1504, 21, N'Lice'),
    (1624, 21, N'Silvan'),
    (1791, 21, N'Eğil'),
    (1962, 21, N'Kocaköy'),
    (2040, 21, N'Bağlar'),
    (2041, 21, N'Kayapınar'),
    (2042, 21, N'Sur'),
    (2043, 21, N'Yenişehir'),
    (1295, 22, N'Merkez'),
    (1307, 22, N'Enez'),
    (1385, 22, N'Havsa'),
    (1412, 22, N'İpsala'),
    (1464, 22, N'Keşan'),
    (1502, 22, N'Lalapaşa'),
    (1523, 22, N'Meriç'),
    (1705, 22, N'Uzunköprü'),
    (1988, 22, N'Süloğlu'),
    (1110, 23, N'Ağın'),
    (1173, 23, N'Baskil'),
    (1298, 23, N'Merkez'),
    (1438, 23, N'Karakoçan'),
    (1455, 23, N'Keban'),
    (1506, 23, N'Maden'),
    (1566, 23, N'Palu'),
    (1631, 23, N'Sivrice'),
    (1762, 23, N'Arıcak'),
    (1820, 23, N'Kovancılar'),
    (1873, 23, N'Alacakaya'),
    (1243, 24, N'Çayırlı'),
    (1318, 24, N'Merkez'),
    (1406, 24, N'İliç'),
    (1459, 24, N'Kemah'),
    (1460, 24, N'Kemaliye'),
    (1583, 24, N'Refahiye'),
    (1675, 24, N'Tercan'),
    (1853, 24, N'Üzümlü'),
    (1977, 24, N'Otlukbeli'),
    (1153, 25, N'Aşkale'),
    (1235, 25, N'Çat'),
    (1392, 25, N'Hınıs'),
    (1396, 25, N'Horasan'),
    (1416, 25, N'İspir'),
    (1444, 25, N'Karayazı'),
    (1540, 25, N'Narman'),
    (1550, 25, N'Oltu'),
    (1551, 25, N'Olur'),
    (1567, 25, N'Pasinler'),
    (1657, 25, N'Şenkaya'),
    (1674, 25, N'Tekman'),
    (1683, 25, N'Tortum'),
    (1812, 25, N'Karaçoban'),
    (1851, 25, N'Uzundere'),
    (1865, 25, N'Pazaryolu'),
    (1945, 25, N'Aziziye'),
    (1967, 25, N'Köprüköy'),
    (2044, 25, N'Palandöken'),
    (2045, 25, N'Yakutiye'),
    (1255, 26, N'Çifteler'),
    (1508, 26, N'Mahmudiye'),
    (1527, 26, N'Mihalıççık'),
    (1599, 26, N'Sarıcakaya'),
    (1618, 26, N'Seyitgazi'),
    (1632, 26, N'Sivrihisar'),
    (1759, 26, N'Alpu'),
    (1777, 26, N'Beylikova'),
    (1808, 26, N'İnönü'),
    (1934, 26, N'Günyüzü'),
    (1939, 26, N'Han'),
    (1973, 26, N'Mihalgazi'),
    (2046, 26, N'Odunpazarı'),
    (2047, 26, N'Tepebaşı'),
    (1139, 27, N'Araban'),
    (1415, 27, N'İslahiye'),
    (1546, 27, N'Nizip'),
    (1549, 27, N'Oğuzeli'),
    (1720, 27, N'Yavuzeli'),
    (1841, 27, N'Şahinbey'),
    (1844, 27, N'Şehitkamil'),
    (1956, 27, N'Karkamış'),
    (1974, 27, N'Nurdağı'),
    (1133, 28, N'Alucra'),
    (1212, 28, N'Bulancak'),
    (1272, 28, N'Dereli'),
    (1320, 28, N'Espiye'),
    (1324, 28, N'Eynesil'),
    (1352, 28, N'Merkez'),
    (1361, 28, N'Görele'),
    (1465, 28, N'Keşap'),
    (1654, 28, N'Şebinkarahisar'),
    (1678, 28, N'Tirebolu'),
    (1837, 28, N'Piraziz'),
    (1854, 28, N'Yağlıdere'),
    (1893, 28, N'Çamoluk'),
    (1894, 28, N'Çanakçı'),
    (1912, 28, N'Doğankent'),
    (1930, 28, N'Güce'),
    (1369, 29, N'Merkez'),
    (1458, 29, N'Kelkit'),
    (1660, 29, N'Şiran'),
    (1684, 29, N'Torul'),
    (1822, 29, N'Köse'),
    (1971, 29, N'Kürtün'),
    (1261, 30, N'Çukurca'),
    (1377, 30, N'Merkez'),
    (1656, 30, N'Şemdinli'),
    (1737, 30, N'Yüksekova'),
    (2107, 30, N'Derecik'),
    (1131, 31, N'Altınözü'),
    (1289, 31, N'Dörtyol'),
    (1382, 31, N'Hassa'),
    (1413, 31, N'İskenderun'),
    (1468, 31, N'Kırıkhan'),
    (1585, 31, N'Reyhanlı'),
    (1591, 31, N'Samandağ'),
    (1721, 31, N'Yayladağı'),
    (1792, 31, N'Erzin'),
    (1887, 31, N'Belen'),
    (1970, 31, N'Kumlu'),
    (2080, 31, N'Antakya'),
    (2081, 31, N'Arsuz'),
    (2082, 31, N'Defne'),
    (2083, 31, N'Payas'),
    (1154, 32, N'Atabey'),
    (1297, 32, N'Eğirdir'),
    (1341, 32, N'Gelendost'),
    (1401, 32, N'Merkez'),
    (1456, 32, N'Keçiborlu');
GO

INSERT INTO dbo.districts (id, province_code, name) VALUES
    (1615, 32, N'Senirkent'),
    (1648, 32, N'Sütçüler'),
    (1651, 32, N'Şarkikaraağaç'),
    (1699, 32, N'Uluborlu'),
    (1717, 32, N'Yalvaç'),
    (1755, 32, N'Aksu'),
    (1929, 32, N'Gönen'),
    (2001, 32, N'Yenişarbademli'),
    (1135, 33, N'Anamur'),
    (1311, 33, N'Erdemli'),
    (1366, 33, N'Gülnar'),
    (1536, 33, N'Mut'),
    (1621, 33, N'Silifke'),
    (1665, 33, N'Tarsus'),
    (1766, 33, N'Aydıncık'),
    (1779, 33, N'Bozyazı'),
    (1892, 33, N'Çamlıyayla'),
    (2064, 33, N'Akdeniz'),
    (2065, 33, N'Mezitli'),
    (2066, 33, N'Toroslar'),
    (2067, 33, N'Yenişehir'),
    (1103, 34, N'Adalar'),
    (1166, 34, N'Bakırköy'),
    (1183, 34, N'Beşiktaş'),
    (1185, 34, N'Beykoz'),
    (1186, 34, N'Beyoğlu'),
    (1237, 34, N'Çatalca'),
    (1325, 34, N'Eyüpsultan'),
    (1327, 34, N'Fatih'),
    (1336, 34, N'Gaziosmanpaşa'),
    (1421, 34, N'Kadıköy'),
    (1449, 34, N'Kartal'),
    (1604, 34, N'Sarıyer'),
    (1622, 34, N'Silivri'),
    (1659, 34, N'Şile'),
    (1663, 34, N'Şişli'),
    (1708, 34, N'Üsküdar'),
    (1739, 34, N'Zeytinburnu'),
    (1782, 34, N'Büyükçekmece'),
    (1810, 34, N'Kağıthane'),
    (1823, 34, N'Küçükçekmece'),
    (1835, 34, N'Pendik'),
    (1852, 34, N'Ümraniye'),
    (1886, 34, N'Bayrampaşa'),
    (2003, 34, N'Avcılar'),
    (2004, 34, N'Bağcılar'),
    (2005, 34, N'Bahçelievler'),
    (2010, 34, N'Güngören'),
    (2012, 34, N'Maltepe'),
    (2014, 34, N'Sultanbeyli'),
    (2015, 34, N'Tuzla'),
    (2016, 34, N'Esenler'),
    (2048, 34, N'Arnavutköy'),
    (2049, 34, N'Ataşehir'),
    (2050, 34, N'Başakşehir'),
    (2051, 34, N'Beylikdüzü'),
    (2052, 34, N'Çekmeköy'),
    (2053, 34, N'Esenyurt'),
    (2054, 34, N'Sancaktepe'),
    (2055, 34, N'Sultangazi'),
    (1128, 35, N'Aliağa'),
    (1178, 35, N'Bayındır'),
    (1181, 35, N'Bergama'),
    (1203, 35, N'Bornova'),
    (1251, 35, N'Çeşme'),
    (1280, 35, N'Dikili'),
    (1334, 35, N'Foça'),
    (1432, 35, N'Karaburun'),
    (1448, 35, N'Karşıyaka'),
    (1461, 35, N'Kemalpaşa'),
    (1467, 35, N'Kınık'),
    (1477, 35, N'Kiraz'),
    (1521, 35, N'Menemen'),
    (1563, 35, N'Ödemiş'),
    (1611, 35, N'Seferihisar'),
    (1612, 35, N'Selçuk'),
    (1677, 35, N'Tire'),
    (1682, 35, N'Torbalı'),
    (1703, 35, N'Urla'),
    (1776, 35, N'Beydağ'),
    (1780, 35, N'Buca'),
    (1819, 35, N'Konak'),
    (1826, 35, N'Menderes'),
    (2006, 35, N'Balçova'),
    (2007, 35, N'Çiğli'),
    (2009, 35, N'Gaziemir'),
    (2013, 35, N'Narlıdere'),
    (2018, 35, N'Güzelbahçe'),
    (2056, 35, N'Bayraklı'),
    (2057, 35, N'Karabağlar'),
    (1149, 36, N'Arpaçay'),
    (1279, 36, N'Digor'),
    (1424, 36, N'Kağızman'),
    (1447, 36, N'Merkez'),
    (1601, 36, N'Sarıkamış'),
    (1614, 36, N'Selim'),
    (1645, 36, N'Susuz'),
    (1756, 36, N'Akyaka'),
    (1101, 37, N'Abana'),
    (1140, 37, N'Araç'),
    (1162, 37, N'Azdavay'),
    (1208, 37, N'Bozkurt'),
    (1221, 37, N'Cide'),
    (1238, 37, N'Çatalzeytin'),
    (1264, 37, N'Daday'),
    (1277, 37, N'Devrekani'),
    (1410, 37, N'İnebolu'),
    (1450, 37, N'Merkez'),
    (1499, 37, N'Küre'),
    (1666, 37, N'Taşköprü'),
    (1685, 37, N'Tosya'),
    (1805, 37, N'İhsangazi'),
    (1836, 37, N'Pınarbaşı'),
    (1845, 37, N'Şenpazar'),
    (1867, 37, N'Ağlı'),
    (1915, 37, N'Doğanyurt'),
    (1940, 37, N'Hanönü'),
    (1984, 37, N'Seydiler'),
    (1218, 38, N'Bünyan'),
    (1275, 38, N'Develi'),
    (1330, 38, N'Felahiye'),
    (1409, 38, N'İncesu'),
    (1576, 38, N'Pınarbaşı'),
    (1603, 38, N'Sarıoğlan'),
    (1605, 38, N'Sarız'),
    (1680, 38, N'Tomarza'),
    (1715, 38, N'Yahyalı'),
    (1727, 38, N'Yeşilhisar'),
    (1752, 38, N'Akkışla'),
    (1846, 38, N'Talas'),
    (1863, 38, N'Kocasinan'),
    (1864, 38, N'Melikgazi'),
    (1936, 38, N'Hacılar'),
    (1978, 38, N'Özvatan'),
    (1163, 39, N'Babaeski'),
    (1270, 39, N'Demirköy'),
    (1471, 39, N'Merkez'),
    (1480, 39, N'Kofçaz'),
    (1505, 39, N'Lüleburgaz'),
    (1572, 39, N'Pehlivanköy'),
    (1577, 39, N'Pınarhisar'),
    (1714, 39, N'Vize'),
    (1254, 40, N'Çiçekdağı'),
    (1429, 40, N'Kaman'),
    (1472, 40, N'Merkez'),
    (1529, 40, N'Mucur'),
    (1754, 40, N'Akpınar'),
    (1869, 40, N'Akçakent'),
    (1890, 40, N'Boztepe'),
    (1338, 41, N'Gebze'),
    (1355, 41, N'Gölcük'),
    (1430, 41, N'Kandıra'),
    (1440, 41, N'Karamürsel'),
    (1821, 41, N'Körfez'),
    (2030, 41, N'Derince'),
    (2058, 41, N'Başiskele'),
    (2059, 41, N'Çayırova'),
    (2060, 41, N'Darıca'),
    (2061, 41, N'Dilovası'),
    (2062, 41, N'İzmit'),
    (2063, 41, N'Kartepe'),
    (1122, 42, N'Akşehir'),
    (1188, 42, N'Beyşehir'),
    (1207, 42, N'Bozkır'),
    (1222, 42, N'Cihanbeyli'),
    (1262, 42, N'Çumra'),
    (1285, 42, N'Doğanhisar'),
    (1312, 42, N'Ereğli'),
    (1375, 42, N'Hadim'),
    (1400, 42, N'Ilgın'),
    (1422, 42, N'Kadınhanı'),
    (1441, 42, N'Karapınar'),
    (1491, 42, N'Kulu'),
    (1598, 42, N'Sarayönü'),
    (1617, 42, N'Seydişehir'),
    (1735, 42, N'Yunak'),
    (1753, 42, N'Akören'),
    (1760, 42, N'Altınekin'),
    (1789, 42, N'Derebucak'),
    (1804, 42, N'Hüyük'),
    (1814, 42, N'Karatay'),
    (1827, 42, N'Meram'),
    (1839, 42, N'Selçuklu'),
    (1848, 42, N'Taşkent'),
    (1868, 42, N'Ahırlı'),
    (1902, 42, N'Çeltik'),
    (1907, 42, N'Derbent'),
    (1920, 42, N'Emirgazi'),
    (1933, 42, N'Güneysınır'),
    (1937, 42, N'Halkapınar'),
    (1990, 42, N'Tuzlukçu'),
    (1994, 42, N'Yalıhüyük'),
    (1132, 43, N'Altıntaş'),
    (1288, 43, N'Domaniç'),
    (1304, 43, N'Emet'),
    (1339, 43, N'Gediz'),
    (1500, 43, N'Merkez'),
    (1625, 43, N'Simav'),
    (1671, 43, N'Tavşanlı'),
    (1764, 43, N'Aslanapa');
GO

INSERT INTO dbo.districts (id, province_code, name) VALUES
    (1790, 43, N'Dumlupınar'),
    (1802, 43, N'Hisarcık'),
    (1843, 43, N'Şaphane'),
    (1898, 43, N'Çavdarhisar'),
    (1979, 43, N'Pazarlar'),
    (1114, 44, N'Akçadağ'),
    (1143, 44, N'Arapgir'),
    (1148, 44, N'Arguvan'),
    (1265, 44, N'Darende'),
    (1286, 44, N'Doğanşehir'),
    (1390, 44, N'Hekimhan'),
    (1582, 44, N'Pütürge'),
    (1729, 44, N'Yeşilyurt'),
    (1772, 44, N'Battalgazi'),
    (1914, 44, N'Doğanyol'),
    (1953, 44, N'Kale'),
    (1969, 44, N'Kuluncak'),
    (1995, 44, N'Yazıhan'),
    (1118, 45, N'Akhisar'),
    (1127, 45, N'Alaşehir'),
    (1269, 45, N'Demirci'),
    (1362, 45, N'Gördes'),
    (1470, 45, N'Kırkağaç'),
    (1489, 45, N'Kula'),
    (1590, 45, N'Salihli'),
    (1600, 45, N'Sarıgöl'),
    (1606, 45, N'Saruhanlı'),
    (1613, 45, N'Selendi'),
    (1634, 45, N'Soma'),
    (1689, 45, N'Turgutlu'),
    (1751, 45, N'Ahmetli'),
    (1793, 45, N'Gölmarmara'),
    (1965, 45, N'Köprübaşı'),
    (2086, 45, N'Şehzadeler'),
    (2087, 45, N'Yunusemre'),
    (1107, 46, N'Afşin'),
    (1136, 46, N'Andırın'),
    (1299, 46, N'Elbistan'),
    (1353, 46, N'Göksun'),
    (1570, 46, N'Pazarcık'),
    (1694, 46, N'Türkoğlu'),
    (1785, 46, N'Çağlayancerit'),
    (1919, 46, N'Ekinözü'),
    (1975, 46, N'Nurhak'),
    (2084, 46, N'Dulkadiroğlu'),
    (2085, 46, N'Onikişubat'),
    (1273, 47, N'Derik'),
    (1474, 47, N'Kızıltepe'),
    (1519, 47, N'Mazıdağı'),
    (1526, 47, N'Midyat'),
    (1547, 47, N'Nusaybin'),
    (1564, 47, N'Ömerli'),
    (1609, 47, N'Savur'),
    (1787, 47, N'Dargeçit'),
    (2002, 47, N'Yeşilli'),
    (2088, 47, N'Artuklu'),
    (1197, 48, N'Bodrum'),
    (1266, 48, N'Datça'),
    (1331, 48, N'Fethiye'),
    (1488, 48, N'Köyceğiz'),
    (1517, 48, N'Marmaris'),
    (1528, 48, N'Milas'),
    (1695, 48, N'Ula'),
    (1719, 48, N'Yatağan'),
    (1742, 48, N'Dalaman'),
    (1831, 48, N'Ortaca'),
    (1958, 48, N'Kavaklıdere'),
    (2089, 48, N'Menteşe'),
    (2090, 48, N'Seydikemer'),
    (1213, 49, N'Bulanık'),
    (1510, 49, N'Malazgirt'),
    (1534, 49, N'Merkez'),
    (1711, 49, N'Varto'),
    (1801, 49, N'Hasköy'),
    (1964, 49, N'Korkut'),
    (1155, 50, N'Avanos'),
    (1274, 50, N'Derinkuyu'),
    (1367, 50, N'Gülşehir'),
    (1374, 50, N'Hacıbektaş'),
    (1485, 50, N'Kozaklı'),
    (1543, 50, N'Merkez'),
    (1707, 50, N'Ürgüp'),
    (1749, 50, N'Acıgöl'),
    (1201, 51, N'Bor'),
    (1225, 51, N'Çamardı'),
    (1544, 51, N'Merkez'),
    (1700, 51, N'Ulukışla'),
    (1876, 51, N'Altunhisar'),
    (1904, 51, N'Çiftlik'),
    (1119, 52, N'Akkuş'),
    (1158, 52, N'Aybastı'),
    (1328, 52, N'Fatsa'),
    (1358, 52, N'Gölköy'),
    (1482, 52, N'Korgan'),
    (1493, 52, N'Kumru'),
    (1525, 52, N'Mesudiye'),
    (1573, 52, N'Perşembe'),
    (1696, 52, N'Ulubey'),
    (1706, 52, N'Ünye'),
    (1795, 52, N'Gülyalı'),
    (1797, 52, N'Gürgentepe'),
    (1891, 52, N'Çamaş'),
    (1897, 52, N'Çatalpınar'),
    (1900, 52, N'Çaybaşı'),
    (1947, 52, N'İkizce'),
    (1950, 52, N'Kabadüz'),
    (1951, 52, N'Kabataş'),
    (2103, 52, N'Altınordu'),
    (1146, 53, N'Ardeşen'),
    (1228, 53, N'Çamlıhemşin'),
    (1241, 53, N'Çayeli'),
    (1332, 53, N'Fındıklı'),
    (1405, 53, N'İkizdere'),
    (1428, 53, N'Kalkandere'),
    (1569, 53, N'Pazar'),
    (1586, 53, N'Merkez'),
    (1796, 53, N'Güneysu'),
    (1908, 53, N'Derepazarı'),
    (1943, 53, N'Hemşin'),
    (1949, 53, N'İyidere'),
    (1123, 54, N'Akyazı'),
    (1351, 54, N'Geyve'),
    (1391, 54, N'Hendek'),
    (1442, 54, N'Karasu'),
    (1453, 54, N'Kaynarca'),
    (1595, 54, N'Sapanca'),
    (1818, 54, N'Kocaali'),
    (1833, 54, N'Pamukova'),
    (1847, 54, N'Taraklı'),
    (1925, 54, N'Ferizli'),
    (1955, 54, N'Karapürçek'),
    (1986, 54, N'Söğütlü'),
    (2068, 54, N'Adapazarı'),
    (2069, 54, N'Arifiye'),
    (2070, 54, N'Erenler'),
    (2071, 54, N'Serdivan'),
    (1125, 55, N'Alaçam'),
    (1164, 55, N'Bafra'),
    (1234, 55, N'Çarşamba'),
    (1386, 55, N'Havza'),
    (1452, 55, N'Kavak'),
    (1501, 55, N'Ladik'),
    (1676, 55, N'Terme'),
    (1712, 55, N'Vezirköprü'),
    (1763, 55, N'Asarcık'),
    (1830, 55, N'19 Mayıs'),
    (1838, 55, N'Salıpazarı'),
    (1849, 55, N'Tekkeköy'),
    (1879, 55, N'Ayvacık'),
    (1993, 55, N'Yakakent'),
    (2072, 55, N'Atakum'),
    (2073, 55, N'Canik'),
    (2074, 55, N'İlkadım'),
    (1179, 56, N'Baykan'),
    (1317, 56, N'Eruh'),
    (1495, 56, N'Kurtalan'),
    (1575, 56, N'Pervari'),
    (1620, 56, N'Merkez'),
    (1662, 56, N'Şirvan'),
    (1878, 56, N'Tillo'),
    (1156, 57, N'Ayancık'),
    (1204, 57, N'Boyabat'),
    (1290, 57, N'Durağan'),
    (1314, 57, N'Erfelek'),
    (1349, 57, N'Gerze'),
    (1627, 57, N'Merkez'),
    (1693, 57, N'Türkeli'),
    (1910, 57, N'Dikmen'),
    (1981, 57, N'Saraydüzü'),
    (1282, 58, N'Divriği'),
    (1342, 58, N'Gemerek'),
    (1373, 58, N'Gürün'),
    (1376, 58, N'Hafik'),
    (1407, 58, N'İmranlı'),
    (1431, 58, N'Kangal'),
    (1484, 58, N'Koyulhisar'),
    (1628, 58, N'Merkez'),
    (1646, 58, N'Suşehri'),
    (1650, 58, N'Şarkışla'),
    (1731, 58, N'Yıldızeli'),
    (1738, 58, N'Zara'),
    (1870, 58, N'Akıncılar'),
    (1875, 58, N'Altınyayla'),
    (1913, 58, N'Doğanşar'),
    (1927, 58, N'Gölova'),
    (1991, 58, N'Ulaş'),
    (1250, 59, N'Çerkezköy'),
    (1258, 59, N'Çorlu'),
    (1388, 59, N'Hayrabolu'),
    (1511, 59, N'Malkara'),
    (1538, 59, N'Muratlı'),
    (1596, 59, N'Saray'),
    (1652, 59, N'Şarköy'),
    (1825, 59, N'Marmaraereğlisi'),
    (2094, 59, N'Ergene'),
    (2095, 59, N'Kapaklı'),
    (2096, 59, N'Süleymanpaşa'),
    (1129, 60, N'Almus'),
    (1151, 60, N'Artova'),
    (1308, 60, N'Erbaa');
GO

INSERT INTO dbo.districts (id, province_code, name) VALUES
    (1545, 60, N'Niksar'),
    (1584, 60, N'Reşadiye'),
    (1679, 60, N'Merkez'),
    (1690, 60, N'Turhal'),
    (1740, 60, N'Zile'),
    (1834, 60, N'Pazar'),
    (1858, 60, N'Yeşilyurt'),
    (1883, 60, N'Başçiftlik'),
    (1987, 60, N'Sulusaray'),
    (1113, 61, N'Akçaabat'),
    (1141, 61, N'Araklı'),
    (1150, 61, N'Arsin'),
    (1244, 61, N'Çaykara'),
    (1507, 61, N'Maçka'),
    (1548, 61, N'Of'),
    (1647, 61, N'Sürmene'),
    (1681, 61, N'Tonya'),
    (1709, 61, N'Vakfıkebir'),
    (1732, 61, N'Yomra'),
    (1775, 61, N'Beşikdüzü'),
    (1842, 61, N'Şalpazarı'),
    (1896, 61, N'Çarşıbaşı'),
    (1909, 61, N'Dernekpazarı'),
    (1917, 61, N'Düzköy'),
    (1942, 61, N'Hayrat'),
    (1966, 61, N'Köprübaşı'),
    (2097, 61, N'Ortahisar'),
    (1247, 62, N'Çemişgezek'),
    (1397, 62, N'Hozat'),
    (1518, 62, N'Mazgirt'),
    (1541, 62, N'Nazımiye'),
    (1562, 62, N'Ovacık'),
    (1574, 62, N'Pertek'),
    (1581, 62, N'Pülümür'),
    (1688, 62, N'Merkez'),
    (1115, 63, N'Akçakale'),
    (1194, 63, N'Birecik'),
    (1209, 63, N'Bozova'),
    (1220, 63, N'Ceylanpınar'),
    (1378, 63, N'Halfeti'),
    (1393, 63, N'Hilvan'),
    (1630, 63, N'Siverek'),
    (1643, 63, N'Suruç'),
    (1713, 63, N'Viranşehir'),
    (1800, 63, N'Harran'),
    (2091, 63, N'Eyyübiye'),
    (2092, 63, N'Haliliye'),
    (2093, 63, N'Karaköprü'),
    (1170, 64, N'Banaz'),
    (1323, 64, N'Eşme'),
    (1436, 64, N'Karahallı'),
    (1629, 64, N'Sivaslı'),
    (1697, 64, N'Ulubey'),
    (1704, 64, N'Merkez'),
    (1175, 65, N'Başkale'),
    (1236, 65, N'Çatak'),
    (1309, 65, N'Erciş'),
    (1350, 65, N'Gevaş'),
    (1372, 65, N'Gürpınar'),
    (1533, 65, N'Muradiye'),
    (1565, 65, N'Özalp'),
    (1770, 65, N'Bahçesaray'),
    (1786, 65, N'Çaldıran'),
    (1918, 65, N'Edremit'),
    (1980, 65, N'Saray'),
    (2098, 65, N'İpekyolu'),
    (2099, 65, N'Tuşba'),
    (1117, 66, N'Akdağmadeni'),
    (1198, 66, N'Boğazlıyan'),
    (1242, 66, N'Çayıralan'),
    (1245, 66, N'Çekerek'),
    (1602, 66, N'Sarıkaya'),
    (1635, 66, N'Sorgun'),
    (1655, 66, N'Şefaatli'),
    (1726, 66, N'Yerköy'),
    (1733, 66, N'Merkez'),
    (1877, 66, N'Aydıncık'),
    (1895, 66, N'Çandır'),
    (1952, 66, N'Kadışehri'),
    (1982, 66, N'Saraykent'),
    (1998, 66, N'Yenifakılı'),
    (1240, 67, N'Çaycuma'),
    (1276, 67, N'Devrek'),
    (1313, 67, N'Ereğli'),
    (1741, 67, N'Merkez'),
    (1758, 67, N'Alaplı'),
    (1926, 67, N'Gökçebey'),
    (2100, 67, N'Kilimli'),
    (2101, 67, N'Kozlu'),
    (1120, 68, N'Merkez'),
    (1557, 68, N'Ortaköy'),
    (1860, 68, N'Ağaçören'),
    (1861, 68, N'Güzelyurt'),
    (1866, 68, N'Sarıyahşi'),
    (1921, 68, N'Eskil'),
    (1932, 68, N'Gülağaç'),
    (2106, 68, N'Sultanhanı'),
    (1176, 69, N'Merkez'),
    (1767, 69, N'Aydıntepe'),
    (1788, 69, N'Demirözü'),
    (1316, 70, N'Ermenek'),
    (1439, 70, N'Merkez'),
    (1768, 70, N'Ayrancı'),
    (1862, 70, N'Kazımkarabekir'),
    (1884, 70, N'Başyayla'),
    (1983, 70, N'Sarıveliler'),
    (1268, 71, N'Delice'),
    (1463, 71, N'Keskin'),
    (1469, 71, N'Merkez'),
    (1638, 71, N'Sulakyurt'),
    (1880, 71, N'Bahşılı'),
    (1882, 71, N'Balışeyh'),
    (1901, 71, N'Çelebi'),
    (1954, 71, N'Karakeçili'),
    (1992, 71, N'Yahşihan'),
    (1174, 72, N'Merkez'),
    (1184, 72, N'Beşiri'),
    (1345, 72, N'Gercüş'),
    (1487, 72, N'Kozluk'),
    (1607, 72, N'Sason'),
    (1941, 72, N'Hasankeyf'),
    (1189, 73, N'Beytüşşebap'),
    (1223, 73, N'Cizre'),
    (1403, 73, N'İdil'),
    (1623, 73, N'Silopi'),
    (1661, 73, N'Merkez'),
    (1698, 73, N'Uludere'),
    (1931, 73, N'Güçlükonak'),
    (1172, 74, N'Merkez'),
    (1496, 74, N'Kurucaşile'),
    (1701, 74, N'Ulus'),
    (1761, 74, N'Amasra'),
    (1144, 75, N'Merkez'),
    (1252, 75, N'Çıldır'),
    (1356, 75, N'Göle'),
    (1380, 75, N'Hanak'),
    (1579, 75, N'Posof'),
    (2008, 75, N'Damal'),
    (1142, 76, N'Aralık'),
    (1398, 76, N'Merkez'),
    (1692, 76, N'Tuzluca'),
    (2011, 76, N'Karakoyunlu'),
    (1716, 77, N'Merkez'),
    (2019, 77, N'Altınova'),
    (2020, 77, N'Armutlu'),
    (2021, 77, N'Çınarcık'),
    (2022, 77, N'Çiftlikköy'),
    (2026, 77, N'Termal'),
    (1296, 78, N'Eflani'),
    (1321, 78, N'Eskipazar'),
    (1433, 78, N'Merkez'),
    (1561, 78, N'Ovacık'),
    (1587, 78, N'Safranbolu'),
    (1856, 78, N'Yenice'),
    (1476, 79, N'Merkez'),
    (2023, 79, N'Elbeyli'),
    (2024, 79, N'Musabeyli'),
    (2025, 79, N'Polateli'),
    (1165, 80, N'Bahçe'),
    (1423, 80, N'Kadirli'),
    (1560, 80, N'Merkez'),
    (1743, 80, N'Düziçi'),
    (2027, 80, N'Hasanbeyli'),
    (2028, 80, N'Sumbas'),
    (2029, 80, N'Toprakkale'),
    (1116, 81, N'Akçakoca'),
    (1292, 81, N'Merkez'),
    (1730, 81, N'Yığılca'),
    (1784, 81, N'Cumayeri'),
    (1794, 81, N'Gölyaka'),
    (1905, 81, N'Çilimli'),
    (2017, 81, N'Gümüşova'),
    (2031, 81, N'Kaynaşlı');
GO

-- Uygulama listeyi değiştiremez (008'deki şema GRANT'ının önüne geçer).
DENY INSERT, UPDATE, DELETE ON OBJECT::dbo.provinces TO app_runtime;
GO
DENY INSERT, UPDATE, DELETE ON OBJECT::dbo.districts TO app_runtime;
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (24, N'024_tr_locations', '081074893293543a7d9e34132717f9a35b7143212d38adaf942382f488589979');
GO

-- ===== 025_party_province_district.sql =====
-- =====================================================================================
-- 025_party_province_district.sql : FİRMA ADRESİNDE İL / İLÇE LİSTEDEN SEÇİLİR
-- =====================================================================================
-- Önceden `parties.city` serbest yazıydı ("İstanbul", "istanbul", "İST"...) ve şehir adres
-- metninde de tekrar ediyordu (aynı bilgi iki yerde: normalizasyon kusuru). Artık:
--   * province_code -> provinces.code (plaka kodu)
--   * district_id   -> districts.id; (province_code, district_id) çifti TEK FK ile bağlanır,
--     böylece ilçe başka bir ile ait OLAMAZ (Kadıköy, Ankara'ya yazılamaz).
--   * address yalnızca mahalle / cadde / sokak / no taşır; il ve ilçe adı tablolardan gelir.
--   * İrsaliye, düzenleme anında "adres, ilçe / il" metnini ss_*_address'e fotoğraflar
--     (servis); belge tabloları ve değişmezlik trigger'ı DEĞİŞMEZ.
--
-- Eski kayıtlar: dolu `city` değeri il adıyla büyük/küçük harf ve Türkçe karakter gözetmeden
-- eşlenir (Latin1_General_100_CI_AI: "istanbul", "ISTANBUL", "Istanbul" = "İstanbul";
-- "Sanliurfa" = "Şanlıurfa"). Bu karşılaştırmada iki il adı birbirine eşit DEĞİLDİR (81'i de
-- ayrıdır), yani eşleşme tektir. Türkçe collation "Istanbul"u eşlemezdi. EŞLEŞMEYEN tek kayıt
-- bile varsa migration DURUR ve hiçbir şey değişmez (bilgi sessizce kaybolmasın); önce o
-- kayıtlar düzeltilir. İlçe eski kayıtlarda boş kalır, kart düzenlenince seçilir.

ALTER TABLE dbo.parties ADD
    province_code TINYINT  NULL,
    district_id   SMALLINT NULL;
GO

ALTER TABLE dbo.parties ADD
    CONSTRAINT FK_parties_province FOREIGN KEY (province_code) REFERENCES dbo.provinces (code),
    CONSTRAINT FK_parties_district FOREIGN KEY (province_code, district_id)
        REFERENCES dbo.districts (province_code, id),
    CONSTRAINT CK_parties_district_needs_province
        CHECK (district_id IS NULL OR province_code IS NOT NULL);
GO

UPDATE p
   SET province_code = pr.code
  FROM dbo.parties AS p
  JOIN dbo.provinces AS pr
    ON pr.name COLLATE Latin1_General_100_CI_AI
     = LTRIM(RTRIM(p.city)) COLLATE Latin1_General_100_CI_AI;
GO

DECLARE @unmatched INT = (
    SELECT COUNT(*) FROM dbo.parties
     WHERE province_code IS NULL AND NULLIF(LTRIM(RTRIM(city)), N'') IS NOT NULL
);
IF @unmatched > 0
BEGIN
    DECLARE @message NVARCHAR(400) = CONCAT(
        N'025: ', @unmatched, N' firmanın şehri bir il adıyla eşleşmedi. ',
        N'Önce bu kayıtları düzeltin: SELECT id, tenant_id, name, city FROM dbo.parties ',
        N'WHERE province_code IS NULL AND NULLIF(LTRIM(RTRIM(city)), N'''') IS NOT NULL');
    THROW 50050, @message, 1;
END
GO

ALTER TABLE dbo.parties DROP COLUMN city;
GO
GO
INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (25, N'025_party_province_district', '1ce6c8021038e508af12c988794a96cf61cd83b2a060ad53ab401b6cac1fcc43');
GO

