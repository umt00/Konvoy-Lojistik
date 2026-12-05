"""Veritabanı migration çalıştırıcısı (ADR-08).

`database/migrations/NNN_isim.sql` dosyalarını numara sırasıyla uygular.

Kullanım (backend/ klasöründen, ya da `scripts/migrate.sh` ile):

    python scripts/migrate.py                    # bekleyen migration'ları uygula
    python scripts/migrate.py --status           # neyin uygulandığını göster, hiçbir şey değiştirme
    python scripts/migrate.py --no-create-db     # veritabanı zaten var (prod / yönetilen sunucu)

Ne yapar?
1. Veritabanı yoksa oluşturur (Turkish_100_CI_AS + READ_COMMITTED_SNAPSHOT ON).
2. `schema_migrations` tablosunu (hangi dosya ne zaman uygulandı) yoksa oluşturur.
3. Her yeni dosyayı TEK transaction içinde uygular. Dosya `GO` satırlarıyla parçalara bölünür,
   çünkü `GO` bir SQL komutu değil, sqlcmd'nin ayracıdır; SQL Server onu tanımaz.
4. Daha önce uygulanmış bir dosya sonradan değişmişse (checksum farkı) durur. Uygulanmış
   migration'a dokunulmaz; değişiklik için yeni numaralı dosya eklenir.

Bağlantı ayarları (öncelik sırası: ortam değişkeni > repo kökündeki .env dosyası):

    DATABASE_URL              Tek satırlık bağlantı adresi (backend ile AYNI değişken). Varsa
                              aşağıdaki MSSQL_* değişkenleri host/port/kullanıcı için okunmaz.
                              Örnek: mssql+pyodbc://kullanici:sifre@sunucu:1433/ftl?driver=...
    MSSQL_SA_PASSWORD         DATABASE_URL yoksa zorunlu: sunucu şifresi
    MSSQL_HOST                varsayılan: localhost
    MSSQL_PORT                varsayılan: 1433
    MSSQL_DB                  varsayılan: ftl
    MSSQL_USER                varsayılan: sa
    MSSQL_ODBC_DRIVER         varsayılan: ODBC Driver 18 for SQL Server
    MSSQL_TRUST_SERVER_CERT   yes/no. Varsayılan: no (güvenli). Yerelde self-signed sertifika
                              yüzünden "yes" gerekir; prod'da geçerli sertifika varsa "no" kalmalı.
    MSSQL_COLLATION           varsayılan: Turkish_100_CI_AS (yalnızca veritabanı oluşturulurken)
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pyodbc

# Dosya yolları. Betik backend/scripts/ altında durur; repo kökü iki seviye yukarıdadır.
REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "database" / "migrations"
ENV_FILE = REPO_ROOT / ".env"

# Dosya adı kuralı: 3 haneli numara + küçük harfli açıklama (001_init.sql).
FILE_PATTERN = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
# Yalnızca "GO" yazan satır (büyük/küçük harf fark etmez) bir parça ayracıdır.
GO_PATTERN = re.compile(r"^\s*GO\s*$", re.IGNORECASE | re.MULTILINE)

DEFAULT_DRIVER = "ODBC Driver 18 for SQL Server"
DEFAULT_COLLATION = "Turkish_100_CI_AS"
# Veritabanı ve collation adı SQL metnine doğrudan eklenir (parametre olamaz); bu yüzden
# yalnızca güvenli karakterlere izin veririz. Böylece .env'den SQL enjeksiyonu mümkün olmaz.
SAFE_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# schema_migrations: uygulanan migration'ların defteri. `checksum`, dosyanın SHA-256 özetidir;
# dosya sonradan değişirse fark edebilmemizi sağlar.
CREATE_MIGRATIONS_TABLE = """
IF OBJECT_ID(N'dbo.schema_migrations', N'U') IS NULL
    CREATE TABLE dbo.schema_migrations (
        version     INT            NOT NULL CONSTRAINT PK_schema_migrations PRIMARY KEY,
        name        NVARCHAR(200)  NOT NULL,
        checksum    CHAR(64)       NOT NULL,
        applied_at  DATETIME2(0)   NOT NULL
                    CONSTRAINT DF_schema_migrations_at DEFAULT SYSUTCDATETIME()
    );
