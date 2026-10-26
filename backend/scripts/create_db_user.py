"""Uygulamanın kullanacağı KISITLI veritabanı hesabını (varsayılan: ftl_app) oluşturur/günceller.

Neden? Uygulama `sa` ile bağlanmamalı: bir açık çıkarsa saldırgan her şeyi silebilir. Bu betik, 008
migration'ının oluşturduğu `app_runtime` rolüne üye bir giriş hesabı açar. Rol yalnızca
okuma/ekleme/güncelleme ve prosedür çalıştırma yetkisi verir (ayrıntı: 008_app_runtime_role.sql).

Parola REPOYA YAZILMAZ ve komut satırı argümanı OLMAZ (kabuk geçmişinde görünürdü): ortam
değişkeninden okunur. Betik her çalıştırmada AYNI sonucu verir (idempotent): hesap yoksa açar,
varsa parolasını yeniden yazar (parola değiştirme/rotasyon böyle yapılır).

Kullanım (sahip hesabıyla, migration'lar uygulandıktan sonra):

    APP_DB_PASSWORD='...' python scripts/create_db_user.py

Bağlantı ayarları migrate.py ile aynıdır (DATABASE_URL ya da MSSQL_* değişkenleri; bunlar SAHİP
hesabını gösterir). Opsiyonel: APP_DB_USER (varsayılan ftl_app).
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import pyodbc

sys.path.insert(0, str(Path(__file__).resolve().parent))

from migrate import MigrationError, Settings, load_settings

DEFAULT_APP_USER = "ftl_app"
ROLE = "app_runtime"

# Hesap ve parola SQL metnine eklenir (CREATE LOGIN parametre kabul etmez). Bu yüzden yalnızca
# güvenli karakterlere izin veririz; böylece ortam değişkeninden SQL enjeksiyonu mümkün olmaz.
LOGIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
PASSWORD_CHARS = re.compile(r"[A-Za-z0-9!_.\-]{12,128}")


def check_login_name(name: str) -> None:
    if not LOGIN_NAME.fullmatch(name):
        raise MigrationError("APP_DB_USER yalnızca harf, rakam ve _ içerebilir (en fazla 64).")


def check_password(password: str) -> None:
    """Parola biçimini ve SQL Server karmaşıklık kuralını (en az 3 tür karakter) doğrular.

    Hata mesajı parolayı İÇERMEZ.
    """
    if not PASSWORD_CHARS.fullmatch(password):
        raise MigrationError(
            "APP_DB_PASSWORD 12-128 karakter olmalı ve yalnızca harf, rakam ve ! _ . - içermeli "
            "(URL ve SQL içinde sorunsuz taşınması için)."
        )
    kinds = [
        any(c.islower() for c in password),
        any(c.isupper() for c in password),
        any(c.isdigit() for c in password),
        any(not c.isalnum() for c in password),
    ]
    if sum(kinds) < 3:
        raise MigrationError(
            "APP_DB_PASSWORD büyük harf, küçük harf, rakam ve sembolden en az üçünü içermeli "
            "(SQL Server parola kuralı)."
        )


def apply(settings: Settings, user: str, password: str) -> str:
    """Giriş hesabını oluşturur/günceller, veritabanı kullanıcısını açar ve role ekler."""
    check_login_name(user)
    check_password(password)
    literal = password.replace("'", "''")  # güvenlik kemeri: izin verilen karakterlerde zaten yok
    database = settings.database

    # Giriş hesabı sunucu düzeyindedir: master üzerinden, transaction dışında.
    with pyodbc.connect(settings.connection_string("master"), autocommit=True) as conn:
        cursor = conn.cursor()
        exists = cursor.execute(
            "SELECT 1 FROM sys.server_principals WHERE name = ?", user
        ).fetchone()
        if exists:
            cursor.execute(f"ALTER LOGIN [{user}] WITH PASSWORD = N'{literal}'")
            action = "parolası güncellendi"
        else:
            # CHECK_EXPIRATION = OFF: sunucu parolanın süresini kendiliğinden dolduramaz; aksi
            # hâlde uygulama bir gün habersiz giriş yapamaz hâle gelirdi.
            cursor.execute(
                f"CREATE LOGIN [{user}] WITH PASSWORD = N'{literal}', "
                f"DEFAULT_DATABASE = [{database}], CHECK_POLICY = ON, CHECK_EXPIRATION = OFF"
            )
            action = "oluşturuldu"

    with pyodbc.connect(settings.connection_string(database), autocommit=True) as conn:
        cursor = conn.cursor()
        if cursor.execute("SELECT DATABASE_PRINCIPAL_ID(?)", ROLE).fetchone()[0] is None:
            raise MigrationError(
                f"'{ROLE}' rolü yok. Önce migration'ları uygulayın (008_app_runtime_role.sql)."
            )
        if cursor.execute("SELECT USER_ID(?)", user).fetchone()[0] is None:
            cursor.execute(f"CREATE USER [{user}] FOR LOGIN [{user}]")
        else:
            # Yedekten geri yüklenen veritabanında kullanıcı ile giriş hesabı eşleşmesi kopar
            # ("yetim kullanıcı"); yeniden bağlarız.
            cursor.execute(f"ALTER USER [{user}] WITH LOGIN = [{user}]")
        cursor.execute(f"ALTER ROLE {ROLE} ADD MEMBER [{user}]")
    return action


def main(argv: Sequence[str] | None = None) -> int:
    del argv  # komut satırı argümanı yok: parola ortam değişkeninden gelir
    try:
        user = os.environ.get("APP_DB_USER", DEFAULT_APP_USER)
        password = os.environ.get("APP_DB_PASSWORD")
        if not password:
            raise MigrationError("APP_DB_PASSWORD tanımlı değil (ortam değişkeni).")
        settings = load_settings()
        action = apply(settings, user, password)
    except (MigrationError, pyodbc.Error) as exc:
        print(f"hesap oluşturulamadı: {exc}", file=sys.stderr)
        return 1
    print(f"{user} hesabı {action}; '{ROLE}' rolüne eklendi ({settings.database}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
