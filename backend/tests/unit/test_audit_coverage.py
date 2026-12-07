"""Her YAZAN uç nokta denetim kaydı üretmek zorundadır (ADR-14).

Yeni bir POST/PUT/PATCH/DELETE uç noktası eklenince bu test KIRILIR; geliştirici ya uç noktayı
`AUDITED_ROUTES` listesine ekler (ve audit çağrısını + davranış testini yazar) ya da
`EXEMPT_ROUTES` listesine GEREKÇESİYLE koyar. Böylece denetimsiz uç nokta sessizce eklenemez.
"""

from __future__ import annotations

import os
import secrets

os.environ.setdefault("JWT_SECRET", secrets.token_hex(32))

from app.main import create_app

WRITE_METHODS = {"post", "put", "patch", "delete"}

# (yöntem, yol) -> yazdığı AuditAction(lar). Davranış testi: integration/test_audit_log.py
AUDITED_ROUTES: dict[tuple[str, str], str] = {
    ("post", "/api/v1/auth/login"): "LOGIN_SUCCEEDED / LOGIN_FAILED",
    ("post", "/api/v1/auth/mfa/verify"): "LOGIN_SUCCEEDED / MFA_FAILED",
    ("post", "/api/v1/auth/logout"): "LOGOUT",
    ("post", "/api/v1/auth/accept-invite"): "INVITE_ACCEPTED",
    ("post", "/api/v1/auth/forgot-password"): "PASSWORD_RESET_REQUESTED",
    ("post", "/api/v1/auth/reset-password"): "PASSWORD_RESET_COMPLETED",
    ("post", "/api/v1/users"): "USER_INVITED",
    ("post", "/api/v1/users/{user_id}/resend-invite"): "USER_INVITE_RESENT",
    ("post", "/api/v1/users/{user_id}/deactivate"): "USER_DEACTIVATED",
    ("post", "/api/v1/users/{user_id}/activate"): "USER_ACTIVATED",
    ("patch", "/api/v1/users/{user_id}/role"): "USER_ROLE_CHANGED",
    ("patch", "/api/v1/tenant"): "TENANT_PROFILE_UPDATED",
    ("post", "/api/v1/tenant/logo"): "TENANT_LOGO_CHANGED",
    ("delete", "/api/v1/tenant/logo"): "TENANT_LOGO_CHANGED",
    ("post", "/api/v1/transport-jobs"): "JOB_CREATED",
    ("patch", "/api/v1/transport-jobs/{job_id}"): "JOB_UPDATED",
    ("post", "/api/v1/transport-jobs/{job_id}/duplicate"): "JOB_DUPLICATED",
    ("post", "/api/v1/transport-jobs/{job_id}/issue-note"): "NOTE_ISSUED",
    ("post", "/api/v1/expenses"): "EXPENSE_RECORDED",
    ("post", "/api/v1/expenses/{expense_id}/cancel"): "EXPENSE_CANCELLED",
    ("post", "/api/v1/ledger/payments"): "LEDGER_PAYMENT_RECORDED",
    ("post", "/api/v1/ledger/entries/{entry_id}/reverse"): "LEDGER_ENTRY_REVERSED",
    ("post", "/api/v1/ledger/opening"): "LEDGER_OPENING_RECORDED",
    ("post", "/api/v1/invoices"): "INVOICE_CREATED",
    ("post", "/api/v1/invoices/{invoice_id}/issue"): "INVOICE_ISSUED",
    ("post", "/api/v1/invoices/{invoice_id}/cancel"): "INVOICE_CANCELLED",
    ("patch", "/api/v1/invoices/{invoice_id}/external-number"): "INVOICE_EXTERNAL_NUMBER_SET",
    ("post", "/api/v1/transport-jobs/bulk-pricing"): "JOB_PRICING_UPDATED",
    ("post", "/api/v1/transport-jobs/{job_id}/deliver"): "JOB_DELIVERED",
    ("post", "/api/v1/transport-jobs/{job_id}/cancel"): "JOB_CANCELLED (+ NOTE_CANCELLED)",
    ("post", "/api/v1/transport-notes/{note_id}/print"): "NOTE_PRINTED",
    ("post", "/api/v1/transport-notes/{note_id}/confirm-print"): "NOTE_PRINT_CONFIRMED",
    ("post", "/api/v1/transport-notes/{note_id}/cancel"): "NOTE_CANCELLED",
    ("post", "/api/v1/parties"): "PARTY_CREATED",
    ("patch", "/api/v1/parties/{party_id}"): "PARTY_UPDATED",
    ("post", "/api/v1/vehicles"): "VEHICLE_CREATED",
    ("patch", "/api/v1/vehicles/{vehicle_id}"): "VEHICLE_UPDATED",
    ("post", "/api/v1/drivers"): "DRIVER_CREATED",
    ("patch", "/api/v1/drivers/{driver_id}"): "DRIVER_UPDATED",
    ("post", "/api/v1/note-series"): "SERIES_CREATED (+ SERIES_DEACTIVATED: tükenmiş eski aralık)",
    ("post", "/api/v1/note-series/{series_id}/deactivate"): "SERIES_DEACTIVATED",
}

# Denetim kaydı gerektirmeyen yazan uç noktalar ve NEDENİ.
EXEMPT_ROUTES: dict[tuple[str, str], str] = {
    ("post", "/api/v1/ai/parse-dispatch"): (
        "Yalnızca OKUR ve öneri döner; hiçbir şey kaydetmez (BR-AI-01). Gönderilen metin ve yanıt "
        "log'a yazılmaz (BR-AI-05); kullanım yalnız uzunluk/süre/kaynak olarak loglanır."
    ),
    ("post", "/api/v1/auth/refresh"): (
        "Yalnızca geçerli oturumun token'ını yeniler; kalıcı veri değişmez. Her yenileme "
        "denetime yazılsaydı ekran açık kaldıkça kayıt şişerdi (girişin kendisi zaten kayıtlı)."
    ),
    ("post", "/api/v1/auth/mfa/resend"): (
        "Yalnızca bekleyen giriş kodunu yeniler; kalıcı iş verisi değişmez "
        "(sayaçlar login_codes'ta)."
    ),
}


def test_every_write_route_is_audited_or_explicitly_exempt() -> None:
    paths = create_app().openapi()["paths"]
    writes = {
        (method, path)
        for path, operations in paths.items()
        for method in operations
        if method in WRITE_METHODS
    }
    unknown = writes - AUDITED_ROUTES.keys() - EXEMPT_ROUTES.keys()
    assert not unknown, (
        f"Denetim kaydı kararı verilmemiş yazan uç nokta(lar): {sorted(unknown)}. "
        "AUDITED_ROUTES'a ekleyin (audit çağrısı + test) ya da EXEMPT_ROUTES'a gerekçeyle koyun."
    )


def test_lists_have_no_stale_entries() -> None:
    paths = create_app().openapi()["paths"]
    existing = {(m, p) for p, ops in paths.items() for m in ops}
    stale = (AUDITED_ROUTES.keys() | EXEMPT_ROUTES.keys()) - existing
    assert not stale, f"Artık var olmayan uç noktalar listede duruyor: {sorted(stale)}"
