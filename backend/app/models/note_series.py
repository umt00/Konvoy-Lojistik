"""`note_series` tablosu: irsaliye numarası / matbu koçan aralığı (ADR-03).

`next_number` ASLA ORM ile elle güncellenmez: numara `dbo.sp_allocate_note_number` ile, irsaliye
INSERT'ü ile AYNI transaction'da tahsis edilir (ADR-04). Bu model yalnızca okuma ve tanımlama
içindir.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Integer, Unicode, text
from sqlalchemy.dialects.mssql import TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME2_0, Base, TenantOwned


class NoteSeries(TenantOwned, Base):
    __tablename__ = "note_series"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    series_code: Mapped[str] = mapped_column(Unicode(10), nullable=False)  # seri harfi, ör. "A"
    start_number: Mapped[int] = mapped_column(Integer, nullable=False)
    end_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # SIRADAKİ kullanılacak numara. end_number + 1 = koçan bitti.
    next_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # TINYINT (0-255): sıfır dolgusu genişliği (000123).
    number_width: Mapped[int] = mapped_column(TINYINT, nullable=False, server_default=text("6"))
    description: Mapped[str | None] = mapped_column(Unicode(200), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2_0, nullable=False, server_default=text("SYSUTCDATETIME()")
    )
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
