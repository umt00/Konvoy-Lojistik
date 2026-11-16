"""Koçan aralığı uç noktaları (ADR-03, D7, AT-01): gerçek SQL Server + HTTP.

Odak: aralık çakışması numara yeniden kullanımını engeller (BR-NOTE-08), tükenmiş aralık yenisi
eklenirken otomatik pasifleşir (D7), eşzamanlı iki ekleme tutarlı kalır.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.integration.api_helpers import login_headers
from tests.integration.conftest import Account
from tests.integration.sql_helpers import run_sql, scalar

SERIES = "/api/v1/note-series"
AccountFactory = Callable[..., Account]


def _create(
    client: TestClient,
    headers: dict[str, str],
    code: str = "A",
    start: int = 1,
    end: int = 100,
    **kw: Any,
) -> Any:
    return client.post(
        SERIES,
        json={"series_code": code, "start_number": start, "end_number": end, **kw},
        headers=headers,
    )


def _exhaust(engine: Engine, series_id: int) -> None:
    """Koçanı 'bitmiş' yapar (next_number = end_number + 1). Sahip hesabıyla doğrudan SQL."""
    run_sql(
        engine, "UPDATE note_series SET next_number = end_number + 1 WHERE id = :i", i=series_id
    )


def _audit(engine: Engine, tenant_id: int, action: str, entity_id: int) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT changes FROM audit_log WHERE tenant_id = :t AND action = :a "
                "AND entity_id = :e"
            ),
            {"t": tenant_id, "a": action, "e": entity_id},
        ).scalars()
        return [json.loads(row) for row in rows]


def _unique_code() -> str:
    return "S" + uuid.uuid4().hex[:8].upper()


class TestCreate:
    def test_admin_creates_and_response_is_complete(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="ADMIN")
        headers = login_headers(client, account)
        response = _create(
            client, headers, code="a", start=1, end=500, description="Matbaa 2026/88"
        )
        assert response.status_code == 201, response.text
        series = response.json()["data"]
        assert series["series_code"] == "A"  # büyük harfe çevrildi
        assert (series["start_number"], series["end_number"]) == (1, 500)
        assert series["next_number"] == 1  # henüz kullanılmadı
        assert (series["remaining"], series["exhausted"]) == (500, False)
        assert (series["number_width"], series["is_active"]) == (6, True)
        assert series["description"] == "Matbaa 2026/88"
        assert "tenant_id" not in series

        rows = _audit(engine, account.tenant_id, "SERIES_CREATED", series["id"])
        assert rows[0]["series_code"]["new"] == "A"

    def test_next_number_starts_at_start_number(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        series = _create(client, headers, start=1000, end=1099).json()["data"]
        assert (series["next_number"], series["remaining"]) == (1000, 100)

    @pytest.mark.parametrize(
        "body",
        [
            {"series_code": "A", "start_number": 0, "end_number": 10},  # start > 0
            {"series_code": "A", "start_number": 10, "end_number": 9},  # end >= start
            {"series_code": "A", "start_number": 1, "end_number": 2_147_483_647},  # INT taşması
            {"series_code": "A", "start_number": 1, "end_number": 5, "number_width": 13},
            {"series_code": "A", "start_number": 1, "end_number": 5, "number_width": 0},
            {"series_code": "A-1", "start_number": 1, "end_number": 5},  # '-' belge no'sunu bozar
            {"series_code": "", "start_number": 1, "end_number": 5},
            {"series_code": "ABCDEFGHIJK", "start_number": 1, "end_number": 5},  # 11 > 10
            {"series_code": "A", "start_number": 1, "end_number": 5, "tenant_id": 9},
        ],
    )
    def test_invalid_input_is_422(
        self, client: TestClient, create_account: AccountFactory, body: dict[str, Any]
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        response = client.post(SERIES, json=body, headers=headers)
        assert response.status_code == 422, body

    def test_single_number_range_is_valid(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        series = _create(client, headers, start=7, end=7).json()["data"]
        assert (series["remaining"], series["exhausted"]) == (1, False)


class TestOverlapAndActiveRules:
    def test_overlapping_ranges_are_rejected_including_boundaries(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        code = _unique_code()
        first = _create(client, headers, code=code, start=100, end=200).json()["data"]
        assert first["id"] > 0

        for start, end in [(150, 250), (50, 100), (200, 300), (100, 200), (120, 130), (1, 999)]:
            response = _create(client, headers, code=code, start=start, end=end)
            assert response.status_code == 422, (start, end)
            detail = response.json()["error"]["details"][0]
            assert (detail["field"], detail["rule"]) == ("start_number", "range_overlap")

    def test_same_numbers_under_a_different_code_are_fine(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        assert _create(client, headers, code="A", start=1, end=100).status_code == 201
        assert _create(client, headers, code="B", start=1, end=100).status_code == 201

    def test_second_active_range_with_unexhausted_first_is_rejected(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        code = _unique_code()
        _create(client, headers, code=code, start=1, end=100)
        response = _create(client, headers, code=code, start=101, end=200)  # çakışmaz ama aktif var
        assert response.status_code == 422
        detail = response.json()["error"]["details"][0]
        assert (detail["field"], detail["rule"]) == ("series_code", "active_series_exists")

    def test_inactive_old_range_still_blocks_overlap_numbers_are_never_reused(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """BR-NOTE-08: pasif aralığın numaraları basılmış belgelerde olabilir; yeniden verilmez."""
        headers = login_headers(client, create_account(role="ADMIN"))
        code = _unique_code()
        old = _create(client, headers, code=code, start=1, end=10).json()["data"]
        assert client.post(f"{SERIES}/{old['id']}/deactivate", headers=headers).status_code == 200

        overlapping = _create(client, headers, code=code, start=5, end=20)
        assert overlapping.status_code == 422
        assert overlapping.json()["error"]["details"][0]["rule"] == "range_overlap"
        assert _create(client, headers, code=code, start=11, end=20).status_code == 201

    def test_d7_exhausted_active_range_is_auto_deactivated(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="ADMIN")
        headers = login_headers(client, account)
        code = _unique_code()
        old = _create(client, headers, code=code, start=1, end=10).json()["data"]
        _exhaust(engine, old["id"])

        new = _create(client, headers, code=code, start=11, end=20)
        assert new.status_code == 201, new.text

        listing = {s["id"]: s for s in client.get(SERIES, headers=headers).json()["data"]}
        assert listing[old["id"]]["is_active"] is False
        assert listing[old["id"]]["exhausted"] is True
        assert listing[new.json()["data"]["id"]]["is_active"] is True
        rows = _audit(engine, account.tenant_id, "SERIES_DEACTIVATED", old["id"])
        assert rows[0]["reason"]["new"] == "exhausted_replaced_by_new_range"

    def test_failed_create_leaves_exhausted_range_active(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Geçersiz yeni aralık (çakışma) hata verirse eski aralık YARIM pasifleşmemeli."""
        headers = login_headers(client, create_account(role="ADMIN"))
        code = _unique_code()
        old = _create(client, headers, code=code, start=1, end=10).json()["data"]
        _exhaust(engine, old["id"])

        assert _create(client, headers, code=code, start=5, end=15).status_code == 422  # çakışma
        listing = {s["id"]: s for s in client.get(SERIES, headers=headers).json()["data"]}
        assert listing[old["id"]]["is_active"] is True  # dokunulmadı


