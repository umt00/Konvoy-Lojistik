"""Canlı veritabanından ERD üretir: database/docs/erd.md ve database/docs/erd.html.

Kullanım (backend/ klasöründen). macOS'ta migrate.sh ile aynı OpenSSL ayarı gerekir:

    DYLD_LIBRARY_PATH=/opt/homebrew/opt/openssl@3/lib .venv/bin/python scripts/generate_erd.py

Neden elle çizmiyoruz?
    Çizim ile gerçek şema ayrı yerlerde tutulursa zamanla birbirinden kopar ve çizim yalan söyler.
    Bu betik şemayı SQL Server'ın katalog görünümlerinden (sys.tables, sys.columns,
    sys.foreign_keys ...) okur; yani çizimin tek kaynağı migration'lardır (ADR-08).
    Şema değişince migration'ı uygula, sonra bu betiği yeniden çalıştır.

Çıktılar:
    erd.md    Mermaid diyagramı + tüm yabancı anahtarların tablosu. GitHub ve VS Code gösterir.
    erd.html  Aynı diyagramı tarayıcıda açılan, yakınlaştırılabilir tek sayfa olarak gösterir.

Okunabilirlik için neleri çizmiyoruz?
    Her tabloda tekrar eden `tenant_id -> tenants` ve `created_by -> users` bağlantıları çizilmez;
    çizgi kalabalığı iş ilişkilerini gizler. Bu bağlantılar erd.md sonundaki tabloda yer alır.
    `ss_*` (snapshot) kolonları tek satırda özetlenir; irsaliye tablosunda 18 tane vardır.
"""

from __future__ import annotations

import html
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pyodbc

from migrate import MigrationError, Settings, load_settings

DOCS_DIR = Path(__file__).resolve().parents[2] / "database" / "docs"
MARKDOWN_OUTPUT = DOCS_DIR / "erd.md"
HTML_OUTPUT = DOCS_DIR / "erd.html"

# Altyapı tablosu: iş modelinin parçası değil, çizimde yer almaz.
SKIP_TABLES = {"schema_migrations"}
# Bu önekle başlayan kolonlar tek satırda özetlenir (snapshot kolonları).
SNAPSHOT_PREFIX = "ss_"
# Anlamı her tabloda aynı olduğu için çizilmeyen yabancı anahtar kolonları.
HIDDEN_FK_COLUMNS = {"created_by"}
# Tarayıcı sayfasının yüklediği Mermaid sürümü. Sabit tutulur, çünkü "latest" bir gün
# sözdizimini değiştirip çizimi bozabilir.
MERMAID_VERSION = "11.4.1"

# --- Katalog sorguları -------------------------------------------------------------------
# Kolonlar: tablo, kolon, tip, uzunluk, hassasiyet, ölçek, null olabilir mi. Sıra: tanım sırası.
COLUMNS_SQL = """
SELECT t.name, c.name, ty.name, c.max_length, c.precision, c.scale, c.is_nullable
  FROM sys.tables t
  JOIN sys.columns c ON c.object_id = t.object_id
  JOIN sys.types ty ON ty.user_type_id = c.user_type_id
 ORDER BY t.name, c.column_id
"""
# Birincil anahtar ve UNIQUE kısıtı kolonları. index_id, aynı kısıtın kolonlarını gruplamak içindir.
KEYS_SQL = """
SELECT t.name, c.name, i.is_primary_key, i.index_id
  FROM sys.indexes i
  JOIN sys.tables t ON t.object_id = i.object_id
  JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
  JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
 WHERE i.is_primary_key = 1 OR i.is_unique_constraint = 1
"""
# Yabancı anahtarlar: kısıt adı, alt tablo, üst tablo, alt tablodaki kolon ve null olabilir mi.
# Bileşik FK birden fazla satır üretir (her kolon için bir satır).
FKS_SQL = """
SELECT fk.name, child.name, parent.name, cc.name, cc.is_nullable
  FROM sys.foreign_keys fk
  JOIN sys.tables child ON child.object_id = fk.parent_object_id
  JOIN sys.tables parent ON parent.object_id = fk.referenced_object_id
  JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
  JOIN sys.columns cc ON cc.object_id = fkc.parent_object_id AND cc.column_id = fkc.parent_column_id
 ORDER BY child.name, fk.name, fkc.constraint_column_id
"""


