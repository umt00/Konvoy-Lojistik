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
