"""Veritabanı oturumuna "hangi şirket adına çalışıyorum" etiketini koyar (RLS, yönerge TEN-03).

Veritabanındaki güvenlik politikası (migration 018) her satırı bağlantının SESSION_CONTEXT
değerleriyle karşılaştırır:

    tenant_id     -> isteğin şirketi; yalnız o şirketin satırları görünür/yazılabilir
    konvoy_scope  -> 'system' ise şirket bilinmeden yapılan MEŞRU iş (giriş araması, betikler)

Akış:
  * `bind_tenant(session, 7)`: Session'ın şirketini belirler (TenantRepository çağırır). Aynı
    Session'a sonradan BAŞKA bir şirket bağlanmaya çalışılırsa `TenantScopeConflictError`:
    bir istekte iki şirketin karışması kod seviyesinde de yakalanır.
  * `system_scope(session)`: blok boyunca sistem kapsamı; blok bitince eski hâl geri gelir.
  * Her transaction başında (`after_begin`) iki anahtar da bağlantıya YENİDEN yazılır (boşsa NULL).
    Havuzdan gelen bağlantıda önceki istekten kalmış bir etiket bu yüzden kullanılamaz.
  * Bağlantı havuza dönerken (`reset_connection_scope`, db.build_engine bağlar) anahtarlar
    silinir: Session kullanmayan ham bağlantılar (sağlık kontrolü, betikler) da temiz başlar.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Connection, event
from sqlalchemy.orm import Session, SessionTransaction

# Session.info anahtarları (yalnız bu modül okur/yazar).
_INFO_TENANT = "konvoy.tenant_id"
_INFO_SYSTEM = "konvoy.system_scope"

# SQL Server SESSION_CONTEXT anahtarları (migration 018 ile AYNI olmalı).
CONTEXT_TENANT_KEY = "tenant_id"
CONTEXT_SCOPE_KEY = "konvoy_scope"
SYSTEM_SCOPE = "system"

# Tek gidiş-dönüşte iki anahtarı birden yazar. Değerler parametre olarak gider (metne gömülmez).
_SET_CONTEXT_SQL = (
    f"EXEC sys.sp_set_session_context @key = N'{CONTEXT_TENANT_KEY}', @value = ?; "
    f"EXEC sys.sp_set_session_context @key = N'{CONTEXT_SCOPE_KEY}', @value = ?;"
)
_CLEAR_CONTEXT_SQL = (
    f"EXEC sys.sp_set_session_context @key = N'{CONTEXT_TENANT_KEY}', @value = NULL; "
    f"EXEC sys.sp_set_session_context @key = N'{CONTEXT_SCOPE_KEY}', @value = NULL;"
)


class TenantScopeConflictError(RuntimeError):
    """Aynı Session'a ikinci, FARKLI bir şirket bağlanmak istendi (programlama hatası)."""


def bound_tenant(session: Session) -> int | None:
    """Session'a bağlı şirket (yoksa None)."""
    value = session.info.get(_INFO_TENANT)
    return int(value) if value is not None else None


def in_system_scope(session: Session) -> bool:
    return bool(session.info.get(_INFO_SYSTEM, False))


def bind_tenant(session: Session, tenant_id: int) -> None:
    """Session'ı bir şirkete bağlar. Aynı şirkete tekrar bağlamak zararsızdır.

    Transaction zaten açıksa etiket hemen bağlantıya yazılır; değilse bir sonraki transaction
    başında (`after_begin`) yazılır.
    """
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) or tenant_id < 1:
        raise ValueError(f"Geçersiz tenant_id: {tenant_id!r}")
    current = bound_tenant(session)
    if current == tenant_id:
        return
    if current is not None:
        raise TenantScopeConflictError(
            f"Session zaten {current} numaralı şirkete bağlı; {tenant_id} bağlanamaz."
        )
    session.info[_INFO_TENANT] = tenant_id
    _apply_if_active(session)


@contextmanager
def system_scope(session: Session) -> Iterator[Session]:
    """Blok boyunca şirket duvarını açık ve BİLİNÇLİ olarak aşar (giriş araması, betikler).

    Yalnız şirket bilinmeden yapılması zorunlu işlerde kullanılır; kullanıldığı yerler testle
    sınırlandırılmıştır. Blok bitince (hata olsa da) önceki hâl geri yüklenir.

    Blok normal biterse bekleyen ORM değişiklikleri kapsam KAPANMADAN yazılır (flush). Aksi hâlde
    `with session.begin(), system_scope(session):` sırasında commit kapsamdan SONRA olur;
    etiketsiz UPDATE veritabanında 0 satıra dokunur ve değişiklik sessizce kaybolur.
    """
    previous = in_system_scope(session)
    session.info[_INFO_SYSTEM] = True
    _apply_if_active(session)
    try:
        yield session
        if _transaction_is_usable(session):
            session.flush()
    finally:
        session.info[_INFO_SYSTEM] = previous
        _apply_if_active(session)


def _context_values(session: Session) -> tuple[int | None, str | None]:
    return bound_tenant(session), SYSTEM_SCOPE if in_system_scope(session) else None


def _write_context(connection: Connection, session: Session) -> None:
    connection.exec_driver_sql(_SET_CONTEXT_SQL, _context_values(session))


def _apply_if_active(session: Session) -> None:
    """Transaction açık ve sağlamsa etiketi şimdi yaz (açık değilse after_begin yazacak).

    Hata sonrası geri alınmayı bekleyen transaction'a dokunulmaz (asıl hatayı örtmesin); o
    transaction zaten kullanılamaz, sonraki transaction after_begin ile doğru etiketi alır.
    """
    if _transaction_is_usable(session):
        _write_context(session.connection(), session)


def _transaction_is_usable(session: Session) -> bool:
    transaction = session.get_transaction()
    return transaction is not None and transaction.is_active


@event.listens_for(Session, "after_begin")
def _on_after_begin(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    """Her transaction'ın İLK işi: bağlantının etiketini bu Session'a göre yeniden yaz."""
    del transaction
    _write_context(connection, session)


def reset_connection_scope(dbapi_connection: Any, connection_record: Any) -> None:
    """Havuz `checkin` dinleyicisi: havuza dönen bağlantının etiketini siler.

    Silme başarısız olursa bağlantı geçersiz sayılır (havuz onu atar, yenisini açar): temizlenmemiş
    bir bağlantının başka isteğe verilmesindense kapatılması tercih edilir.
    """
    if dbapi_connection is None:  # bağlantı zaten geçersizleştirilmiş
        return
    try:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(_CLEAR_CONTEXT_SQL)
        finally:
            cursor.close()
        # pyodbc autocommit kapalı: EXEC örtük transaction açar. SESSION_CONTEXT transaction'a
        # bağlı değildir (rollback silinen değeri geri getirmez); rollback yalnız açık işi kapatır.
        dbapi_connection.rollback()
    except Exception:
        connection_record.invalidate()
