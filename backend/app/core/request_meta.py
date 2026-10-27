"""İsteğe ait izleme bilgisi (request_id, istemci IP'si), denetim kaydına yazılmak üzere.

Servisler HTTP `Request` nesnesini görmez (ADR-06). Ara katman bu iki değeri istek başında bir
`ContextVar`'a koyar; `AuditService` oradan okar. Yalnızca OKUMA amaçlı izleme bilgisidir:
yetki ya da tenant kararı ASLA buradan verilmez (onlar `RequestContext`'ten gelir).

IP, doğrudan bağlanan istemcinin adresidir. `X-Forwarded-For` bilerek OKUNMAZ: istemci onu
kendisi yazabilir (sahte iz). Ters vekilin (Caddy) arkasında bu, vekilin adresi olur; güvenilir
vekil zinciri tanımlanana kadar kabul edilen sınırdır.
"""

from __future__ import annotations

from contextvars import ContextVar, Token

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_client_ip: ContextVar[str | None] = ContextVar("client_ip", default=None)


def set_request_meta(
    request_id: str | None, client_ip: str | None
) -> tuple[Token[str | None], Token[str | None]]:
    return _request_id.set(request_id), _client_ip.set(client_ip)


def reset_request_meta(tokens: tuple[Token[str | None], Token[str | None]]) -> None:
    _request_id.reset(tokens[0])
    _client_ip.reset(tokens[1])


def current_request_id() -> str | None:
    return _request_id.get()


def current_client_ip() -> str | None:
    return _client_ip.get()
