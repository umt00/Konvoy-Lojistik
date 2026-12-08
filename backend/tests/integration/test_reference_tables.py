"""Referans (lookup) tabloları: veritabanındaki liste ile koddaki liste aynı mı, bağ işliyor mu.

* roles (023): users.role -> roles.code (FK_users_role). Kodlar `app.core.context.Role` ile aynı;
  Türkçe adlar ekrandaki etiketlerle (frontend/src/admin/roles.ts) aynı.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.core.context import Role
from tests.integration.conftest import Account

FRONTEND_ROLES = Path(__file__).resolve().parents[3] / "frontend" / "src" / "admin" / "roles.ts"


def _roles(engine: Engine) -> dict[str, str]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT code, name_tr FROM dbo.roles ORDER BY sort_order"))
        return {str(row[0]): str(row[1]) for row in rows}


def test_role_table_matches_the_role_enum(engine: Engine) -> None:
    assert list(_roles(engine)) == [role.value for role in Role]


def test_role_names_match_the_screen_labels(engine: Engine) -> None:
    labels = dict(re.findall(r'(\w+): "([^"]+)"', FRONTEND_ROLES.read_text(encoding="utf-8")))
    assert _roles(engine) == labels


def test_user_role_must_exist_in_the_role_table(
    engine: Engine, create_account: Callable[..., Account]
) -> None:
    account = create_account(role="VIEWER")
    with pytest.raises(DBAPIError) as caught, engine.begin() as connection:
        connection.execute(
            text("UPDATE dbo.users SET role = N'SUPERUSER' WHERE id = :id"),
            {"id": account.user_id},
        )
    assert "FK_users_role" in str(caught.value.orig)

    with engine.begin() as connection:  # listede olan bir role geçiş serbest
        connection.execute(
            text("UPDATE dbo.users SET role = N'FINANCE' WHERE id = :id"), {"id": account.user_id}
        )