@dataclass
class Column:
    name: str
    type_name: str
    nullable: bool


@dataclass
class ForeignKey:
    name: str
    child: str  # FK'yi taşıyan tablo (çoklu tarafı)
    parent: str  # başvurulan tablo (tekil tarafı)
    columns: list[str] = field(default_factory=list)
    # Bileşik FK'de kolonlardan biri null olabiliyorsa ilişki isteğe bağlıdır.
    nullable: bool = False


def type_label(name: str, max_length: int, precision: int, scale: int) -> str:
    """SQL tipini Mermaid'in kabul ettiği tek kelimeye çevirir.

    Mermaid tip adında boşluk ve virgül kabul etmez; bu yüzden `NVARCHAR(200)` yerine
    `nvarchar_200`, `DECIMAL(18,2)` yerine `decimal_18_2` yazılır.
    """
    if name in {"nvarchar", "nchar"}:
        # sys.columns.max_length bayt cinsindendir; unicode'da karakter başına 2 bayt. -1 = MAX.
        size = "max" if max_length == -1 else str(max_length // 2)
        return f"{name}_{size}"
    if name in {"varchar", "char"}:
        return f"{name}_{'max' if max_length == -1 else max_length}"
    if name == "decimal":
        return f"decimal_{precision}_{scale}"
    return name


def fetch_columns(cursor: pyodbc.Cursor) -> dict[str, list[Column]]:
    tables: dict[str, list[Column]] = defaultdict(list)
    for table, col, ty, max_len, prec, scale, nullable in cursor.execute(COLUMNS_SQL):
        if table in SKIP_TABLES:
            continue
        tables[table].append(Column(col, type_label(ty, max_len, prec, scale), bool(nullable)))
    return tables


def fetch_keys(cursor: pyodbc.Cursor) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Tablo başına birincil anahtar kolonlarını ve TEK kolonlu UNIQUE kolonlarını döndürür.

    (tenant_id, id) gibi bileşik UNIQUE kısıtları atlanır. Aksi hâlde `tenant_id` kolonu
    "UK" işaretlenir ve tek başına benzersizmiş gibi yanlış bir izlenim verir.
    """
    primary: dict[str, set[str]] = defaultdict(set)
    uniques: dict[tuple[str, int], list[str]] = defaultdict(list)
    for table, col, is_pk, index_id in cursor.execute(KEYS_SQL):
        if is_pk:
            primary[table].add(col)
        else:
            uniques[(table, int(index_id))].append(col)
    unique: dict[str, set[str]] = defaultdict(set)
    for (table, _index_id), cols in uniques.items():
        if len(cols) == 1:
            unique[table].add(cols[0])
    return primary, unique


def fetch_fks(cursor: pyodbc.Cursor) -> list[ForeignKey]:
    fks: dict[str, ForeignKey] = {}
    for name, child, parent, col, nullable in cursor.execute(FKS_SQL):
        fk = fks.setdefault(name, ForeignKey(name, child, parent))
        fk.columns.append(col)
        fk.nullable = fk.nullable or bool(nullable)
    return list(fks.values())


def business_column(fk: ForeignKey) -> str:
    """İlişkiye anlamını veren kolon: bileşik FK'de `tenant_id` dışındaki kolon."""
    rest = [c for c in fk.columns if c != "tenant_id"]
    return rest[0] if rest else "tenant_id"


def is_hidden(fk: ForeignKey) -> bool:
    """Çizimde gösterilmeyecek (her tabloda tekrar eden) bağlantı mı?"""
    column = business_column(fk)
    return column == "tenant_id" or column in HIDDEN_FK_COLUMNS


def entity_block(
    table: str,
    columns: list[Column],
    primary: set[str],
    unique: set[str],
    fk_columns: set[str],
) -> list[str]:
    """Bir tabloyu Mermaid `tablo { tip kolon ANAHTAR "null" }` bloğu olarak yazar."""
    lines = [f"    {table} {{"]
    snapshot = [c for c in columns if c.name.startswith(SNAPSHOT_PREFIX)]
    for col in columns:
        if col.name.startswith(SNAPSHOT_PREFIX):
            continue  # aşağıda tek satırda özetlenir
        keys = [k for k, on in (("PK", col.name in primary), ("FK", col.name in fk_columns)) if on]
        if col.name in unique and "PK" not in keys:
            keys.append("UK")
        suffix = f" {','.join(keys)}" if keys else ""
        comment = ' "null"' if col.nullable else ""
        lines.append(f"        {col.type_name} {col.name}{suffix}{comment}")
    if snapshot:
        lines.append(f'        snapshot ss_columns "{len(snapshot)} frozen ss_* columns"')
    lines.append("    }")
    return lines


def relation_line(fk: ForeignKey) -> str:
    """Crow's Foot ilişki satırı. `||--o{` = bir (zorunlu) ... sıfır veya çok."""
    parent_side = "|o" if fk.nullable else "||"  # |o = üst kayıt isteğe bağlı
    return f"    {fk.parent} {parent_side}--o{{ {fk.child} : {business_column(fk)}"


def build_diagram(cursor: pyodbc.Cursor) -> tuple[list[str], list[ForeignKey]]:
    """Mermaid diyagram satırlarını ve (gizlilere dahil) tüm FK listesini üretir."""
    columns = fetch_columns(cursor)
    primary, unique = fetch_keys(cursor)
    fks = [fk for fk in fetch_fks(cursor) if fk.child not in SKIP_TABLES]
    # "FK" işareti için: tenant_id ve created_by dahil her yabancı anahtar kolonu.
    fk_cols: dict[str, set[str]] = defaultdict(set)
    for fk in fks:
        fk_cols[fk.child].update(fk.columns)

    diagram = ["erDiagram"]
    for fk in fks:
        if not is_hidden(fk):
            diagram.append(relation_line(fk))
    for table in sorted(columns):
        diagram.extend(
            entity_block(table, columns[table], primary[table], unique[table], fk_cols[table])
        )
    return diagram, fks


def render_markdown(
    settings: Settings, applied: int, diagram: list[str], fks: list[ForeignKey]
) -> str:
    fk_rows = [
        f"| {fk.child} | {', '.join(fk.columns)} | {fk.parent} | "
        f"{'optional' if fk.nullable else 'required'} |"
        for fk in sorted(fks, key=lambda f: (f.child, f.name))
    ]
    return "\n".join(
        [
            "# ERD: FTL Platformu (otomatik üretildi)",
            "",
            f"> Kaynak: `{settings.database}` veritabanının katalog görünümleri, "
            f"{applied} migration uygulanmış.",
            "> Bu dosyayı elle düzenleme. Yeniden üret: `scripts/generate_erd.py`.",
            "> Tarayıcıda görmek için: `erd.html` dosyasını aç.",
            "",
            "Okuma rehberi: `||--o{` = bir kayda (|) karşılık sıfır veya çok kayıt (o{). "
            "`|o--o{` = üst kayıt isteğe bağlı. `PK` birincil, `FK` yabancı, "
            "`UK` benzersiz anahtar, "
            '`"null"` boş olabilir. Tip adlarındaki `_` boyut ayracıdır '
            "(`nvarchar_200`, `decimal_18_2`). "
            "`ss_*` snapshot kolonları tek satırda gösterilir.",
            "",
            "Çizimden çıkarılanlar (tüm tablolarda tekrar eder): `tenant_id` → `tenants` ve "
            "`created_by` → `users`. Hepsi aşağıdaki tabloda var.",
            "",
            "```mermaid",
            *diagram,
            "```",
            "",
            "## Tüm yabancı anahtarlar",
            "",
            "| Alt tablo | Kolon(lar) | Üst tablo | Zorunluluk |",
            "|---|---|---|---|",
            *fk_rows,
            "",
        ]
    )


# Tarayıcı sayfası. Mermaid kütüphanesi CDN'den yüklenir (internet gerekir). Sayfa, sistemin
# açık/koyu temasını izler. Yakınlaştırma CSS `zoom` ile yapılır; kaydırma çubukları kendiliğinden
# güncellenir. Diyagram metni <pre class="mermaid"> içinde durur ve Mermaid onu SVG'ye çevirir.
# Not: süslü parantezler str.format için ikiye katlanmıştır.
HTML_TEMPLATE = """<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ERD: FTL Platformu</title>
<style>
  :root {{ --bg:#ffffff; --fg:#1f2328; --muted:#656d76; --line:#d0d7de; --btn:#f6f8fa; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg:#0d1117; --fg:#e6edf3; --muted:#8b949e; --line:#30363d; --btn:#161b22; }}
  }}
  body {{ margin:0; background:var(--bg); color:var(--fg); font:15px/1.5 system-ui, sans-serif; }}
  header {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center;
            justify-content:space-between; padding:12px 16px;
            border-bottom:1px solid var(--line); position:sticky; top:0;
            background:var(--bg); z-index:1; }}
  h1 {{ font-size:17px; margin:0; }}
  small {{ color:var(--muted); }}
  .tools button {{ background:var(--btn); color:var(--fg); border:1px solid var(--line);
                   border-radius:6px; padding:6px 12px; cursor:pointer; font-size:14px; }}
  .tools button:hover {{ border-color:var(--muted); }}
  #stage {{ overflow:auto; padding:16px; }}
  pre.mermaid {{ margin:0; background:transparent; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>ERD: FTL Platformu</h1>
    <small>{summary}</small>
  </div>
  <div class="tools">
    <button id="out" title="Uzaklaştır">−</button>
    <button id="in" title="Yakınlaştır">+</button>
    <button id="fit" title="Ekrana sığdır">Sığdır</button>
    <button id="one" title="Gerçek boyut">%100</button>
  </div>
</header>
<div id="stage"><pre class="mermaid">
{diagram}
</pre></div>
<script src="https://cdn.jsdelivr.net/npm/mermaid@{version}/dist/mermaid.min.js"></script>
<script>
(async () => {{
  const dark = matchMedia('(prefers-color-scheme: dark)').matches;
  // useMaxWidth=false: diyagram gerçek boyutunda çizilir, küçültülüp okunmaz hâle getirilmez.
  mermaid.initialize({{ startOnLoad: false, theme: dark ? 'dark' : 'default',
                        securityLevel: 'strict', er: {{ useMaxWidth: false }} }});
  await mermaid.run({{ querySelector: 'pre.mermaid' }});

  const stage = document.getElementById('stage');
  const svg = stage.querySelector('svg');
  let zoom = 1;
  const apply = () => {{ svg.style.zoom = zoom; }};
  const fit = () => {{
    svg.style.zoom = 1;
    zoom = Math.min(1, (stage.clientWidth - 32) / svg.getBoundingClientRect().width);
    apply();
  }};
  document.getElementById('in').onclick  = () => {{ zoom = Math.min(zoom * 1.25, 4); apply(); }};
  document.getElementById('out').onclick = () => {{ zoom = Math.max(zoom / 1.25, 0.1); apply(); }};
  document.getElementById('one').onclick = () => {{ zoom = 1; apply(); }};
  document.getElementById('fit').onclick = fit;
  fit();
}})();
</script>
</body>
</html>
"""


def render_html(settings: Settings, applied: int, diagram: list[str]) -> str:
    summary = f"{settings.database} veritabanı, {applied} migration. Otomatik üretildi."
    return HTML_TEMPLATE.format(
        summary=html.escape(summary),
        # Mermaid metni textContent olarak okur; < > & karakterleri güvenli olsun diye kaçırılır.
        diagram=html.escape("\n".join(diagram), quote=False),
        version=MERMAID_VERSION,
    )


def main() -> int:
    try:
        settings = load_settings()
        with pyodbc.connect(settings.connection_string(settings.database)) as conn:
            cursor = conn.cursor()
            diagram, fks = build_diagram(cursor)
            row = cursor.execute("SELECT COUNT(*) FROM dbo.schema_migrations").fetchone()
            applied = int(row[0]) if row else 0
    except (MigrationError, pyodbc.Error) as exc:
        print(f"ERD üretilemedi: {exc}", file=sys.stderr)
        return 1
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    MARKDOWN_OUTPUT.write_text(render_markdown(settings, applied, diagram, fks), encoding="utf-8")
    HTML_OUTPUT.write_text(render_html(settings, applied, diagram), encoding="utf-8")
    print(f"yazıldı: {MARKDOWN_OUTPUT}")
    print(f"yazıldı: {HTML_OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
