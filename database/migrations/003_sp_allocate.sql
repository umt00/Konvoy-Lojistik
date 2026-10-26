-- 003_sp_allocate.sql
-- ADR-04: atomic, gapless note number allocation.
-- The procedure never opens its own transaction. The caller owns it, so a
-- rollback of the note INSERT also rolls back the counter (no gaps).

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE OR ALTER PROCEDURE dbo.sp_allocate_note_number
    @tenant_id BIGINT,
    @series_id BIGINT,
    @allocated INT OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    IF @@TRANCOUNT = 0
        THROW 50001, 'TX_REQUIRED: sp_allocate_note_number must run inside a transaction', 1;

    DECLARE @out TABLE (n INT);

    UPDATE dbo.note_series WITH (UPDLOCK, ROWLOCK)
       SET next_number = next_number + 1
    OUTPUT deleted.next_number INTO @out(n)
     WHERE id = @series_id
       AND tenant_id = @tenant_id
       AND is_active = 1
       AND next_number <= end_number;

    IF NOT EXISTS (SELECT 1 FROM @out)
        THROW 50002, 'SERIES_EXHAUSTED_OR_INACTIVE', 1;

    SELECT @allocated = n FROM @out;
END
GO
