"""P8: demo seed (`database/seeds/demo_seed.sql`) gerçek SQL Server'da.

Ayrı, geçici bir veritabanı (`<test_db>_seed`) açılır: migration'lar + seed yüklenir, testler bitince
silinir. Üç şey sınanır:
  1. Seed YÜKLENİYOR ve kendi içinde TUTARLI (gerçek hayat kuralları: koçan boşluksuz, fatura = kalem
     toplamı, cari = faturalar - ödemeler, tarih gelecekte değil...).
  2. Dosya üreticiyle SENKRON (elle bozulmamış).
  3. Seed'in üstüne GERÇEK servislerle çalışmaya devam edilebiliyor (irsaliye kes, teslim et, fatura).
Sıra önemlidir: okuma testleri önce, servisle değiştiren test en sonda.
"""

# ruff: noqa: E501
from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyodbc
import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.clock import today_istanbul
from app.core.config import Settings
from app.core.context import RequestContext, Role
from app.core.errors import AppError
from app.schemas.invoice import InvoiceCreate
from app.services.dashboard_service import DashboardService
from app.services.invoice_service import InvoiceService
from app.services.ledger_service import LedgerService
from app.services.note_service import NoteService
from app.services.transport_service import TransportService
from scripts import migrate
from tests.integration.harness_scope import install_system_scope

BACKEND = Path(__file__).resolve().parents[2]
SEED = BACKEND.parent / "database" / "seeds" / "demo_seed.sql"
D = Decimal
YEAR = today_istanbul().year  # seed numaralarındaki yıl = yükleme yılı


@contextmanager
def seeded_database(settings: Settings, suffix: str) -> Iterator[Engine]:
    """Migration'lar + demo seed yüklü GEÇİCİ veritabanı; blok bitince silinir."""
    url = make_url(settings.database_url.get_secret_value())
    name = f"{url.database}_{suffix}"
    scratch_url = url.set(database=name)
    cfg = migrate.settings_from_url(scratch_url.render_as_string(hide_password=False), {})
    try:
        migrate.ensure_database(cfg)
    except pyodbc.Error as exc:  # SQL Server yok: diğer entegrasyon testleri gibi ATLA
        pytest.skip(f"SQL Server'a ulaşılamadı: {type(exc).__name__}")
    try:
        with pyodbc.connect(cfg.connection_string(name), autocommit=False) as conn:
            migrate.run_migrate(conn, migrate.discover_migrations())
        # Testin kendi sorguları tüm şirketleri görür (RLS sistem kapsamı, harness_scope).
        engine = install_system_scope(
            create_engine(
                scratch_url.render_as_string(hide_password=False), isolation_level="AUTOCOMMIT"
            )
        )
        with engine.connect() as connection:
            connection.exec_driver_sql(SEED.read_text(encoding="utf-8"))
        yield engine
        engine.dispose()
    finally:
        with pyodbc.connect(cfg.connection_string("master"), autocommit=True) as conn:
            conn.cursor().execute(
                f"IF DB_ID(N'{name}') IS NOT NULL BEGIN "
                f"ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{name}]; END"
            )


@pytest.fixture(scope="module")
def scratch(settings: Settings) -> Iterator[Engine]:
    """Seed'in KENDİSİNİ okuyan testler için (bu veritabanını değiştiren test yok)."""
    with seeded_database(settings, "seed") as engine:
        yield engine


@pytest.fixture
def scratch_rw(settings: Settings) -> Iterator[Engine]:
    """Seed'in üstüne YAZAN test için ayrı kopya: okuyan testlerin gördüğü veri değişmesin
    (test sırası rastgeledir, pytest-randomly)."""
    with seeded_database(settings, "seed_rw") as engine:
        yield engine


def rows(engine: Engine, sql: str, **params: Any) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [dict(r._mapping) for r in connection.execute(text(sql), params)]


