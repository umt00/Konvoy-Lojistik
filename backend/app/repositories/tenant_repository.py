"""Tenant (şirket) profili veri erişimi.

`tenants` tablosunun KENDİSİ tenant'tır ve `tenant_id` kolonu taşımaz (`TenantOwned` değil), bu
yüzden `TenantRepository` tabanını kullanmaz. Güvence aynıdır: repository YALNIZ kendi
`tenant_id`'sine (JWT'den gelen) bağlıdır ve başka bir şirketin satırını okuyamaz.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.core.tenant_scope import bind_tenant
from app.models.tenant import Tenant


class TenantProfileRepository:
    def __init__(self, session: Session, tenant_id: int) -> None:
        bind_tenant(session, tenant_id)  # RLS etiketi (bkz. repositories/base.py)
        self._session = session
        self._tenant_id = tenant_id

    def get(self) -> Tenant | None:
        """Profil. `logo_data` YÜKLENMEZ (deferred): 512 KB'a kadar ikili veri taşımayalım."""
        return self._session.execute(
            select(Tenant).where(Tenant.id == self._tenant_id)
        ).scalar_one_or_none()

    def get_with_logo(self) -> Tenant | None:
        """Logo baytlarıyla birlikte (yalnız logo servis edilirken)."""
        return self._session.execute(
            select(Tenant).where(Tenant.id == self._tenant_id).options(undefer(Tenant.logo_data))
        ).scalar_one_or_none()
