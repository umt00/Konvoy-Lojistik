"""Şirket etiketi (RLS, TEN-03): veritabanı gerektirmeyen kurallar.

Etiketin bağlantıya gerçekten yazıldığı ve havuzda sızmadığı entegrasyon testindedir
(tests/integration/test_row_level_security.py).
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.core import tenant_scope
from app.core.tenant_scope import (
    TenantScopeConflictError,
    bind_tenant,
    bound_tenant,
    in_system_scope,
    system_scope,
)
from scripts import migrate

MIGRATION_018 = migrate.MIGRATIONS_DIR / "018_row_level_security.sql"


def test_new_session_has_no_tenant_and_no_system_scope() -> None:
    with Session() as session:
        assert bound_tenant(session) is None
        assert in_system_scope(session) is False


def test_bind_is_idempotent_for_the_same_tenant() -> None:
    with Session() as session:
        bind_tenant(session, 7)
        bind_tenant(session, 7)
        assert bound_tenant(session) == 7


def test_binding_a_second_tenant_is_refused() -> None:
    with Session() as session:
        bind_tenant(session, 7)
        with pytest.raises(TenantScopeConflictError):
            bind_tenant(session, 8)
        assert bound_tenant(session) == 7


@pytest.mark.parametrize("bad", [0, -1, True, "7", 7.0, None])
def test_bind_rejects_invalid_ids(bad: object) -> None:
    with Session() as session, pytest.raises(ValueError):
        bind_tenant(session, bad)  # type: ignore[arg-type]


def test_system_scope_restores_previous_state_even_on_error() -> None:
    with Session() as session:
        with pytest.raises(RuntimeError), system_scope(session):
            assert in_system_scope(session) is True
            raise RuntimeError("boom")
        assert in_system_scope(session) is False


def test_nested_system_scope_keeps_outer_scope() -> None:
    with Session() as session, system_scope(session):
        with system_scope(session):
            assert in_system_scope(session) is True
        assert in_system_scope(session) is True


def test_context_keys_match_migration_and_migrate_script() -> None:
    """Uygulama, migration 018 ve migrate.py aynı anahtar adlarını kullanmalı."""
    sql = MIGRATION_018.read_text(encoding="utf-8")
    assert f"SESSION_CONTEXT(N'{tenant_scope.CONTEXT_TENANT_KEY}')" in sql
    assert f"SESSION_CONTEXT(N'{tenant_scope.CONTEXT_SCOPE_KEY}')" in sql
    assert f"N'{tenant_scope.SYSTEM_SCOPE}'" in sql
    assert f"@key = N'{tenant_scope.CONTEXT_SCOPE_KEY}'" in migrate.SYSTEM_SCOPE_SQL
    assert f"@value = N'{tenant_scope.SYSTEM_SCOPE}'" in migrate.SYSTEM_SCOPE_SQL


def test_migrate_enters_system_scope_before_anything_else() -> None:
    executed: list[str] = []

    class Cursor:
        def execute(self, sql: str, *params: object) -> Cursor:
            executed.append(sql)
            return self

        def fetchone(self) -> tuple[object]:
            return (None,)  # schema_migrations yok gibi davran

    class Conn:
        def cursor(self) -> Cursor:
            return Cursor()

        def commit(self) -> None:
            pass

    migrate.run_migrate(Conn(), [])  # type: ignore[arg-type, unused-ignore]
    assert executed[0] == migrate.SYSTEM_SCOPE_SQL
