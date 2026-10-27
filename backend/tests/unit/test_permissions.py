"""İzin kataloğu ve şablon roller (core/permissions.py)."""

from __future__ import annotations

import pytest

from app.core.context import Role
from app.core.permissions import (
    ALL_PERMISSIONS,
    ROLE_PERMISSIONS,
    Permission,
    permissions_of,
)

P = Permission


def test_every_role_has_a_permission_set() -> None:
    assert set(ROLE_PERMISSIONS) == set(Role)


def test_admin_has_every_permission() -> None:
    # Yeni izin eklenir de ADMIN'e verilmesi unutulursa bu test kırılır.
    assert permissions_of(Role.ADMIN) == ALL_PERMISSIONS


@pytest.mark.parametrize("permission", sorted(ALL_PERMISSIONS))
def test_viewer_can_never_write(permission: Permission) -> None:
    granted = permission in permissions_of(Role.VIEWER)
    if not permission.value.endswith(":read"):
        assert not granted, f"VIEWER yazma izni almamalı: {permission}"


def test_viewer_reads_everything_except_the_audit_log() -> None:
    reads = {p for p in ALL_PERMISSIONS if p.value.endswith(":read")}
    assert permissions_of(Role.VIEWER) == reads - {P.AUDIT_READ}


def test_dispatcher_prepares_and_prints_notes_only() -> None:
    granted = permissions_of(Role.DISPATCHER)
    assert {P.TRANSPORT_READ, P.TRANSPORT_WRITE, P.NOTE_PRINT, P.MASTER_READ} == granted
    for forbidden in (P.NOTE_CANCEL, P.MASTER_WRITE, P.INVOICE_READ, P.LEDGER_READ, P.USER_MANAGE):
        assert forbidden not in granted


def test_finance_handles_money_but_does_not_write_transport() -> None:
    granted = permissions_of(Role.FINANCE)
    assert {P.INVOICE_WRITE, P.LEDGER_WRITE, P.PAYROLL_READ, P.TRANSPORT_READ} <= granted
    for forbidden in (P.TRANSPORT_WRITE, P.NOTE_PRINT, P.LEDGER_OPENING, P.USER_MANAGE):
        assert forbidden not in granted


def test_operator_cannot_touch_money_or_users() -> None:
    granted = permissions_of(Role.OPERATOR)
    assert {P.TRANSPORT_WRITE, P.NOTE_CANCEL, P.MASTER_WRITE, P.EXPENSE_WRITE} <= granted
    for forbidden in (P.INVOICE_READ, P.LEDGER_WRITE, P.USER_MANAGE, P.AUDIT_READ):
        assert forbidden not in granted


def test_only_admin_manages_users_and_reads_the_audit_log() -> None:
    for role in Role:
        privileged = {P.USER_MANAGE, P.AUDIT_READ} <= permissions_of(role)
        assert privileged == (role is Role.ADMIN)


def test_unknown_role_gets_nothing() -> None:
    assert permissions_of("HACKER") == frozenset()  # type: ignore[arg-type]
