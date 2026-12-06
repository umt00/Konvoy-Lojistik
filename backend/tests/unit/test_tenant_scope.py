"""Şirket etiketi (RLS, TEN-03): veritabanı gerektirmeyen kurallar.

Etiketin bağlantıya gerçekten yazıldığı ve havuzda sızmadığı entegrasyon testindedir
(tests/integration/test_row_level_security.py).
"""

from __future__ import annotations

import ast
from pathlib import Path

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


# ---------------------------------------------------------------- sistem kapsamı nerede açılır

APP_DIR = Path(__file__).resolve().parents[2] / "app"
# Şirket bilinmeden yapılması ZORUNLU olan iş: yalnız bu iki metot (yeni yer eklemek bilinçli
# bir karardır ve bu listeye yazılır).
ALLOWED_SYSTEM_SCOPE = {
    ("repositories/user_repository.py", "LoginLookupRepository.get_by_email"),
    (
        "repositories/account_token_repository.py",
        "AccountTokenLookupRepository.get_by_hash_for_update",
    ),
}


def _system_scope_calls() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in APP_DIR.rglob("*.py"):
        relative = path.relative_to(APP_DIR).as_posix()
        if relative == "core/tenant_scope.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for cls in [None, *[n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]]:
            body = tree.body if cls is None else cls.body
            for func in body:
                if not isinstance(func, ast.FunctionDef):
                    continue
                for node in ast.walk(func):
                    if (
                        isinstance(node, ast.Call)
                        and getattr(node.func, "id", None) == "system_scope"
                    ):
                        owner = f"{cls.name}.{func.name}" if cls else func.name
                        found.add((relative, owner))
    return found


def test_system_scope_is_opened_only_in_the_allowed_lookups() -> None:
    assert _system_scope_calls() == ALLOWED_SYSTEM_SCOPE


def test_only_tenant_scope_writes_the_session_context() -> None:
    offenders = [
        path.relative_to(APP_DIR).as_posix()
        for path in APP_DIR.rglob("*.py")
        if "sp_set_session_context" in path.read_text(encoding="utf-8")
        and path.name != "tenant_scope.py"
    ]
    assert offenders == []


# ------------------------------------------------------------- havuz temizliği ve istek bağlama


class _FakeCursor:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.executed: list[str] = []

    def execute(self, sql: str) -> None:
        if self.fail:
            raise RuntimeError("bağlantı koptu")
        self.executed.append(sql)

    def close(self) -> None:
        pass


class _FakeConnection:
    def __init__(self, fail: bool) -> None:
        self.cursor_obj = _FakeCursor(fail)
        self.rolled_back = False

    def cursor(self) -> _FakeCursor:
        return self.cursor_obj

    def rollback(self) -> None:
        self.rolled_back = True


class _FakeRecord:
    def __init__(self) -> None:
        self.invalidated = False

    def invalidate(self) -> None:
        self.invalidated = True


def test_checkin_clears_the_label_and_keeps_a_healthy_connection() -> None:
    connection, record = _FakeConnection(fail=False), _FakeRecord()
    tenant_scope.reset_connection_scope(connection, record)
    assert connection.cursor_obj.executed == [tenant_scope._CLEAR_CONTEXT_SQL]
    assert connection.rolled_back is True
    assert record.invalidated is False


def test_checkin_discards_a_connection_whose_label_cannot_be_cleared() -> None:
    """Etiketi silinemeyen bağlantı başka bir isteğe (başka şirkete) VERİLMEZ, atılır."""
    connection, record = _FakeConnection(fail=True), _FakeRecord()
    tenant_scope.reset_connection_scope(connection, record)
    assert record.invalidated is True


def test_the_request_session_is_bound_to_the_token_company() -> None:
    """get_current_context, isteğin Session'ını token'daki şirkete bağlar (repository'den önce)."""
    from app.api.deps import get_current_context
    from app.core.context import RequestContext, Role

    class _Service:
        def resolve_context(self, token: str) -> RequestContext:
            assert token == "tkn"
            return RequestContext(user_id=5, tenant_id=42, role=Role.VIEWER)

    session = Session()
    ctx = get_current_context("tkn", _Service(), session)  # type: ignore[arg-type]
    assert ctx.tenant_id == 42
    assert bound_tenant(session) == 42
    assert in_system_scope(session) is False
