"""İstek gövdeleri bilinmeyen alanı REDDEDER (yönerge AUTHZ-05, API-01).

`extra="forbid"` olmayan bir şemada istemcinin gönderdiği fazla alan sessizce atılır. Bugün
yazılmasa bile, yarın şemaya aynı adla bir alan eklendiğinde istemci (ör. `role`, `tenant_id`)
beklenmedik bir değeri yazdırabilir (mass assignment). Bu test her uç noktanın gövde modelini ve
içindeki tüm modelleri (liste öğeleri, iç içe nesneler) gerçekten gezer.
"""

from __future__ import annotations

import types
from typing import Any, Union, get_args, get_origin

from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.main import create_app
from tests.unit.test_app_wiring import settings_for

APP = create_app(settings_for(mfa_enabled=False))


def _models_in(annotation: Any, seen: set[type[BaseModel]]) -> None:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation in seen:
            return
        seen.add(annotation)
        for field in annotation.model_fields.values():
            _models_in(field.annotation, seen)
        return
    if get_origin(annotation) in (Union, types.UnionType) or get_args(annotation):
        for arg in get_args(annotation):
            _models_in(arg, seen)


def request_models() -> dict[str, set[type[BaseModel]]]:
    """Uç nokta -> gövdesinde (iç içe dahil) kullanılan modeller."""
    found: dict[str, set[type[BaseModel]]] = {}
    for top in APP.routes:
        contexts = getattr(top, "effective_route_contexts", None)
        if contexts is None:
            continue
        for context in contexts():
            if context.dependant is None or not context.dependant.body_params:
                continue
            models: set[type[BaseModel]] = set()
            for param in context.dependant.body_params:
                _models_in(param.field_info.annotation, models)
            methods = ",".join(sorted(getattr(context.original_route, "methods", ()) or ()))
            found[f"{methods} {context.path}"] = models
    return found


def test_every_request_model_forbids_unknown_fields() -> None:
    models = request_models()
    assert len(models) >= 30  # gezinme gerçekten uçları buldu
    lenient = sorted(
        f"{route}: {model.__name__}"
        for route, used in models.items()
        for model in used
        if model.model_config.get("extra") != "forbid"
    )
    assert not lenient, f'extra="forbid" olmayan istek modelleri: {lenient}'


def test_nested_list_items_are_inspected() -> None:
    bulk = request_models()["POST /api/v1/transport-jobs/bulk-pricing"]
    assert {model.__name__ for model in bulk} >= {"BulkPricingItem"}


def test_unknown_field_is_rejected_on_login() -> None:
    client = TestClient(APP, raise_server_exceptions=False)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "a@example.com", "password": "x", "role": "ADMIN"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["rule"] == "extra_forbidden"


# --------------------------------------------------------------------------- sayfalama (API-03)


def test_every_paged_route_bounds_page_and_page_size() -> None:
    from app.api.v1._common import MAX_PAGE, MAX_PAGE_SIZE

    schema = APP.openapi()["paths"]
    paged = 0
    for path, operations in schema.items():
        for method, operation in operations.items():
            params = {p["name"]: p["schema"] for p in operation.get("parameters", [])}
            if "page" not in params:
                continue
            paged += 1
            where = f"{method.upper()} {path}"
            assert params["page"].get("maximum") == MAX_PAGE, where
            assert params["page_size"].get("maximum") == MAX_PAGE_SIZE, where
    assert paged >= 10


def test_page_above_limit_is_rejected_before_any_query() -> None:
    from app.api.deps import get_current_context
    from app.core.context import RequestContext, Role
    from app.core.db import get_session

    app = create_app(settings_for(mfa_enabled=False))
    app.dependency_overrides[get_current_context] = lambda: RequestContext(
        user_id=1, tenant_id=1, role=Role.ADMIN
    )
    app.dependency_overrides[get_session] = lambda: object()  # veritabanına gidilirse kırılır
    client = TestClient(app, raise_server_exceptions=False)

    too_far = client.get("/api/v1/parties", params={"page": 10_001})
    assert too_far.status_code == 422
    assert too_far.json()["error"]["details"][0]["field"] == "query.page"
    assert client.get("/api/v1/audit-log", params={"page_size": 101}).status_code == 422
