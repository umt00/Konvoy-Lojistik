"""Entegrasyon testleri için küçük SQL yardımcıları (durumu doğrudan değiştirmek/okumak için)."""

from __future__ import annotations

from sqlalchemy import Engine, text


def run_sql(engine: Engine, sql: str, **params: object) -> None:
    """Sahip hesabıyla bir komut çalıştırır ve commit eder."""
    with engine.begin() as connection:
        connection.execute(text(sql), params)


def scalar(engine: Engine, sql: str, **params: object) -> object:
    """Tek değer okur."""
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()


def age_account_tokens(engine: Engine, user_id: int, seconds: int = 120) -> None:
    """Kullanıcının bağlantı kayıtlarını `seconds` saniye geriye çeker (beklemeyi aşmak için)."""
    run_sql(
        engine,
        "UPDATE account_tokens SET created_at = DATEADD(second, -:s, created_at) "
        "WHERE user_id = :u",
        s=seconds,
        u=user_id,
    )


def expire_account_tokens(engine: Engine, user_id: int) -> None:
    """Kullanıcının bağlantılarının süresini dolmuş sayar."""
    run_sql(
        engine,
        "UPDATE account_tokens SET expires_at = DATEADD(minute, -1, SYSUTCDATETIME()) "
        "WHERE user_id = :u",
        u=user_id,
    )