"""


class MigrationError(Exception):
    """Çalışmayı durdurması gereken her durum için (kullanıcıya düz mesaj gösterilir)."""


@dataclass(frozen=True)
class Migration:
    """Diskteki tek bir migration dosyası."""

    version: int
    name: str
    path: Path
    checksum: str

    def batches(self) -> list[str]:
        """Dosyayı `GO` satırlarından bölüp boş olmayan SQL parçalarını döndürür."""
        sql = self.path.read_text(encoding="utf-8")
        return [part.strip() for part in GO_PATTERN.split(sql) if part.strip()]


@dataclass(frozen=True)
class Settings:
    """Bağlantı ayarları. Nereden okunduğu (URL ya da MSSQL_*) bu noktadan sonra önemsizdir."""

    host: str
    port: str
    database: str
    user: str
    password: str
    driver: str
    trust_server_certificate: bool
    collation: str

    def connection_string(self, database: str) -> str:
        """pyodbc için ODBC bağlantı metni üretir. `database`, hangi veritabanına bağlanılacağı."""
        # Şifrede ; veya } varsa bağlantı metni bozulur. ODBC kuralı: değeri süslü parantezle
        # sar ve içindeki } karakterini ikiye katla.
        password = "{" + self.password.replace("}", "}}") + "}"
        trust = "yes" if self.trust_server_certificate else "no"
        return (
            f"DRIVER={{{self.driver}}};"
            f"SERVER={self.host},{self.port};DATABASE={database};"
            f"UID={self.user};PWD={password};"
            f"TrustServerCertificate={trust}"
        )


def read_env_file(path: Path) -> dict[str, str]:
    """`ANAHTAR=değer` biçimli .env dosyasını okur. Yorum ve boş satırları atlar."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("\"'")
    return values


def parse_bool(value: str, name: str) -> bool:
    """yes/no, true/false, 1/0 değerlerini bool'a çevirir; başka bir şeyde hata verir."""
    lowered = value.strip().lower()
    if lowered in {"yes", "true", "1"}:
        return True
    if lowered in {"no", "false", "0"}:
        return False
    raise MigrationError(f"{name} değeri yes/no olmalı, bulunan: {value!r}")


def settings_from_url(url: str, env: Mapping[str, str]) -> Settings:
    """`mssql+pyodbc://kullanici:sifre@host:port/db?driver=...` adresini ayrıştırır."""
    parts = urlsplit(url)
    if not parts.scheme.startswith("mssql"):
        raise MigrationError("DATABASE_URL 'mssql+pyodbc://' ile başlamalı.")
    if not parts.hostname or not parts.username or parts.password is None:
        raise MigrationError("DATABASE_URL içinde host, kullanıcı ve şifre bulunmalı.")
    database = parts.path.lstrip("/")
    if not database:
        raise MigrationError("DATABASE_URL içinde veritabanı adı bulunmalı (/ftl gibi).")
    query = {key.lower(): values[0] for key, values in parse_qs(parts.query).items()}
    trust = query.get("trustservercertificate") or env.get("MSSQL_TRUST_SERVER_CERT", "no")
    return Settings(
        host=parts.hostname,
        port=str(parts.port or 1433),
        database=database,
        user=unquote(parts.username),
        # Şifredeki özel karakterler URL'de %xx olarak kodlanmış olabilir (ör. @ -> %40).
        password=unquote(parts.password),
        driver=query.get("driver") or env.get("MSSQL_ODBC_DRIVER", DEFAULT_DRIVER),
        trust_server_certificate=parse_bool(trust, "TrustServerCertificate"),
        collation=env.get("MSSQL_COLLATION", DEFAULT_COLLATION),
    )


def settings_from_parts(env: Mapping[str, str]) -> Settings:
    """DATABASE_URL yoksa tek tek MSSQL_* değişkenlerinden ayar kurar (yerel geliştirme)."""
    password = env.get("MSSQL_SA_PASSWORD")
    if not password:
        raise MigrationError(
            "Ne DATABASE_URL ne de MSSQL_SA_PASSWORD tanımlı (ortam değişkeni veya .env)."
        )
    return Settings(
        host=env.get("MSSQL_HOST", "localhost"),
        port=env.get("MSSQL_PORT", "1433"),
        database=env.get("MSSQL_DB", "ftl"),
        user=env.get("MSSQL_USER", "sa"),
        password=password,
        driver=env.get("MSSQL_ODBC_DRIVER", DEFAULT_DRIVER),
        trust_server_certificate=parse_bool(
            env.get("MSSQL_TRUST_SERVER_CERT", "no"), "MSSQL_TRUST_SERVER_CERT"
        ),
        collation=env.get("MSSQL_COLLATION", DEFAULT_COLLATION),
    )


