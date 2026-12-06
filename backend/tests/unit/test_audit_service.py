"""Denetim kaydı yardımcıları: diff, gizli alan süzgeci (veritabanı gerekmez)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.context import Role
from app.services.audit_service import (
    FORBIDDEN_FIELDS,
    MAX_VALUE_LENGTH,
    AuditAction,
    AuditService,
    created,
    detail,
    diff,
)


def test_diff_lists_only_changed_fields() -> None:
    result = diff({"role": "OPERATOR", "email": "a@x.com"}, {"role": "ADMIN", "email": "a@x.com"})
    assert result == {"role": {"old": "OPERATOR", "new": "ADMIN"}}


def test_diff_with_nothing_changed_is_empty() -> None:
    assert diff({"a": 1}, {"a": 1}) == {}


def test_created_records_every_field_with_old_none() -> None:
    assert created({"email": "a@x.com"}) == {"email": {"old": None, "new": "a@x.com"}}


def test_detail_uses_the_same_shape() -> None:
    assert detail(reason="wrong_password") == {"reason": {"old": None, "new": "wrong_password"}}


@pytest.mark.parametrize(
    "field",
    [
        "password",
        "password_hash",
        "passwordHash",
        "new_password",
        "token",
        "token_hash",
        "code",
        "code_hash",
        "secret",
        "challenge_token",
        "access-token",
    ],
)
def test_secret_fields_never_reach_the_audit_log(field: str) -> None:
    assert diff({field: "eski"}, {field: "yeni"}) == {}
    assert created({field: "x"}) == {}
    assert detail(**{field: "x"}) == {}


def test_forbidden_list_is_normalized_lowercase_without_separators() -> None:
    assert all(name == name.lower() and "_" not in name for name in FORBIDDEN_FIELDS)


def test_values_are_json_safe_and_truncated() -> None:
    result = diff(
        {}, {"role": Role.ADMIN, "when": datetime(2026, 10, 27, 9, 30, tzinfo=UTC), "n": "x" * 900}
    )
    assert result["role"]["new"] == "ADMIN"
    assert result["when"]["new"] == "2026-10-27T09:30:00+00:00"
    assert len(result["n"]["new"]) == MAX_VALUE_LENGTH
    json.dumps(result)  # serileştirilebilmeli


def test_record_filters_secret_fields_even_if_caller_skips_diff() -> None:
    added: list[Any] = []

    class FakeSession:
        # Repository, Session'ı şirkete bağlar (RLS etiketi, app/core/tenant_scope.py).
        def __init__(self) -> None:
            self.info: dict[str, Any] = {}

        def get_transaction(self) -> None:
            return None

        def add(self, entry: Any) -> None:
            added.append(entry)

        def flush(self) -> None:
            return None

    service = AuditService(FakeSession())  # type: ignore[arg-type]
    service.record(
        tenant_id=1,
        actor=None,
        action=AuditAction.USER_INVITED,
        entity_type="user",
        changes={"password_hash": {"old": None, "new": "SIR"}, "role": {"old": None, "new": "X"}},
    )
    assert "SIR" not in (added[0].changes or "")
    assert json.loads(added[0].changes) == {"role": {"old": None, "new": "X"}}
