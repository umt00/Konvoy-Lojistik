"""`/api/v1` altındaki tüm router'ları tek yerde toplar.

Yeni modül eklenince (parties, vehicles, transport_jobs ...) buraya `include_router` ile
eklenir. Korumalı router'lar `dependencies=[Depends(get_current_context)]` ile tanımlanır
(bkz. api/deps.py, BR-SEC-01).
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import account, audit, auth, users

api_v1_router = APIRouter()
api_v1_router.include_router(auth.router)
api_v1_router.include_router(account.router)
api_v1_router.include_router(users.router)
api_v1_router.include_router(audit.router)
