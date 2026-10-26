"""Apply database/migrations/NNN_name.sql files in order (ADR-08).

Usage (run in backend/):  uv run python scripts/migrate.py

Steps:
1. Create the database if it is missing (Turkish_100_CI_AS, READ_COMMITTED_SNAPSHOT ON).
2. Create schema_migrations if it is missing.
3. Apply each new file in one transaction. Batches are split on lines that contain only GO.
4. Refuse to run if an applied file changed on disk (checksum mismatch).

Connection settings come from the environment or from the repo-level .env file:
MSSQL_SA_PASSWORD (required), MSSQL_HOST, MSSQL_PORT, MSSQL_DB, MSSQL_USER.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pyodbc

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "database" / "migrations"
ENV_FILE = REPO_ROOT / ".env"
FILE_PATTERN = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
GO_PATTERN = re.compile(r"^\s*GO\s*$", re.IGNORECASE | re.MULTILINE)
DB_COLLATION = "Turkish_100_CI_AS"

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
    """Raised for any condition that must stop the run."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path
    checksum: str

    def batches(self) -> list[str]:
        sql = self.path.read_text(encoding="utf-8")
        return [part.strip() for part in GO_PATTERN.split(sql) if part.strip()]


@dataclass(frozen=True)
class Settings:
    host: str
    port: str
    database: str
    user: str
    password: str

    def connection_string(self, database: str) -> str:
        # Braces escape ; and } inside an ODBC value.
        password = "{" + self.password.replace("}", "}}") + "}"
        return (
            "DRIVER={ODBC Driver 18 for SQL Server};"
            f"SERVER={self.host},{self.port};DATABASE={database};"
            f"UID={self.user};PWD={password};"
            "TrustServerCertificate=yes"  # local development only
        )


def read_env_file(path: Path) -> dict[str, str]:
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


def load_settings() -> Settings:
    env = {**read_env_file(ENV_FILE), **os.environ}
    password = env.get("MSSQL_SA_PASSWORD")
    if not password:
        raise MigrationError("MSSQL_SA_PASSWORD is not set (environment or .env).")
    return Settings(
        host=env.get("MSSQL_HOST", "localhost"),
        port=env.get("MSSQL_PORT", "1433"),
        database=env.get("MSSQL_DB", "ftl"),
        user=env.get("MSSQL_USER", "sa"),
        password=password,
    )


def discover_migrations() -> list[Migration]:
    migrations: list[Migration] = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = FILE_PATTERN.match(path.name)
        if match is None:
            raise MigrationError(f"Bad migration file name: {path.name} (expected NNN_name.sql).")
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        migrations.append(Migration(int(match.group(1)), path.stem, path, checksum))
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise MigrationError("Duplicate migration version numbers.")
    if versions != list(range(1, len(versions) + 1)):
        raise MigrationError(f"Migration numbers must be 1..N without gaps, found {versions}.")
    return migrations


def ensure_database(settings: Settings) -> None:
    # CREATE/ALTER DATABASE cannot run inside a transaction: use autocommit on master.
    with pyodbc.connect(settings.connection_string("master"), autocommit=True) as conn:
        cursor = conn.cursor()
        db = settings.database
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", db):
            raise MigrationError(f"Unsafe database name: {db!r}")
        row = cursor.execute("SELECT 1 FROM sys.databases WHERE name = ?", db).fetchone()
        if row is None:
            cursor.execute(f"CREATE DATABASE [{db}] COLLATE {DB_COLLATION}")
            print(f"created database {db} ({DB_COLLATION})")
        row = cursor.execute(
            "SELECT is_read_committed_snapshot_on FROM sys.databases WHERE name = ?", db
        ).fetchone()
        if row is not None and not row[0]:
            cursor.execute(
                f"ALTER DATABASE [{db}] SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE"
            )
            print(f"enabled READ_COMMITTED_SNAPSHOT on {db}")


def applied_versions(conn: pyodbc.Connection) -> dict[int, str]:
    rows = conn.cursor().execute("SELECT version, checksum FROM dbo.schema_migrations").fetchall()
    return {int(r[0]): str(r[1]).strip() for r in rows}


def apply(conn: pyodbc.Connection, migration: Migration) -> None:
    cursor = conn.cursor()
    try:
        for batch in migration.batches():
            cursor.execute(batch)
            while cursor.nextset():  # drain, so a late error in a batch is raised here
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


def main() -> int:
    try:
        settings = load_settings()
        migrations = discover_migrations()
        ensure_database(settings)
        target = settings.connection_string(settings.database)
        with pyodbc.connect(target, autocommit=False) as conn:
            conn.cursor().execute(CREATE_MIGRATIONS_TABLE)
            conn.commit()
            done = applied_versions(conn)
            pending = 0
            for migration in migrations:
                recorded = done.get(migration.version)
                if recorded is not None:
                    if recorded != migration.checksum:
                        raise MigrationError(
                            f"{migration.name}: file changed after it was applied. "
                            "Never edit an applied migration; add a new numbered file."
                        )
                    continue
                print(f"applying {migration.name} ...", flush=True)
                apply(conn, migration)
                pending += 1
            print(f"done: {pending} applied, {len(migrations) - pending} already up to date")
    except (MigrationError, pyodbc.Error) as exc:
        print(f"migration failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
