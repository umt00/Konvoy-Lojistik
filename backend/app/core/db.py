"""Veritabanı bağlantısı (ADR-01, ADR-07).

SQLAlchemy 2.0 SENKRON `Session` + pyodbc. FastAPI, `def` (async olmayan) endpoint'leri
thread havuzunda çalıştırır; ofis uygulamasının eşzamanlı kullanıcı sayısı düşük olduğundan
bu yeterli ve MSSQL için async sürücü riskinden kaçınır.

TRANSACTION KURALI (ADR-07): Transaction sınırını SERVICE metodu çizer:

    with session.begin():       # <- service, repository çağrılarından ÖNCE açar
        ...repository çağrıları...
    # blok başarıyla biterse commit, istisna olursa rollback otomatiktir

Repository `commit()` çağırmaz. Önemli ayrıntı: `session.begin()` blokları, Session'a ilk
sorgudan ÖNCE açılmalıdır; aksi hâlde SQLAlchemy sorguyla birlikte örtük (autobegin) bir
transaction başlatır ve `begin()` "zaten başlamış" hatası verir.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    """Uygulama boyunca tek bir bağlantı havuzu (Engine) üretir.

    pool_pre_ping: havuzdaki bağlantı kopmuşsa (sunucu yeniden başladı, ağ kesildi) kullanmadan
    önce küçük bir yoklama yapar ve ölü bağlantıyı sessizce yenisiyle değiştirir.
    """
    return create_engine(
        get_settings().database_url.get_secret_value(),
        pool_pre_ping=True,
    )


def get_session() -> Iterator[Session]:
    """FastAPI bağımlılığı: her istek için yeni bir Session verir, istek bitince kapatır.

    `expire_on_commit=False`: commit sonrası nesnelerin alanları okunabilir kalır (service,
    nesneyi commit'ten sonra yanıta çevirebilir).
    """
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session
