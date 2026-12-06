-- BR-PRINT-04: physical print confirmation is separate from the print request.
ALTER TABLE dbo.transport_note_events DROP CONSTRAINT CK_note_events_type;
ALTER TABLE dbo.transport_note_events WITH CHECK ADD CONSTRAINT CK_note_events_type
    CHECK (event_type IN ('ISSUED', 'PRINTED', 'REPRINTED', 'PRINT_CONFIRMED', 'CANCELLED'));
GO
