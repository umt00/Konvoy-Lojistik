"""Standart yanıt zarfı (ADR-10).

Her yanıt (başarılı ya da hatalı) aynı biçimdedir; böylece arayüz tek bir kalıp bekler:

    { "success": true,  "data": {...}, "error": null, "meta": {"request_id": "..."} }
    { "success": false, "data": null,
      "error": {"code": "...", "message": "...", "details": [...]}, "meta": {...} }

Arayüz hata METNİNİ `code`'a göre seçer; `message` Türkçe ve kullanıcıya gösterilebilir.
"""

from __future__ import annotations

from pydantic import BaseModel


class ErrorDetail(BaseModel):
    """Alan bazlı hata ayrıntısı (ör. hangi alan, hangi kural)."""

    field: str
    rule: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] | None = None


class Meta(BaseModel):
    """İstek izleme kimliği ve (liste yanıtlarında) sayfalama bilgisi."""

    request_id: str | None = None
    page: int | None = None
    page_size: int | None = None
    total: int | None = None


class Envelope[T](BaseModel):
    """Genel yanıt zarfı. `T`, `data` alanının tipidir (OpenAPI'de görünür)."""

    success: bool
    data: T | None = None
    error: ErrorBody | None = None
    meta: Meta | None = None


def ok[T](data: T, request_id: str | None = None) -> Envelope[T]:
    """Başarılı yanıt zarfı üretir."""
    return Envelope[T](success=True, data=data, meta=Meta(request_id=request_id))


def fail(
    code: str,
    message: str,
    request_id: str | None = None,
    details: list[ErrorDetail] | None = None,
) -> Envelope[None]:
    """Hatalı yanıt zarfı üretir."""
    return Envelope[None](
        success=False,
        error=ErrorBody(code=code, message=message, details=details),
        meta=Meta(request_id=request_id),
    )
