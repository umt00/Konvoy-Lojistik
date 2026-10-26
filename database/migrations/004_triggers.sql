-- 004_triggers.sql
-- Database level second line of defence for immutable data (BR-NOTE-07, BR-LED-01).
-- transport_notes : AFTER UPDATE blocks changes of number, series, date, job and ss_* columns.
--                   INSTEAD OF DELETE blocks all deletes.
-- ledger_entries  : INSTEAD OF UPDATE / DELETE blocks everything. Correction = REVERSAL row.
-- note events     : INSTEAD OF UPDATE / DELETE blocks everything (insert only).
-- Note (OQ-14): SQL Server rejects OUTPUT without INTO for a DML action that has an
-- AFTER trigger. The ORM must set implicit_returning = False on transport_notes.

SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
GO

CREATE OR ALTER TRIGGER dbo.TR_transport_notes_immutable
ON dbo.transport_notes
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- INTERSECT compares NULL as equal, so nullable ss_* columns are handled.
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

CREATE OR ALTER TRIGGER dbo.TR_transport_notes_no_delete
ON dbo.transport_notes
INSTEAD OF DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50011, 'IMMUTABLE_NOTE: transport_notes rows cannot be deleted (cancel the note instead)', 1;
END
GO

CREATE OR ALTER TRIGGER dbo.TR_ledger_entries_append_only
ON dbo.ledger_entries
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50020, 'APPEND_ONLY: ledger_entries rows cannot be updated or deleted (add a REVERSAL row)', 1;
END
GO

CREATE OR ALTER TRIGGER dbo.TR_transport_note_events_append_only
ON dbo.transport_note_events
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50030, 'APPEND_ONLY: transport_note_events rows cannot be updated or deleted', 1;
END
GO