def load_settings() -> Settings:
    """Ayarları okur. Ortam değişkeni, .env dosyasındaki aynı anahtarın önüne geçer."""
    env = {**read_env_file(ENV_FILE), **os.environ}
    url = env.get("DATABASE_URL")
    settings = settings_from_url(url, env) if url else settings_from_parts(env)
    for label, value in (("veritabanı adı", settings.database), ("collation", settings.collation)):
        if not SAFE_IDENTIFIER.fullmatch(value):
            raise MigrationError(f"Güvenli olmayan {label}: {value!r}")
    return settings


def discover_migrations() -> list[Migration]:
    """Klasördeki migration dosyalarını bulur ve numaralarının 1..N kesintisiz olduğunu doğrular."""
    migrations: list[Migration] = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = FILE_PATTERN.match(path.name)
        if match is None:
            raise MigrationError(f"Hatalı migration dosya adı: {path.name} (NNN_isim.sql olmalı).")
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        migrations.append(Migration(int(match.group(1)), path.stem, path, checksum))
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise MigrationError("Aynı numaraya sahip birden fazla migration var.")
    if versions != list(range(1, len(versions) + 1)):
        raise MigrationError(f"Migration numaraları 1..N kesintisiz olmalı, bulunan: {versions}.")
    return migrations


def ensure_database(settings: Settings) -> None:
    """Veritabanı yoksa oluşturur, READ_COMMITTED_SNAPSHOT'ı açar."""
    # CREATE/ALTER DATABASE transaction içinde çalışmaz; bu yüzden `autocommit=True` ve
    # sistem veritabanı `master` üzerinden bağlanıyoruz.
    with pyodbc.connect(settings.connection_string("master"), autocommit=True) as conn:
        cursor = conn.cursor()
        db = settings.database
        row = cursor.execute("SELECT 1 FROM sys.databases WHERE name = ?", db).fetchone()
        if row is None:
            cursor.execute(f"CREATE DATABASE [{db}] COLLATE {settings.collation}")
            print(f"veritabanı oluşturuldu: {db} ({settings.collation})")
        # RCSI: okuyanlar yazanları beklemez (ADR-13). WITH ROLLBACK IMMEDIATE, geçiş anında
        # açık kalmış bağlantıları keser; yeni veritabanında zaten bağlantı yoktur.
        row = cursor.execute(
            "SELECT is_read_committed_snapshot_on FROM sys.databases WHERE name = ?", db
        ).fetchone()
        if row is not None and not row[0]:
            cursor.execute(
                f"ALTER DATABASE [{db}] SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE"
            )
            print(f"READ_COMMITTED_SNAPSHOT açıldı: {db}")


def warn_if_unexpected_database(conn: pyodbc.Connection, settings: Settings) -> None:
    """Veritabanını bizim oluşturmadığımız durumda (prod) beklenen ayarları kontrol eder.

    Sadece uyarı verir, çünkü yönetilen sunucularda (Azure SQL vb.) bu ayarları DBA yapar.
    """
    cursor = conn.cursor()
    row = cursor.execute(
        "SELECT CONVERT(varchar(128), DATABASEPROPERTYEX(DB_NAME(), 'Collation')), "
        "(SELECT is_read_committed_snapshot_on FROM sys.databases WHERE name = DB_NAME())"
    ).fetchone()
    if row is None:
        return
    collation, rcsi = str(row[0]), bool(row[1])
    if collation != settings.collation:
        print(f"UYARI: veritabanı collation'ı {collation}, beklenen {settings.collation}.")
    if not rcsi:
        print("UYARI: READ_COMMITTED_SNAPSHOT kapalı (ADR-13 açık olmasını bekler).")


