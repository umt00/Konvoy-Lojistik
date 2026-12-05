"""İstek izleme kimliği (request_id) ara katmanı.

Her isteğe benzersiz bir kimlik verilir; yanıtın `X-Request-ID` başlığında ve yanıt zarfının
`meta.request_id` alanında döner. Kullanıcı bir hata bildirdiğinde bu kimlik, sunucu
log'larında o isteği bulmayı kolaylaştırır.

Saf ASGI olarak yazıldı (BaseHTTPMiddleware değil): hata yakalayıcılarla ve akış (streaming)
yanıtlarla sorunsuz çalışır.
"""

from __future__ import annotations

import re
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.client_ip import resolve_client_ip
from app.core.config import IPNetwork
from app.core.request_meta import reset_request_meta, set_request_meta

HEADER_NAME = "X-Request-ID"
FORWARDED_FOR = b"x-forwarded-for"  # ASGI başlık adları küçük harflidir
# İstemci kendi kimliğini gönderebilir (örn. ön yüz ya da bir ağ geçidi). Log satırına
# yazılacağı için yalnızca güvenli karakterlere ve makul uzunluğa izin verilir; böylece
# satır sonu gibi karakterlerle log kirletilemez ("log injection").
VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{8,64}")


class RequestIdMiddleware:
    """`scope["state"]["request_id"]` değerini atar ve yanıt başlığına ekler."""

    def __init__(self, app: ASGIApp, trusted_proxies: tuple[IPNetwork, ...] = ()) -> None:
        self.app = app
        # Yalnızca bu ağlardan gelen istekte X-Forwarded-For okunur (app/core/client_ip.py).
        self.trusted_proxies = trusted_proxies

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get(HEADER_NAME)
        request_id = incoming if incoming and VALID_REQUEST_ID.fullmatch(incoming) else uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[HEADER_NAME] = request_id
            await send(message)

        # Denetim kaydı ve deneme sınırı için izleme bilgisi (servisler Request görmez).
        client = scope.get("client")
        client_ip = resolve_client_ip(
            client[0] if client else None,
            [value.decode("latin-1") for name, value in scope["headers"] if name == FORWARDED_FOR],
            self.trusted_proxies,
        )
        tokens = set_request_meta(request_id, client_ip)
        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            reset_request_meta(tokens)


def request_id_of(request: Request) -> str | None:
    """Geçerli isteğin izleme kimliği (ara katman çalışmadıysa None)."""
    value = getattr(request.state, "request_id", None)
    return str(value) if value else None