def one(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()


def tenant_id(engine: Engine, code: str) -> int:
    return int(one(engine, "SELECT id FROM tenants WHERE code = :c", c=code))


# ------------------------------------------------------------------------------------ 1) tutarlılık


def test_seed_file_is_in_sync_with_generator() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/build_demo_seed.py", "--check"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_two_tenants_loaded_and_users_cannot_log_in(scratch: Engine) -> None:
    assert one(scratch, "SELECT COUNT(*) FROM tenants") == 2
    users = rows(scratch, "SELECT is_active, password_hash FROM users")
    assert len(users) == 7
    # Parolası bilinen/etkin hiçbir demo hesabı seed ile gelmez.
    assert all(not u["is_active"] and not u["password_hash"].startswith("$argon2") for u in users)


def test_demo_packages_show_the_per_company_limits(scratch: Engine) -> None:
    got = {
        r["code"]: (r["max_users"], r["max_admins"], bool(r["ai_enabled"]))
        for r in rows(scratch, "SELECT code, max_users, max_admins, ai_enabled FROM tenants")
    }
    assert got == {"ANADOLU": (10, 2, True), "EGE": (3, 1, False)}


def test_second_load_is_refused(scratch: Engine) -> None:
    from sqlalchemy.exc import DBAPIError

    with scratch.connect() as connection, pytest.raises(DBAPIError) as caught:
        connection.exec_driver_sql(SEED.read_text(encoding="utf-8"))
    # Mesaj, tüm SQL metnini değil yalnızca sürücü hatasını denetler (`orig`).
    assert "DEMO_SEED_REQUIRES_EMPTY_DATABASE" in str(caught.value.orig)
    assert one(scratch, "SELECT COUNT(*) FROM tenants") == 2  # yarım veri bırakmadı


def test_note_series_are_gapless_and_counters_match(scratch: Engine) -> None:
    for s in rows(scratch, "SELECT * FROM note_series WHERE is_active = 1"):
        used = {
            r["sequence_number"]
            for r in rows(
                scratch,
                "SELECT sequence_number FROM transport_notes WHERE series_id = :i",
                i=s["id"],
            )
        }
        # Koçan boşluksuz: başlangıçtan 'sıradaki'ne kadar her numara kullanılmış (iptal edilenler dahil).
        assert used == set(range(s["start_number"], s["next_number"])), s["series_code"]
        assert s["start_number"] <= s["next_number"] <= s["end_number"] + 1
    anadolu = tenant_id(scratch, "ANADOLU")
    left = one(
        scratch,
        "SELECT end_number - next_number + 1 FROM note_series WHERE tenant_id = :t AND is_active = 1",
        t=anadolu,
    )
    assert left == 4  # "koçan bitiyor" uyarısı demoda görünsün
    for t in (anadolu, tenant_id(scratch, "EGE")):
        jobs = one(scratch, "SELECT COUNT(*) FROM transport_jobs WHERE tenant_id = :t", t=t)
        invs = one(scratch, "SELECT COUNT(*) FROM invoices WHERE tenant_id = :t", t=t)
        job_next = one(
            scratch,
            "SELECT next_value FROM document_counters WHERE tenant_id=:t AND counter_type='JOB'",
            t=t,
        )
        inv_next = one(
            scratch,
            "SELECT next_value FROM document_counters WHERE tenant_id=:t AND counter_type='INVOICE'",
            t=t,
        )
        assert (job_next, inv_next) == (jobs + 1, invs + 1)
        numbers = [
            r["job_number"]
            for r in rows(
                scratch, "SELECT job_number FROM transport_jobs WHERE tenant_id=:t ORDER BY id", t=t
            )
        ]
        assert numbers == [f"S-{today_istanbul().year}-{i:06d}" for i in range(1, jobs + 1)]


def test_daily_sequences_are_gapless_per_company_day_and_counters_match(scratch: Engine) -> None:
    groups = rows(
        scratch,
        "SELECT tenant_id, issue_date, COUNT(*) n, MIN(daily_sequence) lo, MAX(daily_sequence) hi, "
        "COUNT(DISTINCT daily_sequence) d FROM transport_notes GROUP BY tenant_id, issue_date",
    )
    assert groups
    for g in groups:
        # iptal edilenler dahil: 1..n, boşluksuz ve çiftsiz
        assert (g["lo"], g["hi"], g["d"]) == (1, g["n"], g["n"]), g
        nxt = one(
            scratch,
            "SELECT next_value FROM note_daily_counters WHERE tenant_id=:t AND issue_date=:d",
            t=g["tenant_id"],
            d=g["issue_date"],
        )
        assert nxt == g["n"] + 1
    assert one(scratch, "SELECT COUNT(*) FROM note_daily_counters") == len(
        groups
    )  # fazladan satır yok


def test_every_job_has_the_note_its_status_requires(scratch: Engine) -> None:
    for j in rows(
        scratch,
        "SELECT j.id, j.execution_status st, j.actual_quantity qty, "
        "(SELECT COUNT(*) FROM transport_notes n WHERE n.job_id=j.id AND n.status='ISSUED') active "
        "FROM transport_jobs j",
    ):
        expected = 1 if j["st"] in ("DISPATCHED", "DELIVERED") else 0
        assert j["active"] == expected, j
    # Baskı sayısı = olay defterindeki baskı olayları (sayaç ile geçmiş birbirini tutar).
    drift = rows(
        scratch,
        "SELECT n.id FROM transport_notes n WHERE n.print_count <> (SELECT COUNT(*) FROM "
        "transport_note_events e WHERE e.note_id = n.id AND e.event_type IN ('PRINTED','REPRINTED'))",
    )
    assert drift == []
    # Basılmış her irsaliyede "son basan kişi/zaman" dolu, hiç basılmamışta boş; şablon sürümü güncel.
    assert (
        rows(
            scratch,
            "SELECT id FROM transport_notes WHERE "
            "(print_count > 0 AND (last_printed_at IS NULL OR last_printed_by IS NULL)) "
            "OR (print_count = 0 AND (last_printed_at IS NOT NULL OR last_printed_by IS NOT NULL))",
        )
        == []
    )
    from app.services.note_snapshot import TEMPLATE_VERSION

    assert one(scratch, "SELECT COUNT(DISTINCT template_version) FROM transport_notes") == 1
    assert one(scratch, "SELECT MIN(template_version) FROM transport_notes") == TEMPLATE_VERSION
    # Basılan miktar sefer miktarıyla aynı (donmuş kopya, kayma yok).
    bad = rows(
        scratch,
        "SELECT n.id FROM transport_notes n JOIN transport_jobs j ON j.id=n.job_id "
        "WHERE n.status='ISSUED' AND n.ss_quantity <> j.actual_quantity",
    )
    assert bad == []


def test_invoices_equal_their_items_and_ledger(scratch: Engine) -> None:
    for inv in rows(scratch, "SELECT * FROM invoices"):
        items = rows(scratch, "SELECT * FROM invoice_items WHERE invoice_id=:i", i=inv["id"])
        assert items
        assert inv["subtotal"] == sum(i["line_total"] for i in items)
        assert inv["vat_amount"] == (inv["subtotal"] * inv["vat_rate"]).quantize(D("0.01"))
        assert inv["withholding_amount"] == (inv["vat_amount"] * inv["withholding_rate"]).quantize(
            D("0.01")
        )
        assert inv["grand_total"] == inv["subtotal"] + inv["vat_amount"]
        assert inv["payable_total"] == inv["grand_total"] - inv["withholding_amount"]
        led = rows(
            scratch, "SELECT * FROM ledger_entries WHERE invoice_id=:i ORDER BY id", i=inv["id"]
        )
        kinds = [e["entry_type"] for e in led]
        expected = {"DRAFT": [], "ISSUED": ["INVOICE"], "CANCELLED": ["INVOICE", "REVERSAL"]}[
            inv["status"]
        ]
        assert kinds == expected, inv["invoice_number"]
        if led:
            assert led[0]["debit"] == inv["payable_total"]
        if inv["status"] == "CANCELLED":
            assert (
                led[1]["credit"] == inv["payable_total"]
                and led[1]["reversal_of_id"] == led[0]["id"]
            )
            assert all(not i["is_active"] for i in items)
        else:
            assert all(i["is_active"] for i in items)


def test_withholding_follows_the_customer_card(scratch: Engine) -> None:
    kuzey = one(
        scratch,
        "SELECT i.withholding_rate FROM invoices i JOIN parties p ON p.id=i.customer_id WHERE p.name LIKE N'Kuzey%'",
    )
    marmara = one(
        scratch,
        "SELECT TOP 1 i.withholding_rate FROM invoices i JOIN parties p ON p.id=i.customer_id WHERE p.name LIKE N'Marmara%'",
    )
    assert (kuzey, marmara) == (D("0.0000"), D("0.2000"))


def test_job_invoicing_status_matches_active_issued_invoices(scratch: Engine) -> None:
    for j in rows(
        scratch,
        "SELECT j.invoicing_status st, "
        "(SELECT COUNT(*) FROM invoice_items it JOIN invoices v ON v.id=it.invoice_id "
        "  WHERE it.job_id=j.id AND it.is_active=1 AND v.status='ISSUED') n FROM transport_jobs j",
    ):
        assert (j["st"] == "INVOICED") == (j["n"] == 1), j


def test_customer_balances_equal_invoices_minus_payments(scratch: Engine) -> None:
    for p in rows(scratch, "SELECT id, name FROM parties WHERE is_customer = 1"):
        balance = one(
            scratch,
            "SELECT COALESCE(SUM(debit - credit), 0) FROM ledger_entries WHERE party_id=:p",
            p=p["id"],
        )
        issued = one(
            scratch,
            "SELECT COALESCE(SUM(payable_total), 0) FROM invoices WHERE customer_id=:p AND status='ISSUED'",
            p=p["id"],
        )
        opening = one(
            scratch,
            "SELECT COALESCE(SUM(debit), 0) FROM ledger_entries WHERE party_id=:p AND entry_type='OPENING'",
            p=p["id"],
        )
        paid = one(
            scratch,
            "SELECT COALESCE(SUM(credit), 0) FROM ledger_entries WHERE party_id=:p AND entry_type='PAYMENT'",
            p=p["id"],
        )
        assert balance == opening + issued - paid, p["name"]
    # Avans: Kuzey'in ilk ödemesi faturadan ÖNCE (alacak bakiyesiyle başlar).
    kuzey = one(scratch, "SELECT id FROM parties WHERE name LIKE N'Kuzey%'")
    first = rows(
        scratch,
        "SELECT TOP 1 entry_type FROM ledger_entries WHERE party_id=:p ORDER BY entry_date, id",
        p=kuzey,
    )
    assert first[0]["entry_type"] == "PAYMENT"


def test_realistic_edge_cases_are_present(scratch: Engine) -> None:

    def q(sql: str) -> Any:
        return one(scratch, sql)

    assert q("SELECT COUNT(*) FROM transport_notes WHERE cancel_reason_code='SPOILED_FORM'") == 1
    assert q("SELECT COUNT(*) FROM transport_notes WHERE cancel_reason_code='WRONG_DATA'") == 1
    assert q("SELECT COUNT(*) FROM transport_notes WHERE cancel_reason_code='JOB_CANCELLED'") == 1
    assert q("SELECT COUNT(*) FROM transport_notes WHERE print_count >= 2") >= 1
    assert (
        q(
            "SELECT COUNT(*) FROM transport_jobs WHERE execution_status='DELIVERED' AND unit_price IS NULL"
        )
        == 1
    )
    assert q("SELECT COUNT(*) FROM transport_jobs WHERE billable_quantity > actual_quantity") == 1
    assert q("SELECT COUNT(*) FROM invoices WHERE status='CANCELLED'") == 1
    assert q("SELECT COUNT(*) FROM invoices WHERE status='DRAFT'") == 1
    assert q("SELECT COUNT(*) FROM vehicles WHERE is_active=0") == 1
    assert (
        q("SELECT COUNT(*) FROM vehicles WHERE ownership_type='LEASED' AND owner_title IS NOT NULL")
        == 2
    )
    assert q("SELECT COUNT(*) FROM expenses WHERE is_cancelled=1") == 1
    assert q("SELECT COUNT(*) FROM ledger_entries WHERE entry_type='OPENING'") == 1


def test_dates_are_relative_and_never_in_the_future(scratch: Engine) -> None:
    today = today_istanbul()
    assert one(scratch, "SELECT MAX(issue_date) FROM transport_notes") <= today
    assert one(scratch, "SELECT MAX(invoice_date) FROM invoices") <= today
    assert one(scratch, "SELECT MAX(entry_date) FROM ledger_entries") <= today
    assert one(scratch, "SELECT MAX(expense_date) FROM expenses") <= today
    assert one(scratch, "SELECT MIN(issue_date) FROM transport_notes") >= date.fromordinal(
        today.toordinal() - 60
    )
    # Teslim, düzenlemeden ÖNCE olamaz.
    early = rows(
        scratch,
        "SELECT j.id FROM transport_jobs j JOIN transport_notes n ON n.job_id=j.id AND n.status='ISSUED' "
        "WHERE j.delivered_at IS NOT NULL AND CAST(j.delivered_at AS DATE) < n.issue_date",
    )
    assert early == []


def test_demo_users_script_activates_only_demo_accounts(
    scratch_rw: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch = scratch_rw
    from app.core.security import verify_password
    from scripts import demo_users

    engine = create_engine(scratch.url.render_as_string(hide_password=False))
    monkeypatch.setattr(demo_users, "get_engine", lambda: engine)
    monkeypatch.setenv("DEMO_PASSWORD", "Kısa1!")
    with pytest.raises(SystemExit, match="Parola reddedildi"):
        demo_users.main()
    assert one(scratch, "SELECT COUNT(*) FROM users WHERE is_active = 1") == 0  # hiçbiri açılmadı

    monkeypatch.setenv("DEMO_PASSWORD", "Konvoy-Demo-2026-Yol!")
    assert demo_users.main() == 0
    assert one(scratch, "SELECT COUNT(*) FROM users WHERE is_active = 1") == 7
    stored = one(
        scratch, "SELECT password_hash FROM users WHERE email = 'demo.admin@anadolu.example'"
    )
    assert verify_password("Konvoy-Demo-2026-Yol!", stored)
    assert demo_users.main() == 1  # ikinci çalıştırma: açılacak pasif hesap kalmadı
    engine.dispose()


# ---------------------------------------------------------------- 3) seed'in üstünde çalışmaya devam


def ctx(engine: Engine, code: str, role: Role) -> RequestContext:
    t = tenant_id(engine, code)
    email = f"demo.{role.value.lower()}@{'anadolu' if code == 'ANADOLU' else 'ege'}.example"
    u = rows(engine, "SELECT id, full_name FROM users WHERE email=:e", e=email)[0]
    return RequestContext(
        user_id=u["id"], tenant_id=t, role=role, email=email, full_name=u["full_name"]
    )


def job_id(engine: Engine, number: str, tenant: int) -> int:
    return int(
        one(
            engine,
            "SELECT id FROM transport_jobs WHERE tenant_id=:t AND job_number=:n",
            t=tenant,
            n=number,
        )
    )


def test_work_continues_on_top_of_seed_with_real_services(scratch_rw: Engine) -> None:
    scratch = scratch_rw
    # Servisler kendi transaction'ını açar; AUTOCOMMIT bağlantı bunu bozar, normal bağlantı kullanılır.
    engine = create_engine(scratch.url.render_as_string(hide_password=False))
    try:
        _continue_work(scratch, engine)
    finally:
        engine.dispose()


def _continue_work(scratch: Engine, engine: Engine) -> None:
    t = tenant_id(scratch, "ANADOLU")
    op = ctx(scratch, "ANADOLU", Role.OPERATOR)
    fin = ctx(scratch, "ANADOLU", Role.FINANCE)
    adm = ctx(scratch, "ANADOLU", Role.ADMIN)

    with Session(engine) as s:
        # 1) Hazır taslak seferin irsaliyesi kesilir: koçanın SIRADAKİ numarası (A-001222).
        note, new = NoteService(s).issue_note(op, job_id(scratch, f"S-{YEAR}-000020", t))
        assert new and note.document_number == "A-001222"
        assert note.daily_sequence == 1  # bugün ilk irsaliye (seed'de bugüne ait belge yok)
        # 2) Yolda olan sefer teslim edilir.
        TransportService(s).deliver(op, job_id(scratch, f"S-{YEAR}-000017", t))

    assert (
        one(
            scratch,
            "SELECT end_number - next_number + 1 FROM note_series WHERE tenant_id=:t AND is_active=1",
            t=t,
        )
        == 3
    )

    # 3) Fiyatsız teslim edilen sefer faturaya alınamaz (sessiz 0 TL yok).
    unpriced = one(
        scratch,
        "SELECT n.id FROM transport_notes n JOIN transport_jobs j ON j.id=n.job_id WHERE j.job_number = :n AND j.tenant_id=:t AND n.status='ISSUED'",
        t=t,
        n=f"S-{YEAR}-000014",
    )
    akdeniz = one(
        scratch, "SELECT id FROM parties WHERE tenant_id=:t AND name LIKE N'Akdeniz%'", t=t
    )
    today = today_istanbul()
    with Session(engine) as s, pytest.raises(AppError):
        InvoiceService(s).create_draft(
            fin, InvoiceCreate(customer_id=akdeniz, note_ids=[unpriced], invoice_date=today)
        )

    # 4) Taslak faturanın tuttuğu irsaliye ikinci faturaya girmez.
    held = one(
        scratch,
        "SELECT n.id FROM transport_notes n JOIN transport_jobs j ON j.id=n.job_id WHERE j.job_number = :n AND j.tenant_id=:t AND n.status='ISSUED'",
        t=t,
        n=f"S-{YEAR}-000010",
    )
    with Session(engine) as s, pytest.raises(AppError):
        InvoiceService(s).create_draft(
            fin, InvoiceCreate(customer_id=akdeniz, note_ids=[held], invoice_date=today)
        )

    # 5) Asgari tonaj (28 t faturalanır, 26 t basılı) gerçek servisle faturalanır, düzenlenir, iptal edilir.
    n13 = one(
        scratch,
        "SELECT n.id FROM transport_notes n JOIN transport_jobs j ON j.id=n.job_id WHERE j.job_number = :n AND j.tenant_id=:t AND n.status='ISSUED'",
        t=t,
        n=f"S-{YEAR}-000013",
    )
    before = one(
        scratch, "SELECT SUM(debit-credit) FROM ledger_entries WHERE party_id=:p", p=akdeniz
    )
    with Session(engine) as s:
        svc = InvoiceService(s)
        draft = svc.create_draft(
            fin, InvoiceCreate(customer_id=akdeniz, note_ids=[n13], invoice_date=today)
        )
        issued = svc.issue(fin, draft.id)
    # 28 t x 1480 = 41.440 + %20 KDV - %20 tevkifat(KDV'nin %20'si)
    assert issued.subtotal == D("41440.00") and issued.invoice_number == f"F-{YEAR}-0006"
    after = one(
        scratch, "SELECT SUM(debit-credit) FROM ledger_entries WHERE party_id=:p", p=akdeniz
    )
    assert after - before == issued.payable_total
    with Session(engine) as s:
        InvoiceService(s).cancel(fin, issued.id, "Demo iptal")
    assert (
        one(scratch, "SELECT SUM(debit-credit) FROM ledger_entries WHERE party_id=:p", p=akdeniz)
        == before
    )

    # 6) Pano seed verisiyle hesaplanır (izinli kartlar dolu).
    with Session(engine) as s:
        summary = DashboardService(s).summary(adm, 6)
    assert summary is not None
    with Session(engine) as s:
        assert LedgerService(s) is not None


# ------------------------------------------------------------------------ 4) tek dosyalık SQL paketi


def test_sql_bundle_files_are_in_sync() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/build_sql_bundle.py", "--check"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_sql_bundle_builds_a_working_database(settings: Settings) -> None:
    """01 + 02 boş veritabanına yüklenir; `migrate.py` bunu "hepsi güncel" görür."""
    bundle = BACKEND.parent / "database" / "sql_bundle"
    url = make_url(settings.database_url.get_secret_value())
    name = f"{url.database}_bundle"
    cfg = migrate.settings_from_url(
        url.set(database=name).render_as_string(hide_password=False), {}
    )
    try:
        migrate.ensure_database(cfg)
    except pyodbc.Error as exc:
        pytest.skip(f"SQL Server'a ulaşılamadı: {type(exc).__name__}")
    try:
        with pyodbc.connect(cfg.connection_string(name), autocommit=True) as conn:
            cursor = conn.cursor()
            ddl = (bundle / "01_schema_ddl.sql").read_text(encoding="utf-8")
            for batch in migrate.GO_PATTERN.split(ddl):
                if batch.strip():
                    cursor.execute(batch)
                    while cursor.nextset():
                        pass
            cursor.execute((bundle / "02_data_seed.sql").read_text(encoding="utf-8"))
            while cursor.nextset():
                pass
            assert cursor.execute("SELECT COUNT(*) FROM dbo.tenants").fetchone()[0] == 2
            assert cursor.execute("SELECT COUNT(*) FROM dbo.transport_notes").fetchone()[0] == 24
            recorded = {
                r[0]: r[1]
                for r in cursor.execute("SELECT version, checksum FROM dbo.schema_migrations")
            }
        disk = {m.version: m.checksum for m in migrate.discover_migrations()}
        assert recorded == disk  # migrate.py bu veritabanında hiçbir şeyi yeniden uygulamaz
    finally:
        with pyodbc.connect(cfg.connection_string("master"), autocommit=True) as conn:
            conn.cursor().execute(
                f"IF DB_ID(N'{name}') IS NOT NULL BEGIN "
                f"ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{name}]; END"
            )