def applied_versions(conn: pyodbc.Connection) -> dict[int, str]:
    """Uygulanmış migration'ları {numara: checksum} olarak döndürür (tablo yoksa boş)."""
    cursor = conn.cursor()
    if cursor.execute("SELECT OBJECT_ID(N'dbo.schema_migrations', N'U')").fetchone()[0] is None:
        return {}
    rows = cursor.execute("SELECT version, checksum FROM dbo.schema_migrations").fetchall()
    return {int(r[0]): str(r[1]).strip() for r in rows}


def apply(conn: pyodbc.Connection, migration: Migration) -> None:
    """Bir migration'ı uygular. Ya tamamı + defter kaydı olur, ya hiçbiri (rollback)."""
    cursor = conn.cursor()
    try:
        for batch in migration.batches():
            cursor.execute(batch)
            # Bir parça birden çok sonuç üretebilir; hepsini tüketmezsek parçanın sonundaki
            # hata bize ulaşmaz.
            while cursor.nextset():
                pass
        cursor.execute(
            "INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES (?, ?, ?)",
            migration.version,
            migration.name,
            migration.checksum,
        )
        conn.commit()
    except pyodbc.Error:
        conn.rollback()
        raise


def verify_checksum(migration: Migration, recorded: str) -> None:
    """Uygulanmış bir dosyanın sonradan değiştirilmediğini doğrular."""
    if recorded != migration.checksum:
        raise MigrationError(
            f"{migration.name}: dosya uygulandıktan sonra değişmiş. "
            "Uygulanmış migration düzenlenmez; yeni numaralı bir dosya ekle."
        )


def run_status(conn: pyodbc.Connection, migrations: Sequence[Migration]) -> None:
    """--status: her migration için uygulandı / bekliyor / değişmiş bilgisini yazar."""
    done = applied_versions(conn)
    for migration in migrations:
        recorded = done.get(migration.version)
        if recorded is None:
            state = "BEKLIYOR"
        elif recorded == migration.checksum:
            state = "uygulandı"
        else:
            state = "DEĞİŞMİŞ (checksum uyuşmuyor)"
        print(f"{migration.name:<45} {state}")


# Migration'lar şirket duvarının (RLS, 018) arkasında kalmasın: veri taşıyan/düzelten bir migration
# tüm şirketlerin satırlarını görmelidir. Anahtar adları app/core/tenant_scope.py ile AYNI olmalı
# (birim testi denetler). SESSION_CONTEXT transaction'a bağlı değildir; bağlantı boyunca geçerlidir.
SYSTEM_SCOPE_SQL = "EXEC sys.sp_set_session_context @key = N'konvoy_scope', @value = N'system';"


def run_migrate(conn: pyodbc.Connection, migrations: Sequence[Migration]) -> None:
    """Bekleyen migration'ları sırayla uygular."""
    conn.cursor().execute(SYSTEM_SCOPE_SQL)
    conn.cursor().execute(CREATE_MIGRATIONS_TABLE)
    conn.commit()
    done = applied_versions(conn)
    pending = 0
    for migration in migrations:
        recorded = done.get(migration.version)
        if recorded is not None:
            verify_checksum(migration, recorded)
            continue
        print(f"uygulanıyor: {migration.name} ...", flush=True)
        apply(conn, migration)
        pending += 1
    print(f"bitti: {pending} uygulandı, {len(migrations) - pending} zaten güncel")


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Veritabanı migration çalıştırıcısı.")
    parser.add_argument(
        "--status", action="store_true", help="Yalnızca durumu göster, hiçbir şeyi değiştirme."
    )
    parser.add_argument(
        "--no-create-db",
        action="store_true",
        help="Veritabanını oluşturma/ayarlama (prod, yönetilen sunucu). Yalnızca tabloları uygula.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        settings = load_settings()
        migrations = discover_migrations()
        if not args.status and not args.no_create_db:
            ensure_database(settings)
        target = settings.connection_string(settings.database)
        with pyodbc.connect(target, autocommit=False) as conn:
            if args.status:
                run_status(conn, migrations)
            else:
                if args.no_create_db:
                    warn_if_unexpected_database(conn, settings)
                run_migrate(conn, migrations)
    except (MigrationError, pyodbc.Error) as exc:
        print(f"migration başarısız: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
