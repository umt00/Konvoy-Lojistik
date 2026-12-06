"""İstek gövdesi boyut sınırı (DOS, FILE-01): büyük gövdeyle bellek/işlemci tüketmeyi engeller.

İki katman:
  1. `Content-Length` sınırı aşıyorsa gövde HİÇ okunmaz, uygulama çalıştırılmadan 413 döner.
  2. Uzunluk bildirilmeden (chunked) gönderilen gövde okunurken sayılır; sınır aşıldığı anda
     `HTTPException(413)` fırlatılır. FastAPI bu hatayı sarmadan geçirir, hata yakalayıcı
     standart zarfla `PAYLOAD_TOO_LARGE` döner.

Ters vekil (Caddy) de aynı sınırı uygular; bu katman vekilsiz kurulumda (ör. Windows) da korur.
"""

from __future__ import annotations

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.envelope import fail
from app.core.errors import PAYLOAD_TOO_LARGE_MESSAGE, ErrorCode

STATUS = 413


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = _content_length(scope)
        if declared is not None and declared > self.max_bytes:
            await self._reject(scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise HTTPException(status_code=STATUS)
            return message

        await self.app(scope, limited_receive, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        request_id = scope.get("state", {}).get("request_id")
        body = fail(ErrorCode.PAYLOAD_TOO_LARGE.value, PAYLOAD_TOO_LARGE_MESSAGE, request_id)
        # Gövde okunmadan bağlantı kapatılsın: istemci kalan veriyi göndermeye devam etmesin.
        response = JSONResponse(
            status_code=STATUS,
            content=body.model_dump(mode="json"),
            headers={"Connection": "close"},
        )
        await response(scope, receive, send)


def _content_length(scope: Scope) -> int | None:
    for name, value in scope["headers"]:
        if name == b"content-length":
            text = value.decode("latin-1").strip()
            return int(text) if text.isdigit() else None
    return None
