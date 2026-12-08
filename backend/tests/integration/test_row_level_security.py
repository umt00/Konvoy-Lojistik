"""Veritabanı düzeyinde şirket duvarı (RLS, yönerge TEN-03): gerçek SQL Server.

* Duvar AÇIK: uygulama kodu filtreyi unutsa bile veritabanı yalnız etiketteki şirketi gösterir,
  başka şirket adına yazdırmaz; etiketsiz bağlantı hiçbir şirket satırı görmez.

* Migration 018'in politikası şirket verisi taşıyan HER tabloyu kapsar (yeni tablo eklenip
  politikaya eklenmezse bu test kırılır).
* Kural fonksiyonu yalnız etiketteki şirketi ya da açık sistem kapsamını geçirir.
* Session etiketi her transaction başında bağlantıya yazılır; bağlantı havuza dönünce silinir
  (önceki isteğin şirketi sonraki isteğe geçmez).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import build_engine, get_engine
from app.core.tenant_scope import bind_tenant, bound_tenant, in_system_scope, system_scope
from app.models import Tenant, User
from app.repositories.account_token_repository import AccountTokenLookupRepository
from tests.integration.conftest import Account

READ_CONTEXT = text(
    "SELECT CAST(SESSION_CONTEXT(N'tenant_id') AS BIGINT), "
    "CAST(SESSION_CONTEXT(N'konvoy_scope') AS NVARCHAR(16)), @@SPID"
)
PREDICATE = text("SELECT COUNT(*) FROM security.fn_tenant_access(:tenant)")

# tenant_id kolonu taşımayan ama şirkete ait tablo: kendi `id`'si şirket numarasıdır.
TENANT_KEY_OVERRIDES = {"tenants": "id"}
# Şirkete ait olmayan tablolar (bilinçli olarak politika dışında).
NOT_TENANT_OWNED = {"schema_migrations", "login_throttle", "roles", "provinces", "districts"}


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


def test_policy_is_on_and_schema_bound(engine: Engine) -> None:
    with engine.connect() as connection:
        enabled, schema_bound = connection.execute(
            text(
                "SELECT is_enabled, is_schema_bound FROM sys.security_policies "
                "WHERE name = 'tenant_isolation'"
            )
        ).one()
    assert (enabled, schema_bound) == (True, True)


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


# ---------------------------------------------------------------------- duvar: kanıtlar

BLOCKED = "33504"  # SQL Server: block predicate ihlali


@pytest.fixture
def two(create_account: Callable[..., Account]) -> tuple[Account, Account]:
    return create_account(role="ADMIN"), create_account(role="ADMIN")


def test_unlabelled_connection_sees_no_company_rows(
    app_engine: Engine, engine: Engine, two: tuple[Account, Account]
) -> None:
    ids = {"a": two[0].tenant_id, "b": two[1].tenant_id}
    sql = text("SELECT COUNT(*) FROM users WHERE tenant_id IN (:a, :b)")
    with engine.connect() as connection:  # sistem kapsamı: satırlar gerçekten var
        assert connection.execute(sql, ids).scalar_one() == 2
    with app_engine.connect() as connection:
        assert connection.execute(sql, ids).scalar_one() == 0
        assert connection.execute(text("SELECT COUNT(*) FROM tenants")).scalar_one() == 0


def test_query_without_tenant_filter_still_returns_only_the_bound_company(
    app_engine: Engine, two: tuple[Account, Account]
) -> None:
    """Filtreyi unutan kod: WHERE tenant_id YOK; veritabanı yine yalnız A şirketini verir."""
    a, b = two
    with Session(app_engine) as session, session.begin():
        bind_tenant(session, a.tenant_id)
        users = session.scalars(select(User)).all()
        tenants = session.scalars(select(Tenant)).all()
        assert {u.tenant_id for u in users} == {a.tenant_id}
        assert a.user_id in {u.id for u in users}
        assert [t.id for t in tenants] == [a.tenant_id]
        assert session.get(User, b.user_id) is None  # B'nin kullanıcısı birincil anahtarla bile yok


def test_cannot_write_a_row_for_another_company(
    app_engine: Engine, two: tuple[Account, Account]
) -> None:
    a, b = two
    with Session(app_engine) as session:
        bind_tenant(session, a.tenant_id)
        with pytest.raises(DBAPIError) as caught, session.begin():
            session.execute(
                text(
                    "INSERT INTO users (tenant_id, email, password_hash, full_name, role) "
                    "VALUES (:t, :e, N'x', N'Sızma', N'ADMIN')"
                ),
                {"t": b.tenant_id, "e": f"rls-{uuid.uuid4().hex[:10]}@konvoytest.com"},
            )
        assert BLOCKED in str(caught.value.orig)


def test_cannot_move_a_row_to_another_company(
    app_engine: Engine, two: tuple[Account, Account]
) -> None:
    a, b = two
    with Session(app_engine) as session:
        bind_tenant(session, a.tenant_id)
        with pytest.raises(DBAPIError) as caught, session.begin():
            session.execute(
                text("UPDATE users SET tenant_id = :b WHERE id = :u"),
                {"b": b.tenant_id, "u": a.user_id},
            )
        assert BLOCKED in str(caught.value.orig)


def test_cannot_change_another_companys_rows(
    app_engine: Engine, engine: Engine, two: tuple[Account, Account]
) -> None:
    a, b = two
    with Session(app_engine) as session, session.begin():
        bind_tenant(session, a.tenant_id)
        changed = session.execute(
            text("UPDATE users SET full_name = N'Ele geçirildi' WHERE id = :u"), {"u": b.user_id}
        )
        assert changed.rowcount == 0  # type: ignore[attr-defined]
    with engine.connect() as connection:
        name = connection.execute(
            text("SELECT full_name FROM users WHERE id = :u"), {"u": b.user_id}
        ).scalar_one()
    assert name != "Ele geçirildi"


def test_changes_made_in_system_scope_are_written_before_it_closes(
    app_engine: Engine, engine: Engine, create_account: Callable[..., Account]
) -> None:
    """`with s.begin(), system_scope(s)`: commit kapsamdan SONRA olur; değişiklik kaybolmamalı."""
    account = create_account(role="ADMIN")
    with Session(app_engine) as session, session.begin(), system_scope(session):
        user = session.get(User, account.user_id)
        assert user is not None
        user.full_name = "Sistemde Değişti"
    with engine.connect() as connection:
        name = connection.execute(
            text("SELECT full_name FROM users WHERE id = :u"), {"u": account.user_id}
        ).scalar_one()
    assert name == "Sistemde Değişti"


def test_a_found_link_binds_the_session_to_its_company(
    app_engine: Engine, engine: Engine, create_account: Callable[..., Account]
) -> None:
    """Bağlantı araması duvarı yalnız kendi süresince açar; bulunan anahtarın şirketi bağlanır.

    Sonraki okumalar (kullanıcıyı yükleme gibi) o şirket adına yapılır, sistem kapsamında değil.
    """
    account = create_account(role="OPERATOR", active=False)
    token_hash = uuid.uuid4().hex + uuid.uuid4().hex
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO account_tokens (tenant_id, user_id, purpose, token_hash, expires_at, "
                "created_at) VALUES (:t, :u, 'INVITE', :h, DATEADD(HOUR, 1, SYSUTCDATETIME()), "
                "SYSUTCDATETIME())"
            ),
            {"t": account.tenant_id, "u": account.user_id, "h": token_hash},
        )
    with Session(app_engine) as session, session.begin():
        row = AccountTokenLookupRepository(session).get_by_hash_for_update(token_hash)
        assert row is not None
        assert bound_tenant(session) == account.tenant_id
        assert in_system_scope(session) is False
        tenant, scope, _ = _context(session)
        assert (tenant, scope) == (account.tenant_id, None)
