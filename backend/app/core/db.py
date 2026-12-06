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
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings

# Import, Session'ın `after_begin` dinleyicisini de kaydeder (her transaction etiketini yazar).
from app.core.tenant_scope import reset_connection_scope

# Havuzdaki bir bağlantının en uzun yaşı (saniye). Ağdaki aracı cihazların sessizce kopardığı uzun
# ömürlü bağlantılar kullanılmadan yenilenir.
POOL_RECYCLE_SECONDS = 1800


def build_engine(settings: Settings) -> Engine:
    """Bağlantı havuzunu ayarlarla kurar (testler kendi ayarıyla da kurabilsin diye ayrı).

    * pool_pre_ping: havuzdaki bağlantı kopmuşsa (sunucu yeniden başladı, ağ kesildi) kullanmadan
      önce küçük bir yoklama yapar ve ölü bağlantıyı sessizce yenisiyle değiştirir.
    * hide_parameters: SQL hatası log'a/izlemeye düşerse sorgu PARAMETRELERİ (e-posta, vergi no,
      parola özeti...) metne yazılmaz (yönerge OBS-02, PRIV-03). Hata türü ve SQL metni kalır.
    * Zaman aşımları (DB-04): bağlantı kurma, havuzdan bağlantı bekleme ve sorgu başına süre.
    """
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        hide_parameters=True,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=POOL_RECYCLE_SECONDS,
        connect_args={"timeout": settings.db_connect_timeout_seconds},  # pyodbc: giriş süresi
    )
    query_timeout = settings.db_query_timeout_seconds

    @event.listens_for(engine, "connect")
    def _set_query_timeout(dbapi_connection: Any, connection_record: Any) -> None:
        del connection_record
        # pyodbc: bu bağlantıdaki her komut için süre; dolunca sürücü komutu iptal eder (HYT00).
        dbapi_connection.timeout = query_timeout

    # RLS (TEN-03): havuza dönen bağlantının şirket etiketi silinir; sonraki kullanıcıya geçmez.
    event.listen(engine, "checkin", reset_connection_scope)

    return engine


@lru_cache
def get_engine() -> Engine:
    """Uygulama boyunca tek bir bağlantı havuzu (Engine)."""
    return build_engine(get_settings())


def get_session() -> Iterator[Session]:
    """FastAPI bağımlılığı: her istek için yeni bir Session verir, istek bitince kapatır.

    `expire_on_commit=False`: commit sonrası nesnelerin alanları okunabilir kalır (service,
    nesneyi commit'ten sonra yanıta çevirebilir).
    """
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session
