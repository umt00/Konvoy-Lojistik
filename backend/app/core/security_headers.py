"""Güvenlik başlıkları (FE-02): her API yanıtına tarayıcıyı koruyan başlıklar eklenir.

Bir uç kendi değerini verdiyse (ör. logo: kendi CSP ve önbellek kuralı) DOKUNULMAZ; burası
yalnızca eksik olanı tamamlar. API JSON döndürür: hiçbir şey çalıştırmaz, gömülmez, önbelleğe
alınmaz. Bu yüzden en sıkı değerler seçildi.

İstisna: geliştirmede açık olan Swagger sayfası (/docs) dış kaynaktan script yükler; sıkı CSP onu
bozacağı için yalnızca o sayfalara CSP konmaz. Prod'da /docs zaten kapalıdır.
HSTS yalnızca prod'da (HTTPS) eklenir; yerelde http://localhost'u tarayıcıya "yalnız HTTPS" diye
öğretmek geliştirmeyi bozar.
"""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

BASE_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Cross-Origin-Opener-Policy": "same-origin",
}
STRICT_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HSTS = "max-age=31536000"
DOCS_PATHS = ("/docs", "/docs/oauth2-redirect")


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool, docs_enabled: bool) -> None:
        self.app = app
        self.hsts = hsts
        self.docs_enabled = docs_enabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        defaults = dict(BASE_HEADERS)
        if not (self.docs_enabled and scope["path"] in DOCS_PATHS):
            defaults["Content-Security-Policy"] = STRICT_CSP
        if self.hsts:
            defaults["Strict-Transport-Security"] = HSTS

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in defaults.items():
                    if name not in headers:
                        headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)
