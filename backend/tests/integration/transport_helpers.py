"""Sefer/irsaliye entegrasyon testlerinin ortak yardımcıları (kartlar, sefer, koçan, denetim)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.integration.api_helpers import login_headers
from tests.integration.conftest import Account
from tests.integration.sql_helpers import run_sql

JOBS = "/api/v1/transport-jobs"
SERIES = "/api/v1/note-series"
AccountFactory = Callable[..., Account]
Headers = dict[str, str]


def data_of(response: Any) -> Any:
    return response.json()["data"]


def error_of(response: Any) -> dict[str, Any]:
    return dict(response.json()["error"])


def post_card(client: TestClient, headers: Headers, path: str, body: dict[str, Any]) -> int:
    response = client.post(f"/api/v1/{path}", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return int(data_of(response)["id"])


def make_cards(client: TestClient, headers: Headers) -> dict[str, int]:
    """Bir sefer için gereken kartlar. Gönderen/alıcının ADRESİ vardır (BR-NOTE-01 şartı)."""
    key = uuid.uuid4().int % 10_000_000  # her çağrıda farklı plaka
    return {
        "customer_id": post_card(
            client, headers, "parties", {"name": "Müşteri A.Ş.", "is_customer": True}
        ),
        "shipper_id": post_card(
            client,
            headers,
            "parties",
            {
                "name": "Gönderen Ltd.",
                "is_shipper": True,
                "address": "Dilovası OSB 4. Cad. No:12",
                "province_code": 41,  # Kocaeli
                "district_id": 2061,  # Dilovası
                "tax_office": "Dilovası VD",
                "tax_number": f"{uuid.uuid4().int % 10**10:010d}",
                "email": "sevkiyat@gonderen.example",
                "phone": "0262 555 01 02",
            },
        ),
        "receiver_id": post_card(
            client,
            headers,
            "parties",
            {
                "name": "Alıcı Ltd.",
                "is_receiver": True,
                "address": "Ostim OSB 1. Cad. No:3",
                "province_code": 6,  # Ankara
                "district_id": 1231,  # Çankaya
                "tax_office": "Çankaya VD",
                "tax_number": f"{uuid.uuid4().int % 10**10:010d}",
                "email": "depo@alici.example",
                "phone": "0312 555 07 08",
            },
        ),
        "vehicle_id": post_card(
            client,
            headers,
            "vehicles",
            {"plate_number": f"34J{key}", "vehicle_type": "TRUCK", "ownership_type": "OWNED"},
        ),
        "driver_id": post_card(client, headers, "drivers", {"full_name": "Ali Yılmaz"}),
    }


def create_job(client: TestClient, headers: Headers, **body: Any) -> dict[str, Any]:
    response = client.post(JOBS, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return dict(data_of(response))


def patch_job(client: TestClient, headers: Headers, job: dict[str, Any], **changes: Any) -> Any:
    return client.patch(
        f"{JOBS}/{job['id']}", json={"row_version": job["row_version"], **changes}, headers=headers
    )


def operator(client: TestClient, create_account: AccountFactory) -> tuple[Account, Headers]:
    account = create_account(role="OPERATOR")
    return account, login_headers(client, account)


def audit_rows(engine: Engine, tenant_id: int, action: str, entity_id: int) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT changes FROM audit_log WHERE tenant_id = :t AND action = :a "
                "AND entity_id = :e ORDER BY id"
            ),
            {"t": tenant_id, "a": action, "e": entity_id},
        ).scalars()
        return [json.loads(row) if row else {} for row in rows]


def force_job(engine: Engine, job_id: int, **columns: str) -> None:
    """Durumu doğrudan SQL ile ayarlar (durum geçiş uç noktaları sonraki fazlarda)."""
    assignments = ", ".join(f"{name} = :{name}" for name in columns)
    run_sql(engine, f"UPDATE transport_jobs SET {assignments} WHERE id = :id", id=job_id, **columns)


def ready_job(
    client: TestClient, headers: Headers, cards: dict[str, int] | None = None, **overrides: Any
) -> dict[str, Any]:
    """İrsaliye düzenlenebilir (BR-NOTE-01'i karşılayan) bir taslak sefer."""
    cards = cards or make_cards(client, headers)
    body = {
        **cards,
        "origin_address": "Dilovası OSB, Kocaeli",
        "destination_address": "Eryaman Şantiyesi, Ankara",
        "cargo_description": "Torbalı çimento CEM II 42,5 R",
        "actual_quantity": "26",
        "unit": "TON",
        **overrides,
    }
    return create_job(client, headers, **body)


def workspace(
    client: TestClient, create_account: AccountFactory
) -> tuple[Account, Headers, Headers]:
    """Bir şirket: ADMIN (koçan yönetir) ve OPERATOR (irsaliye düzenler)."""
    admin = create_account(role="ADMIN")
    operator_account = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
    return admin, login_headers(client, admin), login_headers(client, operator_account)


def make_series(
    client: TestClient,
    admin_headers: Headers,
    code: str = "A",
    start: int = 1,
    end: int = 100,
    width: int = 6,
) -> dict[str, Any]:
    response = client.post(
        SERIES,
        json={"series_code": code, "start_number": start, "end_number": end, "number_width": width},
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    return dict(data_of(response))


def issue(
    client: TestClient,
    headers: Headers,
    job_id: int,
    key: str | None = None,
    body: dict[str, Any] | None = None,
) -> Any:
    request_headers = dict(headers)
    if key is not None:
        request_headers["Idempotency-Key"] = key
    return client.post(f"{JOBS}/{job_id}/issue-note", json=body, headers=request_headers)


def new_key() -> str:
    return uuid.uuid4().hex