class TestDeactivate:
    def test_deactivate_then_conflict_on_repeat(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        account = create_account(role="ADMIN")
        headers = login_headers(client, account)
        series = _create(client, headers).json()["data"]

        first = client.post(f"{SERIES}/{series['id']}/deactivate", headers=headers)
        assert first.status_code == 200
        assert first.json()["data"]["is_active"] is False
        assert (
            _audit(engine, account.tenant_id, "SERIES_DEACTIVATED", series["id"])[0]["reason"][
                "new"
            ]
            == "manual"
        )

        again = client.post(f"{SERIES}/{series['id']}/deactivate", headers=headers)
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

    def test_deactivated_range_frees_the_active_slot(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        code = _unique_code()
        old = _create(client, headers, code=code, start=1, end=100).json()["data"]
        client.post(f"{SERIES}/{old['id']}/deactivate", headers=headers)
        assert _create(client, headers, code=code, start=101, end=200).status_code == 201

    def test_unknown_series_is_404(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        assert client.post(f"{SERIES}/999999999/deactivate", headers=headers).status_code == 404


class TestIsolationAndPermissions:
    def test_at01_each_tenant_has_its_own_series_a(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        """AT-01: A ve B kendi 'A' serisinde 1..100 tanımlar; birbirini etkilemez/görmez."""
        a = login_headers(client, create_account(role="ADMIN"))
        b = login_headers(client, create_account(role="ADMIN"))
        series_a = _create(client, a).json()["data"]
        assert _create(client, b).status_code == 201  # aynı kod+aralık, başka şirket: serbest

        assert [s["id"] for s in client.get(SERIES, headers=a).json()["data"]] == [series_a["id"]]
        assert len(client.get(SERIES, headers=b).json()["data"]) == 1

        # B, A'nın aralığını pasifleştiremez
        assert client.post(f"{SERIES}/{series_a['id']}/deactivate", headers=b).status_code == 404
        assert client.get(SERIES, headers=a).json()["data"][0]["is_active"] is True

    def test_operator_reads_but_cannot_manage(
        self, client: TestClient, create_account: AccountFactory
    ) -> None:
        admin = create_account(role="ADMIN")
        operator = create_account(role="OPERATOR", tenant_id=admin.tenant_id)
        admin_headers = login_headers(client, admin)
        op_headers = login_headers(client, operator)
        series = _create(client, admin_headers).json()["data"]

        assert client.get(SERIES, headers=op_headers).status_code == 200  # master:read
        assert _create(client, op_headers, code="Z").status_code == 403  # series:manage yok
        assert (
            client.post(f"{SERIES}/{series['id']}/deactivate", headers=op_headers).status_code
            == 403
        )

    @pytest.mark.parametrize("role", ["FINANCE", "DISPATCHER", "VIEWER"])
    def test_other_roles_cannot_manage(
        self, client: TestClient, create_account: AccountFactory, role: str
    ) -> None:
        headers = login_headers(client, create_account(role=role))
        assert client.get(SERIES, headers=headers).status_code == 200
        assert _create(client, headers).status_code == 403

    def test_is_active_filter(self, client: TestClient, create_account: AccountFactory) -> None:
        headers = login_headers(client, create_account(role="ADMIN"))
        old = _create(client, headers, code="A", start=1, end=10).json()["data"]
        client.post(f"{SERIES}/{old['id']}/deactivate", headers=headers)
        live = _create(client, headers, code="B", start=1, end=10).json()["data"]

        def ids(query: str) -> list[int]:
            return [s["id"] for s in client.get(f"{SERIES}{query}", headers=headers).json()["data"]]

        assert ids("?is_active=true") == [live["id"]]
        assert ids("?is_active=false") == [old["id"]]
        assert set(ids("")) == {old["id"], live["id"]}


class TestConcurrency:
    def test_two_admins_creating_overlapping_ranges_at_once_yield_exactly_one(
        self, client: TestClient, engine: Engine, create_account: AccountFactory
    ) -> None:
        """Eşzamanlı iki ekleme: biri 201, diğeri 422; ASLA ikisi başarılı ya da 500.

        İKİ savunma katmanı vardır ve bu test ikisini de doğrular:
          * DB (asıl güvence): filtreli UNIQUE `UX_note_series_active_code` tek aktif aralığı
            zorlar; kilit olmasa bile ikinci insert reddedilir.
          * Servis (UPDLOCK+HOLDLOCK): kaybeden, kazananın commit'ini BEKLER ve çakışmayı
            kendisi görür -> anlaşılır `range_overlap` hatası (DB'nin genel "unique" hatası değil).
        """
        account = create_account(role="ADMIN")
        headers = login_headers(client, account)
        generic_db_rule = 0

        for attempt in range(20):  # yarış tek denemede kaçabilir: çok tekrar
            code = _unique_code()
            payloads = [(code, 1, 100), (code, 50, 150)]  # kesişen iki aralık

            def create_one(args: tuple[str, int, int]) -> Any:
                return _create(client, headers, *args)

            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(create_one, payloads))

            statuses = sorted(r.status_code for r in responses)
            assert 500 not in statuses, f"deneme {attempt}: sunucu hatası {statuses}"
            assert statuses == [201, 422], f"deneme {attempt}: {statuses}"
            count = scalar(
                engine,
                "SELECT COUNT(*) FROM note_series WHERE tenant_id = :t AND series_code = :c",
                t=account.tenant_id,
                c=code,
            )
            assert count == 1, f"deneme {attempt}: {count} aralık yazıldı"

            loser = next(r for r in responses if r.status_code == 422)
            rule = loser.json()["error"]["details"][0]["rule"]
            if rule == "unique":  # DB kısıtı yakaladı: servis kilidi yarışı görmedi
                generic_db_rule += 1

        assert generic_db_rule == 0, (
            f"{generic_db_rule}/20 denemede kaybeden, kilit yerine DB kısıtına takıldı: "
            "UPDLOCK/HOLDLOCK çalışmıyor olabilir"
        )
