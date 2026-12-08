"""Referans (lookup) tabloları: veritabanındaki liste ile koddaki liste aynı mı, bağ işliyor mu.

* roles (023): users.role -> roles.code (FK_users_role). Kodlar `app.core.context.Role` ile aynı;
  Türkçe adlar ekrandaki etiketlerle (frontend/src/admin/roles.ts) aynı.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.core.context import Role
from tests.integration.api_helpers import login_headers
from tests.integration.conftest import Account
from tests.integration.transport_helpers import data_of, error_of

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


# ------------------------------------------------------------------------------ il / ilçe

PARTIES = "/api/v1/parties"
KOCAELI, GEBZE = 41, 1338
ISTANBUL, KADIKOY = 34, 1421


@pytest.fixture
def operator(client: TestClient, create_account: Callable[..., Account]) -> dict[str, str]:
    return login_headers(client, create_account(role="OPERATOR"))


def _create(client: TestClient, headers: dict[str, str], **fields: Any) -> Any:
    body = {"name": "Gebze Kum A.Ş.", "is_shipper": True, **fields}
    return client.post(PARTIES, json=body, headers=headers)


def test_location_list_has_81_provinces_and_973_districts(
    client: TestClient, operator: dict[str, str]
) -> None:
    response = client.get("/api/v1/locations", headers=operator)
    assert response.status_code == 200
    provinces = data_of(response)
    assert [p["code"] for p in provinces] == list(range(1, 82))
    assert sum(len(p["districts"]) for p in provinces) == 973
    kocaeli = provinces[KOCAELI - 1]
    assert kocaeli["name"] == "Kocaeli"
    assert {"id": GEBZE, "name": "Gebze"} in kocaeli["districts"]


def test_party_stores_codes_and_returns_names(client: TestClient, operator: dict[str, str]) -> None:
    created = data_of(_create(client, operator, province_code=KOCAELI, district_id=GEBZE))
    assert (created["province_name"], created["district_name"]) == ("Kocaeli", "Gebze")

    moved = client.patch(
        f"{PARTIES}/{created['id']}",
        json={"province_code": ISTANBUL, "district_id": KADIKOY},
        headers=operator,
    )
    assert (data_of(moved)["province_name"], data_of(moved)["district_name"]) == (
        "İstanbul",
        "Kadıköy",
    )


@pytest.mark.parametrize(
    ("fields", "rule"),
    [
        ({"province_code": ISTANBUL, "district_id": GEBZE}, "district_province_mismatch"),
        ({"district_id": GEBZE}, "district_province_mismatch"),
        ({"province_code": KOCAELI, "district_id": 9999}, "district_not_found"),
    ],
    ids=["başka ilin ilçesi", "il seçilmeden ilçe", "listede olmayan ilçe"],
)
def test_invalid_place_is_rejected_with_a_clear_rule(
    client: TestClient,
    operator: dict[str, str],
    fields: dict[str, int],
    rule: str,
) -> None:
    response = _create(client, operator, **fields)
    assert response.status_code == 422
    assert {"field": "district_id", "rule": rule} in error_of(response)["details"]


def test_changing_only_the_province_does_not_keep_a_foreign_district(
    client: TestClient, operator: dict[str, str]
) -> None:
    party = data_of(_create(client, operator, province_code=KOCAELI, district_id=GEBZE))
    response = client.patch(
        f"{PARTIES}/{party['id']}", json={"province_code": ISTANBUL}, headers=operator
    )
    assert response.status_code == 422
    assert error_of(response)["details"][0]["rule"] == "district_province_mismatch"


def test_database_rejects_a_district_of_another_province(
    engine: Engine, client: TestClient, operator: dict[str, str]
) -> None:
    """Servisi atlayan yazım (ör. elle SQL) da yanlış il-ilçe çifti kaydedemez."""
    party = data_of(_create(client, operator, province_code=KOCAELI, district_id=GEBZE))
    with pytest.raises(DBAPIError) as caught, engine.begin() as connection:
        connection.execute(
            text("UPDATE dbo.parties SET province_code = :p WHERE id = :id"),
            {"p": ISTANBUL, "id": party["id"]},
        )
    assert "FK_parties_district" in str(caught.value.orig)


@pytest.mark.parametrize("q", ["kocaeli", "KOCAELİ", "gebze"])
def test_search_finds_parties_by_province_or_district_name(
    client: TestClient, operator: dict[str, str], q: str
) -> None:
    party = data_of(_create(client, operator, province_code=KOCAELI, district_id=GEBZE))
    data_of(_create(client, operator, name="Kadıköy Ltd.", province_code=ISTANBUL))
    listing = client.get(PARTIES, params={"q": q}, headers=operator)
    assert [p["id"] for p in data_of(listing)] == [party["id"]]
