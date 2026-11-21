"""`tenants` tablosu: sistemi kullanan her nakliye şirketi (kiracı)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Integer, LargeBinary, Numeric, Unicode, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    # Taşıyıcı bilgileri: irsaliyeye basılır (snapshot'a kopyalanır).
    title: Mapped[str] = mapped_column(Unicode(200), nullable=False)
    tax_office: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    tax_number: Mapped[str] = mapped_column(Unicode(11), nullable=False)
    address: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    phone: Mapped[str | None] = mapped_column(Unicode(30), nullable=True)
    # Faturaya kopyalanan varsayılan oranlar (0.2000 = %20).
    default_vat_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, server_default=text("0.2000")
    )
    default_withholding_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, server_default=text("0.2000")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    # Logo (013). `deferred`: kullanıcı/tenant her yüklendiğinde (ör. her giriş) 512 KB'a kadar
    # ikili veri TAŞINMASIN; yalnızca açıkça istenince okunur.
    logo_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    logo_content_type: Mapped[str | None] = mapped_column(Unicode(50), nullable=True)
    logo_updated_at: Mapped[datetime | None] = mapped_column(DATETIME2_0, nullable=True)
    # Paket sınırları (015). Yönetici değiştiremez; yalnızca scripts/set_tenant_limits.py.
    max_users: Mapped[int | None] = mapped_column(Integer, nullable=True)  # NULL = sınırsız
    max_admins: Mapped[int | None] = mapped_column(Integer, nullable=True)  # NULL = sınırsız
    ai_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
