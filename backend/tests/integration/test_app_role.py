"""008 + create_db_user: kısıtlı uygulama hesabının YETKİ MATRİSİ (gerçek SQL Server).

Amaç, "uygulama `sa` ile bağlanmasın" kuralının gerçekten işlediğini göstermek: hesap günlük
işi yapabilmeli (okuma/ekleme/güncelleme, numara prosedürleri) ama şemayı bozamamalı, tabloları
silememeli, migration defterine dokunamamalı.

Her test kendi geçici giriş hesabını açar ve sonunda siler (sunucu düzeyinde kalıntı bırakmaz).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass, replace

import pyodbc
import pytest
from sqlalchemy import Engine, text

from scripts import create_db_user
from scripts.migrate import Settings, load_settings
from tests.integration.conftest import Account


@dataclass
class AppLogin:
    settings: Settings  # SAHİP hesabın ayarları (kurulum/temizlik için)
    user: str
    password: str

    def connect(self, password: str | None = None) -> AbstractContextManager[pyodbc.Connection]:
        """Kısıtlı hesapla bağlanır. `with` bloğu bitince bağlantı GERÇEKTEN kapanır.

        (pyodbc'nin kendi `with` bloğu yalnızca commit/rollback yapar, bağlantıyı kapatmaz;
        açık kalan oturum, temizlikte giriş hesabının silinmesini engellerdi.)
        """
        app_settings = replace(self.settings, user=self.user, password=password or self.password)
        return closing(
            pyodbc.connect(app_settings.connection_string(self.settings.database), autocommit=True)
        )


def drop_login(settings: Settings, user: str) -> None:
    """Geçici hesabı siler. Kendi bağlantılarını kullanır (havuz bağlantısı kirlenmesin)."""
    with closing(pyodbc.connect(settings.connection_string("master"), autocommit=True)) as master:
        cursor = master.cursor()
        # Açık kalmış oturum varsa sonlandır (aksi hâlde giriş hesabı silinemez).
        for (session_id,) in cursor.execute(
            "SELECT session_id FROM sys.dm_exec_sessions WHERE login_name = ?", user
        ).fetchall():
            cursor.execute(f"KILL {int(session_id)}")
    with closing(
        pyodbc.connect(settings.connection_string(settings.database), autocommit=True)
    ) as database:
        database.cursor().execute(f"DROP USER IF EXISTS [{user}]")
    with closing(pyodbc.connect(settings.connection_string("master"), autocommit=True)) as master:
        master.cursor().execute(f"IF SUSER_ID(N'{user}') IS NOT NULL DROP LOGIN [{user}]")


@pytest.fixture
def app_login(engine: Engine) -> Iterator[AppLogin]:
    del engine  # yalnızca veritabanına ulaşılabildiğini garanti eder (yoksa test atlanır)
    settings = load_settings()
    user = f"ftl_t{uuid.uuid4().hex[:10]}"
    password = "Aa1!" + secrets.token_hex(12)  # büyük+küçük+rakam+sembol, izin verilen karakterler
    create_db_user.apply(settings, user, password)
    try:
        yield AppLogin(settings, user, password)
    finally:
        drop_login(settings, user)


def denied(connection: pyodbc.Connection, sql: str) -> None:
    """Komutun YETKİ HATASIYLA reddedildiğini doğrular."""
    with pytest.raises(pyodbc.Error, match="permission"):
        connection.cursor().execute(sql)


@pytest.fixture
def cleanup_tenants(engine: Engine) -> Iterator[list[str]]:
    codes: list[str] = []
    yield codes
    with engine.begin() as owner:
        for code in codes:
            owner.execute(
                text(
                    "DELETE FROM document_counters WHERE tenant_id IN "
                    "(SELECT id FROM tenants WHERE code = :c)"
                ),
                {"c": code},
            )
            owner.execute(text("DELETE FROM tenants WHERE code = :c"), {"c": code})


def test_account_is_not_privileged(app_login: AppLogin) -> None:
    with app_login.connect() as connection:
        row = (
            connection.cursor()
            .execute(
                "SELECT IS_MEMBER('app_runtime'), IS_SRVROLEMEMBER('sysadmin'), "
                "IS_MEMBER('db_owner')"
            )
            .fetchone()
        )
    assert tuple(row) == (1, 0, 0)  # rolün üyesi, ama sysadmin de db_owner da DEĞİL


def test_account_can_do_the_daily_work(app_login: AppLogin, cleanup_tenants: list[str]) -> None:
    code = f"R{uuid.uuid4().hex[:10]}"
    cleanup_tenants.append(code)
    with app_login.connect() as connection:
        cursor = connection.cursor()
        # Şirket açmak sistem işidir (RLS, migration 018): betikler de aynı kapsamı açar.
        cursor.execute("EXEC sys.sp_set_session_context N'konvoy_scope', N'system'")
        cursor.execute(  # ekleme
            "INSERT INTO tenants (code, title, tax_office, tax_number, address) "
            "VALUES (?, N'Rol Testi', N'VD', '1234567890', N'Adres')",
            code,
        )
        cursor.execute("UPDATE tenants SET phone = N'0212' WHERE code = ?", code)  # güncelleme
        phone = cursor.execute("SELECT phone FROM tenants WHERE code = ?", code).fetchone()[0]
        assert phone == "0212"
        # Numara prosedürü transaction içinde çalışmak zorundadır; çalıştırma yetkisi var.
        # (Kod yalnızca bu testin ürettiği 'R' + hex değeridir, SQL'e güvenle eklenir.)
        value = cursor.execute(
            "SET NOCOUNT ON; BEGIN TRAN; DECLARE @t BIGINT, @v INT; "
            f"SELECT @t = id FROM tenants WHERE code = N'{code}'; "
            "EXEC dbo.sp_next_document_number @t, N'JOB', 2026, @v OUTPUT; "
            "SELECT @v; ROLLBACK;"
        ).fetchone()
    assert value[0] == 1


def test_account_sees_no_company_rows_without_a_label(
    app_login: AppLogin, create_account: Callable[..., Account]
) -> None:
    """RLS (TEN-03) gerçek uygulama hesabında da geçerli: etiket yoksa şirket satırı yok."""
    mine = create_account(role="ADMIN")
    other = create_account(role="ADMIN")
    with app_login.connect() as connection:
        cursor = connection.cursor()
        visible = "SELECT COUNT(*) FROM dbo.users WHERE tenant_id IN (?, ?)"
        assert cursor.execute(visible, mine.tenant_id, other.tenant_id).fetchone()[0] == 0
        assert cursor.execute("SELECT COUNT(*) FROM dbo.tenants").fetchone()[0] == 0
        cursor.execute("EXEC sys.sp_set_session_context N'tenant_id', ?", mine.tenant_id)
        assert cursor.execute(visible, mine.tenant_id, other.tenant_id).fetchone()[0] == 1
        ids = [r[0] for r in cursor.execute("SELECT id FROM dbo.tenants").fetchall()]
        assert ids == [mine.tenant_id]


def test_migration_ledger_is_read_only_for_the_app(app_login: AppLogin) -> None:
    with app_login.connect() as connection:
        count = (
            connection.cursor().execute("SELECT COUNT(*) FROM dbo.schema_migrations").fetchone()[0]
        )
        assert count >= 8
        denied(connection, "UPDATE dbo.schema_migrations SET name = N'x'")
        denied(connection, "DELETE FROM dbo.schema_migrations")
        denied(
            connection,
            "INSERT INTO dbo.schema_migrations (version, name, checksum) "
            "VALUES (999, N'x', REPLICATE('a', 64))",
        )


# Referans tabloları (023+): uygulama okur, değiştiremez.
REFERENCE_TABLES = {"roles": "code", "provinces": "code", "districts": "id"}


@pytest.mark.parametrize("table", sorted(REFERENCE_TABLES))
def test_reference_tables_are_read_only_for_the_app(app_login: AppLogin, table: str) -> None:
    key = REFERENCE_TABLES[table]
    with app_login.connect() as connection:
        assert connection.cursor().execute(f"SELECT COUNT(*) FROM dbo.{table}").fetchone()[0] > 0
        denied(connection, f"UPDATE dbo.{table} SET {key} = {key}")
        denied(connection, f"DELETE FROM dbo.{table}")
        denied(connection, f"INSERT INTO dbo.{table} ({key}) SELECT TOP 1 {key} FROM dbo.{table}")


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM dbo.tenants",
        "DELETE FROM dbo.users",
        "DELETE FROM dbo.ledger_entries",
        "UPDATE dbo.audit_log SET action = N'x'",
        "DELETE FROM dbo.audit_log",
        "DROP TRIGGER dbo.TR_audit_log_append_only",
        "TRUNCATE TABLE dbo.tenants",
        "DROP TABLE dbo.tenants",
        "ALTER TABLE dbo.tenants ADD hack INT",
        "CREATE TABLE dbo.hack (id INT)",
        "DROP TRIGGER dbo.TR_ledger_entries_append_only",
        "DROP PROCEDURE dbo.sp_allocate_note_number",
        "ALTER ROLE db_owner ADD MEMBER [guest]",
    ],
)
def test_account_cannot_destroy_or_change_the_schema(app_login: AppLogin, statement: str) -> None:
    with app_login.connect() as connection:
        denied(connection, statement)


def test_account_can_run_the_login_throttle_queries(app_login: AppLogin) -> None:
    """Parola deneme sayacı: uygulama kilidi, ekleme, güncelleme ve temizlik (DELETE) çalışmalı."""
    key = "ab" * 32
    with app_login.connect() as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SET NOCOUNT ON; BEGIN TRAN; DECLARE @r INT; "
            "EXEC @r = sp_getapplock @Resource = N'throttle-test', @LockMode = 'Exclusive', "
            "@LockOwner = 'Transaction', @LockTimeout = 1000; SELECT @r;"
        )
        assert cursor.fetchone()[0] >= 0
        cursor.execute(
            "INSERT INTO dbo.login_throttle (key_hash, failures, window_started_at, updated_at) "
            "VALUES (?, 1, SYSUTCDATETIME(), SYSUTCDATETIME())",
            key,
        )
        cursor.execute("UPDATE dbo.login_throttle SET failures = 2 WHERE key_hash = ?", key)
        cursor.execute(
            "DELETE TOP (50) FROM dbo.login_throttle WITH (READPAST) WHERE key_hash = ?", key
        )
        cursor.execute("ROLLBACK")


def test_account_can_clean_up_login_codes_only(app_login: AppLogin) -> None:
    with app_login.connect() as connection:
        # İzin var: geçmiş kodların temizliği (0 satır etkilenir, hata vermez).
        connection.cursor().execute("DELETE FROM dbo.login_codes WHERE id = -1")


def test_running_again_rotates_the_password(app_login: AppLogin) -> None:
    new_password = "Bb2!" + secrets.token_hex(12)

    action = create_db_user.apply(app_login.settings, app_login.user, new_password)

    assert action == "parolası güncellendi"
    with pytest.raises(pyodbc.Error, match="Login failed"):
        app_login.connect(app_login.password)  # eski parola artık geçersiz
    with app_login.connect(new_password) as connection:
        assert connection.cursor().execute("SELECT 1").fetchone()[0] == 1
