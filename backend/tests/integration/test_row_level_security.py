"""Veritabanı düzeyinde şirket duvarı (RLS, yönerge TEN-03): gerçek SQL Server.

* Migration 018'in politikası şirket verisi taşıyan HER tabloyu kapsar (yeni tablo eklenip
  politikaya eklenmezse bu test kırılır).
* Kural fonksiyonu yalnız etiketteki şirketi ya da açık sistem kapsamını geçirir.
* Session etiketi her transaction başında bağlantıya yazılır; bağlantı havuza dönünce silinir
  (önceki isteğin şirketi sonraki isteğe geçmez).
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import build_engine, get_engine
from app.core.tenant_scope import bind_tenant, system_scope

READ_CONTEXT = text(
    "SELECT CAST(SESSION_CONTEXT(N'tenant_id') AS BIGINT), "
    "CAST(SESSION_CONTEXT(N'konvoy_scope') AS NVARCHAR(16)), @@SPID"
)
PREDICATE = text("SELECT COUNT(*) FROM security.fn_tenant_access(:tenant)")

# tenant_id kolonu taşımayan ama şirkete ait tablo: kendi `id`'si şirket numarasıdır.
TENANT_KEY_OVERRIDES = {"tenants": "id"}
# Şirkete ait olmayan tablolar (bilinçli olarak politika dışında).
NOT_TENANT_OWNED = {"schema_migrations", "login_throttle"}


@pytest.fixture
def app_engine(engine: Engine) -> Engine:
    """UYGULAMANIN havuzu (testlerin sistem kapsamlı `engine` havuzu değil)."""
    del engine  # sunucunun hazır olduğunu garanti eder
    return get_engine()


def _context(session: Session) -> tuple[int | None, str | None, int]:
    row = session.execute(READ_CONTEXT).one()
    return row[0], row[1], row[2]


# ---------------------------------------------------------------------- politika kapsamı


def test_policy_covers_every_tenant_owned_table(engine: Engine) -> None:
    with engine.connect() as connection:
        tables = {
            str(name): bool(has_tenant)
            for name, has_tenant in connection.execute(
                text(
                    "SELECT t.name, MAX(CASE WHEN c.name = 'tenant_id' THEN 1 ELSE 0 END) "
                    "FROM sys.tables t JOIN sys.columns c ON c.object_id = t.object_id "
                    "WHERE SCHEMA_NAME(t.schema_id) = 'dbo' GROUP BY t.name"
                )
            )
        }
        predicates = connection.execute(
            text(
                "SELECT OBJECT_NAME(p.target_object_id), p.predicate_type_desc, "
                "p.operation_desc, p.predicate_definition "
                "FROM sys.security_predicates p JOIN sys.security_policies s "
                "ON s.object_id = p.object_id WHERE s.name = 'tenant_isolation'"
            )
        ).all()

    expected = {
        name for name, has_tenant in tables.items() if has_tenant or name in TENANT_KEY_OVERRIDES
    }
    assert expected.isdisjoint(NOT_TENANT_OWNED)
    assert set(tables) == expected | NOT_TENANT_OWNED, "yeni tablo: politikaya ekle ya da listele"

    seen: dict[str, set[tuple[str, str | None]]] = {}
    for table, kind, operation, definition in predicates:
        column = TENANT_KEY_OVERRIDES.get(table, "tenant_id")
        assert f"[fn_tenant_access]([{column}])" in definition, (table, definition)
        seen.setdefault(table, set()).add((kind, operation))
    required = {("FILTER", None), ("BLOCK", "AFTER INSERT"), ("BLOCK", "AFTER UPDATE")}
    assert set(seen) == expected
    for table, kinds in seen.items():
        assert kinds == required, table


def test_policy_is_installed_switched_off_until_the_app_is_wired(engine: Engine) -> None:
    # H4a: politika kurulu ama KAPALI. Uygulama etiketlemeyi öğrenince ayrı migration açar.
    with engine.connect() as connection:
        enabled, schema_bound = connection.execute(
            text(
                "SELECT is_enabled, is_schema_bound FROM sys.security_policies "
                "WHERE name = 'tenant_isolation'"
            )
        ).one()
    assert (enabled, schema_bound) == (False, True)


# ---------------------------------------------------------------------- kural fonksiyonu


def test_predicate_passes_only_the_bound_tenant_or_system_scope(app_engine: Engine) -> None:
    with Session(app_engine) as session, session.begin():
        assert session.scalar(PREDICATE, {"tenant": 5}) == 0  # etiket yok: kimse
    with Session(app_engine) as session, session.begin():
        bind_tenant(session, 5)
        assert session.scalar(PREDICATE, {"tenant": 5}) == 1
        assert session.scalar(PREDICATE, {"tenant": 6}) == 0
        with system_scope(session):
            assert session.scalar(PREDICATE, {"tenant": 6}) == 1
        assert session.scalar(PREDICATE, {"tenant": 6}) == 0


# ---------------------------------------------------------------------- etiketin taşınması


def test_tenant_bound_before_the_transaction_is_written_at_begin(app_engine: Engine) -> None:
    with Session(app_engine) as session:
        bind_tenant(session, 41)
        with session.begin():
            assert _context(session)[:2] == (41, None)


def test_tenant_bound_inside_an_open_transaction_is_written_at_once(app_engine: Engine) -> None:
    with Session(app_engine) as session, session.begin():
        assert _context(session)[:2] == (None, None)
        bind_tenant(session, 42)
        assert _context(session)[:2] == (42, None)


def test_system_scope_is_written_and_removed(app_engine: Engine) -> None:
    with Session(app_engine) as session, session.begin():
        with system_scope(session):
            assert _context(session)[:2] == (None, "system")
        assert _context(session)[:2] == (None, None)


def test_every_new_transaction_rewrites_the_label(app_engine: Engine) -> None:
    with Session(app_engine) as session:
        bind_tenant(session, 43)
        with session.begin():
            assert _context(session)[:2] == (43, None)
        with session.begin():
            assert _context(session)[:2] == (43, None)


# ---------------------------------------------------------------------- havuz: sızıntı yok


def test_label_does_not_leak_to_the_next_user_of_a_pooled_connection(settings: Settings) -> None:
    # Ayrı, tek bağlantılı kullanım: art arda iki kullanıcı AYNI fiziksel bağlantıyı alır.
    private = build_engine(settings)
    try:
        with Session(private) as session, session.begin():
            bind_tenant(session, 44)
            with system_scope(session):
                pass
            tenant, _scope, first_spid = _context(session)
            assert tenant == 44

        with Session(private) as session, session.begin():
            tenant, scope, spid = _context(session)
            assert spid == first_spid, "aynı bağlantı yeniden kullanılmalıydı"
            assert (tenant, scope) == (None, None)

        # Session kullanmayan ham bağlantı (sağlık kontrolü, betikler) da temiz başlar.
        with Session(private) as session, session.begin():
            bind_tenant(session, 45)
            spid = _context(session)[2]
        with private.connect() as connection:
            row = connection.execute(READ_CONTEXT).one()
            assert row[2] == spid
            assert (row[0], row[1]) == (None, None)
    finally:
        private.dispose()


def test_label_is_cleared_after_a_failed_transaction(settings: Settings) -> None:
    private = build_engine(settings)
    try:
        session = Session(private)
        try:
            with session.begin():
                bind_tenant(session, 46)
                spid = _context(session)[2]
                raise RuntimeError("iş hatası")
        except RuntimeError:
            pass
        finally:
            session.close()
        with private.connect() as connection:
            row = connection.execute(READ_CONTEXT).one()
            assert row[2] == spid
            assert (row[0], row[1]) == (None, None)
    finally:
        private.dispose()


# ---------------------------------------------------------------------- test altyapısı


def test_test_harness_pool_is_system_scope_but_the_app_pool_is_not(
    engine: Engine, app_engine: Engine
) -> None:
    """Testlerin kurulum havuzu tüm şirketleri görür; uygulamanın havuzu etiketsiz hiçbir şeyi."""
    assert engine is not app_engine
    with engine.connect() as connection:
        assert connection.execute(READ_CONTEXT).one()[:2] == (None, "system")
    with Session(engine) as session, session.begin():
        assert _context(session)[:2] == (None, "system")  # bağlanmamış test Session'ı
    with Session(engine) as session, session.begin():
        bind_tenant(session, 47)
        assert _context(session)[:2] == (47, None)  # bağlanmış: uygulama gibi
    with app_engine.connect() as connection:
        assert connection.execute(READ_CONTEXT).one()[:2] == (None, None)
