-- 001_init.sql
-- Tables, primary keys, defaults, UNIQUE (tenant_id, id) and CHECK constraints.
-- Foreign keys and secondary indexes: 002_constraints.sql.
-- Source: docs/PROJECT_SOURCE.md section 5.4 and ADR-13.
-- Never edit this file after it is applied. Add a new numbered file instead.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

------------------------------------------------------------------------------
-- tenants
------------------------------------------------------------------------------
CREATE TABLE dbo.tenants (
    id                        BIGINT         IDENTITY(1,1) NOT NULL,
    code                      NVARCHAR(20)   NOT NULL,
    title                     NVARCHAR(200)  NOT NULL,
    tax_office                NVARCHAR(100)  NOT NULL,
    tax_number                NVARCHAR(11)   NOT NULL,
    address                   NVARCHAR(500)  NOT NULL,
    phone                     NVARCHAR(30)   NULL,
    default_vat_rate          DECIMAL(5,4)   NOT NULL CONSTRAINT DF_tenants_vat DEFAULT 0.2000,
    default_withholding_rate  DECIMAL(5,4)   NOT NULL CONSTRAINT DF_tenants_wh  DEFAULT 0.2000,
    is_active                 BIT            NOT NULL CONSTRAINT DF_tenants_active DEFAULT 1,
    created_at                DATETIME2(0)   NOT NULL CONSTRAINT DF_tenants_created DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_tenants PRIMARY KEY (id),
    CONSTRAINT UQ_tenants_code UNIQUE (code),
    CONSTRAINT CK_tenants_tax_number CHECK (LEN(tax_number) IN (10, 11) AND tax_number NOT LIKE '%[^0-9]%'),
    CONSTRAINT CK_tenants_vat CHECK (default_vat_rate BETWEEN 0 AND 1),
    CONSTRAINT CK_tenants_wh CHECK (default_withholding_rate BETWEEN 0 AND 1)
);
GO

