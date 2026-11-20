"""Tek dosyalık SQL paketini üretir (OQ-16): `01_schema_ddl.sql` ve `02_data_seed.sql`.

Tek kaynak migration'lar ve demo seed'dir; paket dosyaları ELLE DÜZENLENMEZ, bu betik üretir:
  * 01_schema_ddl.sql : migration'lar sırayla + her birinin `schema_migrations` kaydı. Böylece bu
    dosyayla kurulan veritabanında `scripts/migrate.py` "hepsi güncel" der, çift uygulama olmaz.
  * 02_data_seed.sql  : `database/seeds/demo_seed.sql` (önce `build_demo_seed.py` güncel olmalı).

Kullanım (backend/ klasöründen):
    python scripts/build_sql_bundle.py            # dosyaları yazar
    python scripts/build_sql_bundle.py --check    # güncel mi? (değilse çıkış kodu 1)

Yükleme (boş veritabanı, sqlcmd), sırayla:
    sqlcmd -d <db> -i 01_schema_ddl.sql
    sqlcmd -d <db> -i 02_data_seed.sql
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.migrate import CREATE_MIGRATIONS_TABLE, discover_migrations

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "database" / "sql_bundle"
SEED = ROOT / "database" / "seeds" / "demo_seed.sql"
BANNER = "-- OTOMATİK ÜRETİLDİ (backend/scripts/build_sql_bundle.py). ELLE DEĞİŞTİRME.\n"


def build_schema() -> str:
    parts = [
        BANNER,
        "-- Konvoy şeması: migration 001..N sırayla. SQL Server 2019+ (T-SQL).\n",
        "-- Veritabanı collation: Turkish_100_CI_AS; READ_COMMITTED_SNAPSHOT ON önerilir.\n\n",
        CREATE_MIGRATIONS_TABLE.strip() + "\nGO\n\n",
    ]
    for m in discover_migrations():
        parts.append(f"-- ===== {m.path.name} =====\n")
        parts.append(m.path.read_text(encoding="utf-8").rstrip() + "\nGO\n")
        parts.append(
            "INSERT INTO dbo.schema_migrations (version, name, checksum) VALUES "
            f"({m.version}, N'{m.name}', '{m.checksum}');\nGO\n\n"
        )
    return "".join(parts)


def build_seed() -> str:
    return (
        BANNER
        + "-- Demo verisi. Yalnızca BOŞ veritabanına yüklenir.\n\n"
        + SEED.read_text(encoding="utf-8")
    )


def targets() -> dict[Path, str]:
    return {
        OUT_DIR / "01_schema_ddl.sql": build_schema(),
        OUT_DIR / "02_data_seed.sql": build_seed(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="dosyalar güncel değilse çıkış kodu 1")
    args = ap.parse_args()
    files = targets()
    if args.check:
        stale = [
            p.name
            for p, text in files.items()
            if not p.exists() or p.read_text(encoding="utf-8") != text
        ]
        if stale:
            print(
                f"güncel değil: {', '.join(stale)} (python scripts/build_sql_bundle.py)",
                file=sys.stderr,
            )
            return 1
        print("paket dosyaları güncel")
        return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
        print(f"yazıldı: {path.relative_to(ROOT)} ({len(text.splitlines())} satır)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
