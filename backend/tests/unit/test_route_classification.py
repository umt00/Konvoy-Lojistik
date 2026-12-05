"""Her uç nokta bir erişim sınıfına sahip olmak zorundadır (yönerge AUTHZ-01, BR-SEC-03).

Sınıflar:
  * PUBLIC_ROUTES        : giriş GEREKTİRMEZ (gerekçesiyle). Liste dışında token'sız uç olamaz.
  * ANY_USER_ROUTES      : giriş gerekir ama özel izin gerekmez (gerekçesiyle).
  * Diğer HER uç         : `require_permission(...)` ile bir izin ister.

Yeni bir uç eklenince bu test KIRILIR, ta ki sınıfı bilinçli olarak belirlenene kadar: yanlışlıkla
herkese açık ya da yalnızca "giriş yeter" bir uç sessizce eklenemez. Bağımlılık ağacı gerçekten
gezilir (router düzeyindeki bağımlılıklar dahil); isim ya da yol tahminine dayanmaz.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.api.deps import get_current_context
from app.core.permissions import Permission
from app.main import create_app
from tests.unit.test_app_wiring import settings_for

PUBLIC_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/health"): "Hazırlık yoklaması (veritabanı dahil); veri döndürmez.",
    ("GET", "/health/live"): "Canlılık yoklaması; veritabanına gitmez, veri döndürmez.",
    ("POST", "/api/v1/auth/login"): "Giriş: kimlik henüz yok. Deneme sınırı var (BR-SEC-06).",
    ("POST", "/api/v1/auth/mfa/verify"): "Giriş 2. adım: parola adımının bileti ile korunur.",
    ("POST", "/api/v1/auth/mfa/resend"): "Giriş 2. adım: bilet + gönderim sınırı ile korunur.",
    ("POST", "/api/v1/auth/refresh"): "Token'ı serviste TAM doğrular (sürüm, MFA, 10 sa sınırı).",
    ("POST", "/api/v1/auth/accept-invite"): "Davet bağlantısındaki tek kullanımlık anahtar.",
    ("POST", "/api/v1/auth/forgot-password"): "Hesap var/yok sızdırmaz, gönderim sınırlı.",
    ("POST", "/api/v1/auth/reset-password"): "Sıfırlama bağlantısındaki tek kullanımlık anahtar.",
}

ANY_USER_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/auth/me"): "Kişinin kendi bilgisi.",
    ("POST", "/api/v1/auth/logout"): "Kişi yalnız kendi oturumlarını kapatır.",
    ("GET", "/api/v1/tenant"): "Şirket profili: irsaliye/fatura başlığı için her rol okur.",
    ("GET", "/api/v1/tenant/logo"): "Belge başlığındaki logo: her rol okur.",
}


def _dependency_calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield sub.call
        yield from _dependency_calls(sub)


def _permissions(calls: list[Callable[..., Any]]) -> list[Permission]:
    found: list[Permission] = []
    for call in calls:
        if getattr(call, "__qualname__", "") != "require_permission.<locals>.checker":
            continue
        cells = [cell.cell_contents for cell in call.__closure__ or ()]
        found.extend(value for value in cells if isinstance(value, Permission))
    return found


def classify(app: FastAPI) -> dict[tuple[str, str], tuple[bool, list[Permission]]]:
    """(yöntem, yol) -> (giriş gerekiyor mu, istenen izinler)."""
    result: dict[tuple[str, str], tuple[bool, list[Permission]]] = {}
    for top in app.routes:
        contexts = getattr(top, "effective_route_contexts", None)
        if contexts is None:
            continue  # /docs, /openapi.json: FastAPI'nin kendi sayfaları (prod'da kapalı)
        for context in contexts():
            route = context.original_route
            if not isinstance(route, APIRoute) or context.dependant is None:
                continue
            calls = list(_dependency_calls(context.dependant))
            authenticated = get_current_context in calls
            for method in route.methods or ():
                result[(method, context.path)] = (authenticated, _permissions(calls))
    return result


ROUTES = classify(create_app(settings_for(mfa_enabled=False)))


def test_classifier_sees_every_documented_route() -> None:
    # Gezinme bir rotayı kaçırırsa aşağıdaki testler boşuna geçerdi.
    schema = create_app(settings_for(mfa_enabled=False)).openapi()["paths"]
    documented = {(m.upper(), p) for p, ops in schema.items() for m in ops}
    assert documented == set(ROUTES)
    assert len(ROUTES) > 60


def test_only_listed_routes_are_public() -> None:
    public = {key for key, (authenticated, _) in ROUTES.items() if not authenticated}
    unexpected = public - PUBLIC_ROUTES.keys()
    assert not unexpected, f"Giriş istemeyen ama listede olmayan uç(lar): {sorted(unexpected)}"


def test_public_routes_really_need_no_login() -> None:
    # Listede durup aslında giriş isteyen uç: liste yanıltıcı olmasın.
    wrong = [key for key in PUBLIC_ROUTES if ROUTES[key][0]]
    assert not wrong, f"PUBLIC listesinde ama giriş istiyor: {wrong}"


def test_every_other_route_requires_a_permission() -> None:
    missing = sorted(
        key
        for key, (authenticated, permissions) in ROUTES.items()
        if authenticated and not permissions and key not in ANY_USER_ROUTES
    )
    assert not missing, (
        f"İzin kontrolü olmayan uç(lar): {missing}. `require_permission(...)` ekleyin ya da "
        "ANY_USER_ROUTES listesine gerekçesiyle koyun."
    )


def test_any_user_routes_are_authenticated_and_have_no_extra_permission() -> None:
    for key in ANY_USER_ROUTES:
        authenticated, permissions = ROUTES[key]
        assert authenticated, f"{key}: giriş istemiyor"
        assert not permissions, f"{key}: izin istiyor, ANY_USER listesinden çıkarın"


def test_lists_have_no_stale_entries() -> None:
    stale = (PUBLIC_ROUTES.keys() | ANY_USER_ROUTES.keys()) - ROUTES.keys()
    assert not stale, f"Artık var olmayan uç(lar) listede: {sorted(stale)}"