------------------------------------------------------------------------------
-- users
------------------------------------------------------------------------------
CREATE TABLE dbo.users (
    id             BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id      BIGINT         NOT NULL,
    email          NVARCHAR(254)  NOT NULL,
    password_hash  NVARCHAR(255)  NOT NULL,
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
-- parties (firma)
------------------------------------------------------------------------------
CREATE TABLE dbo.parties (
    id                    BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id             BIGINT         NOT NULL,
    name                  NVARCHAR(200)  NOT NULL,
    tax_office            NVARCHAR(100)  NULL,
    tax_number            NVARCHAR(11)   NULL,
    address               NVARCHAR(500)  NULL,
    city                  NVARCHAR(50)   NULL,
    phone                 NVARCHAR(30)   NULL,
    email                 NVARCHAR(254)  NULL,
    is_customer           BIT            NOT NULL CONSTRAINT DF_parties_customer DEFAULT 0,
    is_shipper            BIT            NOT NULL CONSTRAINT DF_parties_shipper DEFAULT 0,
    is_receiver           BIT            NOT NULL CONSTRAINT DF_parties_receiver DEFAULT 0,
    withholding_applies   BIT            NOT NULL CONSTRAINT DF_parties_wh DEFAULT 1,
    is_active             BIT            NOT NULL CONSTRAINT DF_parties_active DEFAULT 1,
    created_at            DATETIME2(0)   NOT NULL CONSTRAINT DF_parties_created DEFAULT SYSUTCDATETIME(),
    created_by            BIGINT         NULL,
    CONSTRAINT PK_parties PRIMARY KEY (id),
    CONSTRAINT UQ_parties_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT CK_parties_tax_number CHECK (tax_number IS NULL OR (LEN(tax_number) IN (10, 11) AND tax_number NOT LIKE '%[^0-9]%'))
);
GO

------------------------------------------------------------------------------
-- vehicles (araclar)
-- Plate rule BR-JOB-07: upper case ASCII letters and digits only (binary collation).
------------------------------------------------------------------------------
CREATE TABLE dbo.vehicles (
    id                     BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id              BIGINT         NOT NULL,
    plate_number           NVARCHAR(15)   NOT NULL,
    vehicle_type           NVARCHAR(20)   NOT NULL,
    ownership_type         NVARCHAR(20)   NOT NULL,
    default_trailer_plate  NVARCHAR(15)   NULL,
    is_active              BIT            NOT NULL CONSTRAINT DF_vehicles_active DEFAULT 1,
    created_at             DATETIME2(0)   NOT NULL CONSTRAINT DF_vehicles_created DEFAULT SYSUTCDATETIME(),
    created_by             BIGINT         NULL,
    CONSTRAINT PK_vehicles PRIMARY KEY (id),
    CONSTRAINT UQ_vehicles_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT UQ_vehicles_tenant_plate UNIQUE (tenant_id, plate_number),
    CONSTRAINT CK_vehicles_plate CHECK (LEN(plate_number) > 0 AND plate_number COLLATE Latin1_General_BIN2 NOT LIKE '%[^A-Z0-9]%'),
    CONSTRAINT CK_vehicles_trailer CHECK (default_trailer_plate IS NULL OR (LEN(default_trailer_plate) > 0 AND default_trailer_plate COLLATE Latin1_General_BIN2 NOT LIKE '%[^A-Z0-9]%')),
    CONSTRAINT CK_vehicles_type CHECK (vehicle_type IN ('TRUCK', 'TRACTOR')),
    CONSTRAINT CK_vehicles_ownership CHECK (ownership_type IN ('OWNED', 'LEASED'))
);
GO

------------------------------------------------------------------------------
-- drivers (sofor). identity_number is personal data (KVKK): mask in lists.
------------------------------------------------------------------------------
CREATE TABLE dbo.drivers (
    id               BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id        BIGINT         NOT NULL,
    full_name        NVARCHAR(150)  NOT NULL,
    identity_number  NVARCHAR(11)   NULL,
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
-- note_series (irsaliye numarasi / kocan araligi) - ADR-03
------------------------------------------------------------------------------
CREATE TABLE dbo.note_series (
    id            BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id     BIGINT         NOT NULL,
    series_code   NVARCHAR(10)   NOT NULL,
    start_number  INT            NOT NULL,
    end_number    INT            NOT NULL,
    next_number   INT            NOT NULL,
    number_width  TINYINT        NOT NULL CONSTRAINT DF_note_series_width DEFAULT 6,
    description   NVARCHAR(200)  NULL,
    is_active     BIT            NOT NULL CONSTRAINT DF_note_series_active DEFAULT 1,
    created_at    DATETIME2(0)   NOT NULL CONSTRAINT DF_note_series_created DEFAULT SYSUTCDATETIME(),
    created_by    BIGINT         NULL,
    CONSTRAINT PK_note_series PRIMARY KEY (id),
    CONSTRAINT UQ_note_series_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT UQ_note_series_range UNIQUE (tenant_id, series_code, start_number),
    CONSTRAINT CK_note_series_start CHECK (start_number > 0),
    CONSTRAINT CK_note_series_end CHECK (end_number >= start_number),
    CONSTRAINT CK_note_series_next CHECK (next_number >= start_number AND next_number <= end_number + 1),
    CONSTRAINT CK_note_series_width CHECK (number_width BETWEEN 1 AND 12)
);
GO

------------------------------------------------------------------------------
-- transport_jobs (sefer)
------------------------------------------------------------------------------
CREATE TABLE dbo.transport_jobs (
    id                    BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id             BIGINT         NOT NULL,
    job_number            NVARCHAR(20)   NOT NULL,
    customer_id           BIGINT         NULL,
    shipper_id            BIGINT         NULL,
    receiver_id           BIGINT         NULL,
    origin_address        NVARCHAR(500)  NULL,
    destination_address   NVARCHAR(500)  NULL,
    vehicle_id            BIGINT         NULL,
    trailer_plate         NVARCHAR(15)   NULL,
    driver_id             BIGINT         NULL,
    cargo_description     NVARCHAR(500)  NULL,
    actual_quantity       DECIMAL(18,3)  NULL,
    unit                  NVARCHAR(10)   NULL,
    price_type            NVARCHAR(20)   NOT NULL CONSTRAINT DF_jobs_price_type DEFAULT 'PER_UNIT',
    billable_quantity     DECIMAL(18,3)  NULL,
    unit_price            DECIMAL(18,2)  NULL,
    currency              CHAR(3)        NOT NULL CONSTRAINT DF_jobs_currency DEFAULT 'TRY',
    shipper_waybill_ref   NVARCHAR(100)  NULL,
    planned_date          DATE           NULL,
    delivered_at          DATETIME2(0)   NULL,
    execution_status      NVARCHAR(20)   NOT NULL CONSTRAINT DF_jobs_exec DEFAULT 'DRAFT',
    invoicing_status      NVARCHAR(20)   NOT NULL CONSTRAINT DF_jobs_invoicing DEFAULT 'UNBILLED',
    cancel_reason         NVARCHAR(500)  NULL,
    notes                 NVARCHAR(1000) NULL,
    created_at            DATETIME2(0)   NOT NULL CONSTRAINT DF_jobs_created DEFAULT SYSUTCDATETIME(),
    created_by            BIGINT         NULL,
    updated_at            DATETIME2(0)   NULL,
    row_version           ROWVERSION     NOT NULL,
    CONSTRAINT PK_transport_jobs PRIMARY KEY (id),
    CONSTRAINT UQ_transport_jobs_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT UQ_transport_jobs_number UNIQUE (tenant_id, job_number),
    CONSTRAINT CK_jobs_trailer CHECK (trailer_plate IS NULL OR (LEN(trailer_plate) > 0 AND trailer_plate COLLATE Latin1_General_BIN2 NOT LIKE '%[^A-Z0-9]%')),
    CONSTRAINT CK_jobs_unit CHECK (unit IS NULL OR unit IN ('TON', 'KG', 'PIECE', 'PALLET', 'M3')),
    CONSTRAINT CK_jobs_price_type CHECK (price_type IN ('PER_TRIP', 'PER_UNIT')),
    CONSTRAINT CK_jobs_quantities CHECK ((actual_quantity IS NULL OR actual_quantity >= 0) AND (billable_quantity IS NULL OR billable_quantity >= 0)),
    CONSTRAINT CK_jobs_unit_price CHECK (unit_price IS NULL OR unit_price >= 0),
    CONSTRAINT CK_jobs_currency CHECK (currency = 'TRY'),
    CONSTRAINT CK_jobs_exec CHECK (execution_status IN ('DRAFT', 'DISPATCHED', 'DELIVERED', 'CANCELLED')),
    CONSTRAINT CK_jobs_invoicing CHECK (invoicing_status IN ('UNBILLED', 'INVOICED'))
);
GO

------------------------------------------------------------------------------
-- transport_notes (irsaliye kaydi - immutable document, ADR-02)
-- ss_* columns are copied at issue time. 004_triggers.sql blocks changes.
------------------------------------------------------------------------------
CREATE TABLE dbo.transport_notes (
    id                          BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id                   BIGINT         NOT NULL,
    job_id                      BIGINT         NOT NULL,
    series_id                   BIGINT         NOT NULL,
    series_code                 NVARCHAR(10)   NOT NULL,
    sequence_number             INT            NOT NULL,
    document_number             NVARCHAR(30)   NOT NULL,
    status                      NVARCHAR(20)   NOT NULL CONSTRAINT DF_notes_status DEFAULT 'ISSUED',
    issue_date                  DATE           NOT NULL,
    issued_at                   DATETIME2(0)   NOT NULL CONSTRAINT DF_notes_issued_at DEFAULT SYSUTCDATETIME(),
    issued_by                   BIGINT         NOT NULL,
    print_count                 INT            NOT NULL CONSTRAINT DF_notes_print_count DEFAULT 0,
    last_printed_at             DATETIME2(0)   NULL,
    last_printed_by             BIGINT         NULL,
    cancel_reason_code          NVARCHAR(20)   NULL,
    cancel_reason_text          NVARCHAR(500)  NULL,
    cancelled_at                DATETIME2(0)   NULL,
    cancelled_by                BIGINT         NULL,
    idempotency_key             NVARCHAR(64)   NULL,
    template_version            NVARCHAR(20)   NOT NULL,
    -- snapshot (ss_*)
    ss_carrier_title            NVARCHAR(200)  NOT NULL,
    ss_carrier_tax_office       NVARCHAR(100)  NOT NULL,
    ss_carrier_tax_number       NVARCHAR(11)   NOT NULL,
    ss_carrier_address          NVARCHAR(500)  NOT NULL,
    ss_shipper_title            NVARCHAR(200)  NOT NULL,
    ss_shipper_address          NVARCHAR(500)  NOT NULL,
    ss_receiver_title           NVARCHAR(200)  NOT NULL,
    ss_receiver_address         NVARCHAR(500)  NOT NULL,
    ss_origin                   NVARCHAR(500)  NOT NULL,
    ss_destination              NVARCHAR(500)  NOT NULL,
    ss_vehicle_plate            NVARCHAR(15)   NOT NULL,
    ss_trailer_plate            NVARCHAR(15)   NULL,
    ss_driver_name              NVARCHAR(150)  NOT NULL,
    ss_driver_identity_number   NVARCHAR(11)   NULL,
    ss_cargo_description        NVARCHAR(500)  NOT NULL,
    ss_quantity                 DECIMAL(18,3)  NOT NULL,
    ss_unit                     NVARCHAR(10)   NOT NULL,
    ss_shipper_waybill_ref      NVARCHAR(100)  NULL,
    created_at                  DATETIME2(0)   NOT NULL CONSTRAINT DF_notes_created DEFAULT SYSUTCDATETIME(),
    created_by                  BIGINT         NULL,
    CONSTRAINT PK_transport_notes PRIMARY KEY (id),
    CONSTRAINT UQ_transport_notes_tenant_id UNIQUE (tenant_id, id),
    -- BR-NOTE-08: cancelled rows stay in this key, a number is never reused.
    CONSTRAINT UQ_transport_notes_number UNIQUE (tenant_id, series_code, sequence_number),
    CONSTRAINT CK_notes_sequence CHECK (sequence_number > 0),
    CONSTRAINT CK_notes_status CHECK (status IN ('ISSUED', 'CANCELLED')),
    CONSTRAINT CK_notes_print_count CHECK (print_count >= 0),
    CONSTRAINT CK_notes_cancel_code CHECK (cancel_reason_code IS NULL OR cancel_reason_code IN ('SPOILED_FORM', 'WRONG_DATA', 'JOB_CANCELLED', 'OTHER')),
    -- BR-NOTE-09: a cancelled note has code, time and user; OTHER needs text.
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
-- transport_note_events (audit trail, insert only)
------------------------------------------------------------------------------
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
-- invoices (fatura)
------------------------------------------------------------------------------
CREATE TABLE dbo.invoices (
    id                       BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id                BIGINT         NOT NULL,
    customer_id              BIGINT         NOT NULL,
    invoice_number           NVARCHAR(30)   NOT NULL,
    external_invoice_number  NVARCHAR(30)   NULL,
    invoice_date             DATE           NOT NULL,
    period_start             DATE           NULL,
    period_end               DATE           NULL,
    currency                 CHAR(3)        NOT NULL CONSTRAINT DF_invoices_currency DEFAULT 'TRY',
    subtotal                 DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_subtotal DEFAULT 0,
    vat_rate                 DECIMAL(5,4)   NOT NULL,
    vat_amount               DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_vat_amount DEFAULT 0,
    withholding_rate         DECIMAL(5,4)   NOT NULL CONSTRAINT DF_invoices_wh_rate DEFAULT 0,
    withholding_amount       DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_wh_amount DEFAULT 0,
    grand_total              DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_grand DEFAULT 0,
    payable_total            DECIMAL(18,2)  NOT NULL CONSTRAINT DF_invoices_payable DEFAULT 0,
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
    -- state machine 6.4: DRAFT -> ISSUED -> CANCELLED, DRAFT -> CANCELLED
    CONSTRAINT CK_invoices_state CHECK (
        (status = 'DRAFT' AND issued_at IS NULL AND cancelled_at IS NULL)
        OR (status = 'ISSUED' AND issued_at IS NOT NULL AND cancelled_at IS NULL)
        OR (status = 'CANCELLED' AND cancelled_at IS NOT NULL)
    )
);
GO

------------------------------------------------------------------------------
-- invoice_items (irsaliye-fatura). Rows are deactivated, never deleted.
------------------------------------------------------------------------------
CREATE TABLE dbo.invoice_items (
    id                  BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id           BIGINT         NOT NULL,
    invoice_id          BIGINT         NOT NULL,
    transport_note_id   BIGINT         NOT NULL,
    job_id              BIGINT         NOT NULL,
    ss_description      NVARCHAR(500)  NOT NULL,
    ss_quantity         DECIMAL(18,3)  NOT NULL,
    ss_unit             NVARCHAR(10)   NOT NULL,
    ss_unit_price       DECIMAL(18,2)  NOT NULL,
    line_total          DECIMAL(18,2)  NOT NULL,
    is_active           BIT            NOT NULL CONSTRAINT DF_items_active DEFAULT 1,
    created_at          DATETIME2(0)   NOT NULL CONSTRAINT DF_items_created DEFAULT SYSUTCDATETIME(),
    created_by          BIGINT         NULL,
    CONSTRAINT PK_invoice_items PRIMARY KEY (id),
    CONSTRAINT CK_items_amounts CHECK (ss_quantity > 0 AND ss_unit_price >= 0 AND line_total >= 0),
    CONSTRAINT CK_items_unit CHECK (ss_unit IN ('TON', 'KG', 'PIECE', 'PALLET', 'M3', 'TRIP'))
);
GO

------------------------------------------------------------------------------
-- ledger_entries (cari hareketler, append only - BR-LED-01)
------------------------------------------------------------------------------
CREATE TABLE dbo.ledger_entries (
    id                   BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id            BIGINT         NOT NULL,
    party_id             BIGINT         NOT NULL,
    entry_type           NVARCHAR(20)   NOT NULL,
    invoice_id           BIGINT         NULL,
    reversal_of_id       BIGINT         NULL,
    entry_date           DATE           NOT NULL,
    debit                DECIMAL(18,2)  NOT NULL CONSTRAINT DF_ledger_debit DEFAULT 0,
    credit               DECIMAL(18,2)  NOT NULL CONSTRAINT DF_ledger_credit DEFAULT 0,
    currency             CHAR(3)        NOT NULL CONSTRAINT DF_ledger_currency DEFAULT 'TRY',
    payment_method       NVARCHAR(20)   NULL,
    document_reference   NVARCHAR(100)  NULL,
    description          NVARCHAR(500)  NULL,
    created_at           DATETIME2(0)   NOT NULL CONSTRAINT DF_ledger_created DEFAULT SYSUTCDATETIME(),
    created_by           BIGINT         NULL,
    CONSTRAINT PK_ledger_entries PRIMARY KEY (id),
    -- Not listed in 5.4 but required: reversal_of_id uses a composite FK.
    CONSTRAINT UQ_ledger_entries_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT CK_ledger_type CHECK (entry_type IN ('OPENING', 'INVOICE', 'PAYMENT', 'REVERSAL', 'ADJUSTMENT')),
    CONSTRAINT CK_ledger_currency CHECK (currency = 'TRY'),
    CONSTRAINT CK_ledger_payment_method CHECK (payment_method IS NULL OR payment_method IN ('CASH', 'BANK_TRANSFER', 'CHEQUE', 'CARD', 'OTHER')),
    CONSTRAINT CK_ledger_amounts CHECK (debit >= 0 AND credit >= 0 AND (debit = 0 OR credit = 0) AND debit + credit > 0),
    -- A REVERSAL names the row it reverses. No other type does.
    CONSTRAINT CK_ledger_reversal CHECK (
        (entry_type = 'REVERSAL' AND reversal_of_id IS NOT NULL)
        OR (entry_type <> 'REVERSAL' AND reversal_of_id IS NULL)
    ),
    CONSTRAINT CK_ledger_invoice CHECK (entry_type <> 'INVOICE' OR invoice_id IS NOT NULL)
);
GO

------------------------------------------------------------------------------
-- expenses (sefer gider). job_id is optional (BR-EXP-01). No delete (BR-EXP-03).
------------------------------------------------------------------------------
CREATE TABLE dbo.expenses (
    id                  BIGINT         IDENTITY(1,1) NOT NULL,
    tenant_id           BIGINT         NOT NULL,
    vehicle_id          BIGINT         NOT NULL,
    job_id              BIGINT         NULL,
    expense_type        NVARCHAR(20)   NOT NULL,
    amount              DECIMAL(18,2)  NOT NULL,
    currency            CHAR(3)        NOT NULL CONSTRAINT DF_expenses_currency DEFAULT 'TRY',
    expense_date        DATE           NOT NULL,
    document_reference  NVARCHAR(100)  NULL,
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
