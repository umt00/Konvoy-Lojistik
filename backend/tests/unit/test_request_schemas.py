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


# ------------------------------------------------------------------ bağlantı anahtarı (AUTH-05)


def test_no_route_carries_a_secret_in_the_url() -> None:
    # Adresteki (yol/sorgu) değer erişim log'una, tarayıcı geçmişine ve Referer'a düşer. Davet ve
    # sıfırlama anahtarı e-posta bağlantısında `#` sonrasında durur (sunucuya hiç gitmez) ve API'ye
    # POST gövdesinde gelir.
    secret_words = ("token", "secret", "password", "code", "key")
    leaks = sorted(
        f"{method.upper()} {path}: {param['name']}"
        for path, operations in APP.openapi()["paths"].items()
        for method, operation in operations.items()
        for param in operation.get("parameters", [])
        if param["in"] in ("path", "query")
        and any(word in param["name"].lower() for word in secret_words)
    )
    assert not leaks, f"Gizli değer adreste taşınıyor: {leaks}"


# ------------------------------------------------------------------ alan uzunlukları (API-02)


def _request_schema_names() -> set[str]:
    schema = APP.openapi()
    components = schema["components"]["schemas"]

    def refs(node: Any, found: set[str]) -> None:
        if isinstance(node, dict):
            if "$ref" in node:
                found.add(node["$ref"].rsplit("/", 1)[-1])
            for value in node.values():
                refs(value, found)
        elif isinstance(node, list):
            for value in node:
                refs(value, found)

    names: set[str] = set()
    for operations in schema["paths"].values():
        for operation in operations.values():
            refs(operation.get("requestBody", {}), names)
    pending = list(names)
    while pending:  # iç içe modeller
        more: set[str] = set()
        refs(components[pending.pop()], more)
        pending.extend(more - names)
        names |= more
    return names


def _unbounded(node: Any, path: str, found: list[str]) -> None:
    if isinstance(node, dict):
        variants = node.get("anyOf", [])
        # Ondalık (Decimal) alan: sayı ya da metin kabul eder; uzunluğu max_digits sınırlar.
        decimal = any(v.get("type") == "number" for v in variants if isinstance(v, dict))
        for key, value in node.items():
            if key == "anyOf" and decimal:
                continue
            _unbounded(value, f"{path}.{key}", found)
        pattern = str(node.get("pattern", ""))
        bounded = any(k in node for k in ("maxLength", "enum", "const", "format")) or (
            pattern.startswith("^") and pattern.endswith("$") and "*" not in pattern
        )
        if node.get("type") == "string" and not bounded:
            found.append(path)
        if node.get("type") == "array" and "maxItems" not in node:
            found.append(f"{path} (liste)")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _unbounded(value, f"{path}[{index}]", found)


def test_every_request_string_and_list_is_bounded() -> None:
    components = APP.openapi()["components"]["schemas"]
    names = _request_schema_names()
    assert len(names) >= 30
    found: list[str] = []
    for name in sorted(names):
        _unbounded(components[name], name, found)
    # Gövdenin en dış katmanı (ör. toplu fiyatlamadaki liste) isimli şema olmayabilir.
    for path, operations in APP.openapi()["paths"].items():
        for method, operation in operations.items():
            for media, body in operation.get("requestBody", {}).get("content", {}).items():
                _unbounded(body.get("schema", {}), f"{method.upper()} {path} [{media}]", found)
    assert not found, f"Üst sınırı olmayan istek alanları: {found}"
