-- 005_document_counters.sql
-- OQ-12 default: race-free numbering for job_number and invoice_number.
-- Gaps are accepted (these are internal references, not VUK documents).
-- Examples: S-{year}-{6 digits} for JOB, F-{year}-{4 digits} for INVOICE. Formatting is done in the service.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE TABLE dbo.document_counters (
    tenant_id     BIGINT        NOT NULL,
    counter_type  NVARCHAR(20)  NOT NULL,
    [year]        SMALLINT      NOT NULL,
    next_value    INT           NOT NULL CONSTRAINT DF_document_counters_next DEFAULT 1,
    CONSTRAINT PK_document_counters PRIMARY KEY (tenant_id, counter_type, [year]),
    CONSTRAINT FK_document_counters_tenant FOREIGN KEY (tenant_id) REFERENCES dbo.tenants (id),
    CONSTRAINT CK_document_counters_type CHECK (counter_type IN ('JOB', 'INVOICE')),
    CONSTRAINT CK_document_counters_year CHECK ([year] BETWEEN 2000 AND 2999),
    CONSTRAINT CK_document_counters_next CHECK (next_value >= 1)
);
GO

-- Returns the next value and advances the counter. Creates the row on first use.
-- UPDLOCK + HOLDLOCK takes a key-range lock, so two first calls cannot both insert.
CREATE OR ALTER PROCEDURE dbo.sp_next_document_number
    @tenant_id     BIGINT,
    @counter_type  NVARCHAR(20),
    @year          SMALLINT,
    @value         INT OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_next_document_number must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    UPDATE dbo.document_counters WITH (UPDLOCK, HOLDLOCK)
       SET next_value = next_value + 1
    OUTPUT deleted.next_value INTO @out(n)
     WHERE tenant_id = @tenant_id AND counter_type = @counter_type AND [year] = @year;

    IF NOT EXISTS (SELECT 1 FROM @out)
    BEGIN
        INSERT INTO dbo.document_counters (tenant_id, counter_type, [year], next_value)
        VALUES (@tenant_id, @counter_type, @year, 2);
        SET @value = 1;
    END
    ELSE
        SELECT @value = n FROM @out;
END
GO
