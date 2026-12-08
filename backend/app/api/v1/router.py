"""`/api/v1` altındaki tüm router'ları tek yerde toplar.

Yeni modül eklenince (parties, vehicles, transport_jobs ...) buraya `include_router` ile
eklenir. Korumalı router'lar `dependencies=[Depends(get_current_context)]` ile tanımlanır
(bkz. api/deps.py, BR-SEC-01).
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    account,
    ai,
    audit,
    auth,
    dashboard,
    drivers,
    expenses,
    invoices,
    ledger,
    locations,
    note_series,
    parties,
    party_ledger,
    tenant,
    transport_jobs,
    transport_notes,
    users,
    vehicles,
)

api_v1_router = APIRouter()
api_v1_router.include_router(auth.router)
api_v1_router.include_router(account.router)
api_v1_router.include_router(users.router)
api_v1_router.include_router(audit.router)
api_v1_router.include_router(party_ledger.router)  # sabit yollar (/parties/balances) ÖNCE
api_v1_router.include_router(parties.router)
api_v1_router.include_router(locations.router)
api_v1_router.include_router(vehicles.router)
api_v1_router.include_router(drivers.router)
api_v1_router.include_router(note_series.router)
api_v1_router.include_router(tenant.router)
api_v1_router.include_router(transport_jobs.router)
api_v1_router.include_router(transport_notes.router)
api_v1_router.include_router(invoices.router)
api_v1_router.include_router(ledger.router)
api_v1_router.include_router(expenses.router)
api_v1_router.include_router(ai.router)
api_v1_router.include_router(dashboard.router)
