"""Türkiye il/ilçe referans tablolarının migration'ını üretir: `024_tr_locations.sql`.

Tek kaynak `database/reference/tr_provinces_districts.csv`'dir (kaynak ve doğrulama notu aynı
klasörün README'sinde). Migration ELLE DÜZENLENMEZ, bu betik üretir:

    python scripts/build_location_migration.py            # dosyayı yazar
    python scripts/build_location_migration.py --check    # güncel mi? (değilse çıkış kodu 1)

Uygulanmış bir migration değiştirilemez (checksum). Bu yüzden `--check`, CSV ile migration'ın
ayrışmadığını garanti eder; idari bölünme değişirse yeni bir migration yazılır.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "database" / "reference" / "tr_provinces_districts.csv"
TARGET = ROOT / "database" / "migrations" / "024_tr_locations.sql"
PROVINCE_COUNT = 81
DISTRICT_COUNT = 973
BATCH = 200  # SQL Server tek INSERT ... VALUES içinde en çok 1000 satır kabul eder

HEADER = """\
-- =====================================================================================
-- 024_tr_locations.sql : TÜRKİYE İL / İLÇE REFERANS TABLOLARI
-- =====================================================================================
-- OTOMATİK ÜRETİLDİ (backend/scripts/build_location_migration.py). ELLE DEĞİŞTİRME.
-- Kaynak: database/reference/tr_provinces_districts.csv (81 il, 973 ilçe; kaynak notu README'de).
--
-- Firma adresindeki il ve ilçe serbest yazı yerine bu listeden SEÇİLİR (025): "İstanbul",
-- "istanbul", "İST" gibi farklı yazımlar oluşamaz.
--   * provinces.code  : plaka kodu (doğal anahtar, 1-81).
--   * districts.id    : NVİ/MAKS ilçe kodu (ör. Gebze = 1338).
--   * UQ_districts_province_id: firma kartında (il, ilçe) çiftini tek FK ile bağlamak için;
--     böylece ilçe başka bir ile ait olamaz.
--   * Şirketten bağımsızdır (tenant_id yok, RLS dışında); uygulama yalnızca okur.

CREATE TABLE dbo.provinces (
    code TINYINT      NOT NULL,
    name NVARCHAR(30) NOT NULL,
    CONSTRAINT PK_provinces PRIMARY KEY (code),
    CONSTRAINT UQ_provinces_name UNIQUE (name),
    CONSTRAINT CK_provinces_code CHECK (code BETWEEN 1 AND 81)
);
GO

CREATE TABLE dbo.districts (
    id            SMALLINT     NOT NULL,
    province_code TINYINT      NOT NULL,
    name          NVARCHAR(40) NOT NULL,
    CONSTRAINT PK_districts PRIMARY KEY (id),
    CONSTRAINT FK_districts_province FOREIGN KEY (province_code) REFERENCES dbo.provinces (code),
    CONSTRAINT UQ_districts_province_name UNIQUE (province_code, name),
    CONSTRAINT UQ_districts_province_id UNIQUE (province_code, id)
);
GO
"""

FOOTER = """
-- Uygulama listeyi değiştiremez (008'deki şema GRANT'ının önüne geçer).
DENY INSERT, UPDATE, DELETE ON OBJECT::dbo.provinces TO app_runtime;
GO
DENY INSERT, UPDATE, DELETE ON OBJECT::dbo.districts TO app_runtime;
GO
"""


@dataclass(frozen=True)
class District:
    province_code: int
    province_name: str
    code: int
    name: str


def read_source(path: Path = SOURCE) -> list[District]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = [
            District(
                int(row["province_code"]),
                row["province_name"],
                int(row["district_code"]),
                row["district_name"],
            )
            for row in csv.DictReader(handle)
        ]
    validate(rows)
    return rows


def validate(rows: list[District]) -> None:
    """Kaynak bozulursa (eksik il, mükerrer kod, çelişkili il adı) üretim durur."""
    provinces = {row.province_code: row.province_name for row in rows}
    problems: list[str] = []
    if sorted(provinces) != list(range(1, PROVINCE_COUNT + 1)):
        problems.append(f"il kodları 1-{PROVINCE_COUNT} değil")
    if len({(row.province_code, row.province_name) for row in rows}) != len(provinces):
        problems.append("aynı plaka kodunda farklı il adı")
    if len(set(provinces.values())) != len(provinces):
        problems.append("mükerrer il adı")
    if len(rows) != DISTRICT_COUNT:
        problems.append(f"ilçe sayısı {len(rows)}, beklenen {DISTRICT_COUNT}")
    if len({row.code for row in rows}) != len(rows):
        problems.append("mükerrer ilçe kodu")
    if len({(row.province_code, row.name) for row in rows}) != len(rows):
        problems.append("aynı ilde mükerrer ilçe adı")
    if problems:
        raise SystemExit("Kaynak geçersiz: " + "; ".join(problems))


def _literal(value: str) -> str:
    return "N'" + value.replace("'", "''") + "'"


def render(rows: list[District]) -> str:
    provinces = sorted({(row.province_code, row.province_name) for row in rows})
    parts = [HEADER, "\nINSERT INTO dbo.provinces (code, name) VALUES\n"]
    parts.append(",\n".join(f"    ({code}, {_literal(name)})" for code, name in provinces))
    parts.append(";\nGO\n")
    ordered = sorted(rows, key=lambda row: (row.province_code, row.code))
    for start in range(0, len(ordered), BATCH):
        batch = ordered[start : start + BATCH]
        parts.append("\nINSERT INTO dbo.districts (id, province_code, name) VALUES\n")
        parts.append(
            ",\n".join(
                f"    ({row.code}, {row.province_code}, {_literal(row.name)})" for row in batch
            )
        )
        parts.append(";\nGO\n")
    parts.append(FOOTER)
    return "".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="güncel değilse çıkış kodu 1")
    args = parser.parse_args()
    text = render(read_source())
    if args.check:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != text:
            print(f"GÜNCEL DEĞİL: {TARGET.relative_to(ROOT)} (betiği çalıştırın)")
            return 1
        print("il/ilçe migration'ı güncel")
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"yazıldı: {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
