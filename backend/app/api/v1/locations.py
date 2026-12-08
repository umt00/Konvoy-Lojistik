"""`/api/v1/locations`: Türkiye il ve ilçe listesi (firma kartında seçim için).

Liste şirketten bağımsızdır ve yalnızca migration ile değişir; istemci uzun süre önbelleğe alır.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.deps import LocationServiceDep, MasterReadContext
from app.api.v1._common import READ_ERRORS
from app.core.envelope import Envelope, ok
from app.core.middleware import request_id_of
from app.schemas.location import ProvinceOut

router = APIRouter(prefix="/locations", tags=["İl / ilçe"])


@router.get(
    "",
    response_model=Envelope[list[ProvinceOut]],
    summary="İl ve ilçe listesi",
    responses=READ_ERRORS,
)
def list_locations(
    request: Request, response: Response, ctx: MasterReadContext, service: LocationServiceDep
) -> Envelope[list[ProvinceOut]]:
    response.headers["Cache-Control"] = "private, max-age=86400"
    return ok(service.list_all(ctx), request_id_of(request))
