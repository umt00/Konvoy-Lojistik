"""Test KURULUM/TEMİZLİK bağlantıları: veritabanı yöneticisi gibi tüm şirketleri görür (RLS).

Testlerin kendisi (şirket açmak, satır eklemek, temizlemek) uygulamanın "kullanıcısı" değildir;
bir veritabanı yöneticisi gibi her şirketin satırına dokunur. Bu yüzden testlerin `engine`
fixture'ı AYRI bir bağlantı havuzudur ve bağlantıları varsayılan olarak sistem kapsamındadır.

Uygulama (TestClient -> get_session -> get_engine) bu havuzu KULLANMAZ: uygulamanın bütün
sorguları şirket duvarının (RLS) tam arkasında çalışır. Testlerin sınadığı şey budur.

Ayrıntı:
  * Havuzdan alınan her bağlantıya sistem kapsamı yazılır (`checkout`); havuza dönüşte uygulama
    dinleyicisi (`reset_connection_scope`) siler.
  * Session her transaction başında etiketi kendi değerleriyle yeniden yazar
    (app/core/tenant_scope).
    Bu havuzdaki bir Session bir şirkete BAĞLANMAMIŞSA aşağıdaki dinleyici sistem kapsamını
    geri koyar. Şirkete bağlanmış Session (repository/servis kullanan test kodu) ise uygulama
    gibi yalnız o şirketi görür.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, Engine, event
from sqlalchemy.orm import Session, SessionTransaction

from app.core.config import Settings
from app.core.db import build_engine
from app.core.tenant_scope import (
    CONTEXT_SCOPE_KEY,
    SYSTEM_SCOPE,
    bound_tenant,
    in_system_scope,
)

SYSTEM_SCOPE_SQL = (
    f"EXEC sys.sp_set_session_context @key = N'{CONTEXT_SCOPE_KEY}', @value = N'{SYSTEM_SCOPE}';"
)

_HARNESS_ENGINES: set[int] = set()


def build_harness_engine(settings: Settings) -> Engine:
    """Testlerin kendi işleri için sistem kapsamlı, AYRI bağlantı havuzu."""
    return install_system_scope(build_engine(settings))


def install_system_scope(engine: Engine) -> Engine:
    """Verilen havuzun her bağlantısını sistem kapsamında başlatır (ör. geçici seed veritabanı)."""

    @event.listens_for(engine, "checkout")
    def _enter_system_scope(dbapi_connection: Any, record: Any, proxy: Any) -> None:
        del record, proxy
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(SYSTEM_SCOPE_SQL)
        finally:
            cursor.close()
        dbapi_connection.rollback()  # örtük transaction'ı kapatır; SESSION_CONTEXT kalır

    _HARNESS_ENGINES.add(id(engine))
    return engine


@event.listens_for(Session, "after_begin")
def _restore_system_scope(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    """Uygulama dinleyicisinden SONRA çalışır (kayıt sırası): bağlanmamış Session sistemde."""
    del transaction
    if id(connection.engine) not in _HARNESS_ENGINES:
        return
    if bound_tenant(session) is None and not in_system_scope(session):
        connection.exec_driver_sql(SYSTEM_SCOPE_SQL)
