"""`roles` tablosu: kullanıcı rolü referans listesi (bkz. database/migrations/023).

Tenant'sızdır ve uygulama yalnızca okur. Kodlar `app.core.context.Role` ile birebir aynıdır;
yetkiler `app.core.permissions` içindedir.
"""

from __future__ import annotations

from sqlalchemy import Unicode
from sqlalchemy.dialects.mssql import TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RoleDefinition(Base):
    __tablename__ = "roles"

    code: Mapped[str] = mapped_column(Unicode(20), primary_key=True)
    name_tr: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    description: Mapped[str] = mapped_column(Unicode(200), nullable=False)
    sort_order: Mapped[int] = mapped_column(TINYINT, nullable=False)
