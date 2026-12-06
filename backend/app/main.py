"""FastAPI uygulamasının giriş noktası.

Çalıştırma (geliştirme):   backend/scripts/dev.sh        -> http://localhost:8000/docs
Çalıştırma (sunucu/Docker): uvicorn app.main:app --host 0.0.0.0 --port 8000

`create_app()` bir FABRİKADIR: ayarları parametre alabildiği için testler kendi (sahte)
ayarlarıyla uygulama kurabilir. `app` adı ise uvicorn ve Dockerfile'ın beklediği biçimdir
ve ilk erişimde üretilir; böylece bu modülü içe aktarmak (import), ayarlar eksik olsa bile
hata vermez.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.v1.router import api_v1_router
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging_setup import configure_logging
from app.core.middleware import RequestIdMiddleware
from app.core.security_headers import SecurityHeadersMiddleware

API_DESCRIPTION = """
FTL (tam araç yük) nakliye ofisi için çok kiracılı operasyon ve finans API'si.

**Swagger'da giriş yapmak için**
1. `POST /api/v1/auth/login` ile e-posta ve parolanızı gönderin.
2. Yanıttaki `data.access_token` değerini kopyalayın.
3. Sağ üstteki **Authorize** düğmesine tıklayıp değeri yapıştırın, **Authorize** deyin.
4. `GET /api/v1/auth/me` ile token'ın çalıştığını deneyin.

Her yanıt aynı zarfı kullanır: `success`, `data`, `error`, `meta`.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    """Uygulamayı kurar: ara katmanlar, hata yakalayıcılar ve router'lar."""
    settings = settings or get_settings()
    docs = settings.docs_enabled
    # Testler (APP_ENV=test) pytest'in log yakalamasına karışmasın diye log kurulumu yapılmaz.
    if settings.app_env != "test":
        configure_logging(settings.effective_log_format)

    app = FastAPI(
        title="Konvoy FTL API",
        version="0.1.0",
        description=API_DESCRIPTION,
        # Prod'da Swagger ve OpenAPI şeması kapalı (gereksiz saldırı yüzeyi).
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
        # Sayfa yenilenince yapıştırılan token kaybolmasın.
        swagger_ui_parameters={"persistAuthorization": True},
    )

    # İlk eklenen ara katman en İÇTE çalışır. Boyut sınırı CORS ve request_id'nin içinde: 413
    # yanıtı da CORS başlıklarını (tarayıcı okuyabilsin) ve izleme kimliğini taşır.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )
    # En son eklenen ara katman en DIŞTA çalışır: request_id her yanıta (CORS dahil) eklenir.
    app.add_middleware(RequestIdMiddleware, trusted_proxies=settings.trusted_proxy_networks)
    # En dışta: hata, 413 ve CORS yanıtları da güvenlik başlıklarını taşır. (Beklenmeyen 500'ü
    # Starlette bu katmanın dışında üretir; canlıda Caddy o yanıta da varsayılan başlıkları ekler.)
    hsts = settings.app_env == "prod"
    app.add_middleware(SecurityHeadersMiddleware, hsts=hsts, docs_enabled=docs)

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_v1_router, prefix="/api/v1")
    return app


def __getattr__(name: str) -> FastAPI:
    """`app.main:app` ilk erişildiğinde uygulamayı üretir (modül düzeyinde `app = ...` yok)."""
    if name == "app":
        return create_app()
    raise AttributeError(name)
