"""Entegrasyon testleri için küçük SQL yardımcıları (durumu doğrudan değiştirmek/okumak için)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import Connection, Engine, text


def run_sql(engine: Engine, sql: str, **params: object) -> None:
    """Sahip hesabıyla bir komut çalıştırır ve commit eder."""
    with engine.begin() as connection:
        connection.execute(text(sql), params)


def scalar(engine: Engine, sql: str, **params: object) -> object:
    """Tek değer okur."""
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()


def age_account_tokens(engine: Engine, user_id: int, seconds: int = 120) -> None:
    """Kullanıcının bağlantı kayıtlarını `seconds` saniye geriye çeker (beklemeyi aşmak için)."""
    run_sql(
        engine,
        "UPDATE account_tokens SET created_at = DATEADD(second, -:s, created_at) "
        "WHERE user_id = :u",
        s=seconds,
        u=user_id,
    )


def expire_account_tokens(engine: Engine, user_id: int) -> None:
    """Kullanıcının bağlantılarının süresini dolmuş sayar."""
    run_sql(
        engine,
        "UPDATE account_tokens SET expires_at = DATEADD(minute, -1, SYSUTCDATETIME()) "
        "WHERE user_id = :u",
        u=user_id,
    )


# Alt tablodan üst tabloya (yabancı anahtar sırası). Tuple: (tablo, trigger adı | None).
# Trigger'lı tablolar silmeyi engeller (değişmez belge / salt-ekleme); test temizliği için sahip
# hesabıyla trigger geçici kapatılır. UYGULAMA hesabı bunu yapamaz (ALTER yetkisi yok).
_DOMAIN_PURGE_ORDER: tuple[tuple[str, str | None], ...] = (
    ("invoice_items", None),
    ("ledger_entries", "TR_ledger_entries_append_only"),
    ("invoices", None),
    ("expenses", None),
    ("transport_note_events", "TR_transport_note_events_append_only"),
    ("transport_notes", "TR_transport_notes_no_delete"),
    ("transport_jobs", None),
    ("note_series", None),
    ("note_daily_counters", None),
    ("document_counters", None),
    ("drivers", None),
    ("vehicles", None),
    ("parties", None),
)


def purge_tenant_domain_data(connection: Connection, tenant_id: int) -> None:
    """Bir test şirketinin TÜM iş verisini siler (YALNIZCA test temizliği).

    `users` ve `tenants` kasıtlı olarak burada silinmez; onları fixture kendi sırasıyla siler
    (iş tablolarındaki `created_by`/`issued_by` kullanıcılara bağlıdır, bu yüzden bu çağrı
    kullanıcı silinmeden ÖNCE yapılmalıdır).
    """
    for table, trigger in _DOMAIN_PURGE_ORDER:
        if trigger is not None:
            connection.execute(text(f"DISABLE TRIGGER dbo.{trigger} ON dbo.{table}"))
        try:
            connection.execute(
                text(f"DELETE FROM dbo.{table} WHERE tenant_id = :t"), {"t": tenant_id}
            )
        finally:
            if trigger is not None:
                connection.execute(text(f"ENABLE TRIGGER dbo.{trigger} ON dbo.{table}"))


def purge_audit_log(connection: Connection, where: str, **params: object) -> None:
    """Test verisinin denetim satırlarını siler (YALNIZCA test temizliği).

    `audit_log` salt-eklemelidir: silmek için sahip hesabıyla trigger geçici kapatılır, aynı
    transaction içinde silinir ve yeniden açılır. Uygulama hesabı bunu yapamaz (DENY).
    """
    connection.execute(text("DISABLE TRIGGER dbo.TR_audit_log_append_only ON dbo.audit_log"))
    try:
        connection.execute(text(f"DELETE FROM audit_log WHERE {where}"), params)
    finally:
        connection.execute(text("ENABLE TRIGGER dbo.TR_audit_log_append_only ON dbo.audit_log"))


# ----------------------------------------------------------------------------------------
# Ham SQL ile tam iş zinciri (sonraki fazların testleri de kullanır)
# ----------------------------------------------------------------------------------------
def _insert(connection: Connection, sql: str, **params: object) -> int:
    return int(connection.execute(text(sql), params).scalar_one())


def seed_full_chain(connection: Connection, tenant_id: int, user_id: int) -> dict[str, int]:
    """Her iş tablosuna en az bir satır yazar (geçerli, kısıtlara uyan en küçük veri)."""
    t, u, key = tenant_id, user_id, uuid.uuid4().hex[:8].upper()
    ids: dict[str, int] = {}

    def party(name: str, flag: str) -> int:
        return _insert(
            connection,
            f"INSERT INTO dbo.parties (tenant_id, name, address, {flag}) "
            "OUTPUT inserted.id VALUES (:t, :n, 'Adres', 1)",
            t=t,
            n=name,
        )

    ids["customer"] = party("Müşteri", "is_customer")
    ids["shipper"] = party("Gönderen", "is_shipper")
    ids["receiver"] = party("Alıcı", "is_receiver")
    ids["vehicle"] = _insert(
        connection,
        "INSERT INTO dbo.vehicles (tenant_id, plate_number, vehicle_type, ownership_type) "
        "OUTPUT inserted.id VALUES (:t, :p, 'TRUCK', 'OWNED')",
        t=t,
        p=f"34{key}",
    )
    ids["driver"] = _insert(
        connection,
        "INSERT INTO dbo.drivers (tenant_id, full_name) "
        "OUTPUT inserted.id VALUES (:t, 'Şoför Ali')",
        t=t,
    )
    ids["series"] = _insert(
        connection,
        "INSERT INTO dbo.note_series (tenant_id, series_code, start_number, end_number, "
        "next_number, number_width) OUTPUT inserted.id VALUES (:t, 'A', 1, 100, 2, 6)",
        t=t,
    )
    ids["job"] = _insert(
        connection,
        "INSERT INTO dbo.transport_jobs (tenant_id, job_number, customer_id, shipper_id, "
        "receiver_id, vehicle_id, driver_id, cargo_description, actual_quantity, unit, "
        "unit_price, execution_status) OUTPUT inserted.id "
        "VALUES (:t, :jn, :c, :s, :r, :v, :d, 'Çimento', 18, 'TON', 100, 'DISPATCHED')",
        t=t,
        jn=f"S-TEST-{key}",
        c=ids["customer"],
        s=ids["shipper"],
        r=ids["receiver"],
        v=ids["vehicle"],
        d=ids["driver"],
    )
    ids["note"] = _insert(
        connection,
        "INSERT INTO dbo.transport_notes (tenant_id, job_id, series_id, series_code, "
        "sequence_number, document_number, issue_date, daily_sequence, issued_by, "
        "template_version, ss_carrier_title, ss_carrier_tax_office, ss_carrier_tax_number, "
        "ss_carrier_address, "
        "ss_shipper_title, ss_shipper_address, ss_receiver_title, ss_receiver_address, "
        "ss_origin, ss_destination, ss_vehicle_plate, ss_driver_name, ss_cargo_description, "
        "ss_quantity, ss_unit) OUTPUT inserted.id "
        "VALUES (:t, :j, :s, 'A', 1, 'A-000001', :d, 1, :u, 'matbu-v1', "
        "'Taşıyıcı', 'VD', '1234567890', 'Adres', 'Gönderen', 'Adres', 'Alıcı', 'Adres', "
        "'Yükleme', 'Teslim', :p, 'Şoför Ali', 'Çimento', 18, 'TON')",
        t=t,
        j=ids["job"],
        s=ids["series"],
        d=date(2026, 11, 14),
        u=u,
        p=f"34{key}",
    )
    connection.execute(
        text(
            "INSERT INTO dbo.transport_note_events (tenant_id, note_id, event_type, user_id) "
            "VALUES (:t, :n, 'ISSUED', :u)"
        ),
        {"t": t, "n": ids["note"], "u": u},
    )
    ids["invoice"] = _insert(
        connection,
        "INSERT INTO dbo.invoices (tenant_id, customer_id, invoice_number, invoice_date, "
        "vat_rate) OUTPUT inserted.id VALUES (:t, :c, :n, :d, 0.2000)",
        t=t,
        c=ids["customer"],
        n=f"F-TEST-{key}",
        d=date(2026, 11, 14),
    )
    connection.execute(
        text(
            "INSERT INTO dbo.invoice_items (tenant_id, invoice_id, transport_note_id, job_id, "
            "ss_description, ss_quantity, ss_unit, ss_unit_price, line_total) "
            "VALUES (:t, :i, :n, :j, 'A-000001 · Çimento', 18, 'TON', 100, 1800)"
        ),
        {"t": t, "i": ids["invoice"], "n": ids["note"], "j": ids["job"]},
    )
    connection.execute(
        text(
            "INSERT INTO dbo.ledger_entries (tenant_id, party_id, entry_type, entry_date, credit) "
            "VALUES (:t, :p, 'PAYMENT', :d, 10)"
        ),
        {"t": t, "p": ids["customer"], "d": date(2026, 11, 14)},
    )
    connection.execute(
        text(
            "INSERT INTO dbo.expenses (tenant_id, vehicle_id, expense_type, amount, expense_date) "
            "VALUES (:t, :v, 'FUEL', 5, :d)"
        ),
        {"t": t, "v": ids["vehicle"], "d": date(2026, 11, 14)},
    )
    connection.execute(
        text(
            "INSERT INTO dbo.document_counters (tenant_id, counter_type, [year], next_value) "
            "VALUES (:t, 'JOB', 2026, 2)"
        ),
        {"t": t},
    )
    return ids
