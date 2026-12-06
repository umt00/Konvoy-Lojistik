"""Uç noktalar için ortak yardımcılar: sayfalama parametreleri, hata açıklamaları, liste zarfı."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Query, Request

from app.core.envelope import Envelope, Meta
from app.core.middleware import request_id_of

# Sayfa numarası üst sınırı (API-03): çok büyük sayfa, veritabanına milyonlarca satırı atlatan
# (OFFSET) pahalı bir sorgu yaptırır. 10.000 x 100 = 1 milyon kayıt; ofis ölçeğinin çok üstü.
MAX_PAGE = 10_000
MAX_PAGE_SIZE = 100
Page = Annotated[
    int, Query(ge=1, le=MAX_PAGE, description=f"Sayfa numarası (1'den başlar, en çok {MAX_PAGE}).")
]
PageSize = Annotated[
    int,
    Query(ge=1, le=MAX_PAGE_SIZE, description=f"Sayfa başına kayıt (en çok {MAX_PAGE_SIZE})."),
]
SearchText = Annotated[str | None, Query(max_length=100, description="Aranacak metin.")]
ActiveFilter = Annotated[bool | None, Query(description="Yalnız aktif/pasif kayıtlar.")]

READ_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": Envelope[None], "description": "Giriş gerekli."},
    403: {"model": Envelope[None], "description": "Bu işlem için izin yok."},
    404: {"model": Envelope[None], "description": "Kayıt yok (ya da başka şirkete ait)."},
    422: {"model": Envelope[None], "description": "İstek geçersiz."},
}
WRITE_ERRORS: dict[int | str, dict[str, Any]] = {
    **READ_ERRORS,
    409: {"model": Envelope[None], "description": "Bu durumda yapılamaz."},
}


def paged[T](
    items: list[T], request: Request, *, page: int, page_size: int, total: int
) -> Envelope[list[T]]:
    """Sayfalı liste yanıtı: `meta` içinde page, page_size ve toplam kayıt sayısı."""
    return Envelope[list[T]](
        success=True,
        data=items,
        meta=Meta(request_id=request_id_of(request), page=page, page_size=page_size, total=total),
    )
