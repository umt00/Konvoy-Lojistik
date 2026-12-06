"""API sözleşmesini (OpenAPI) dosyaya yazar: docs/api/openapi.json.

Ön yüz ekibi bu dosyadan istemci kodu ve tipleri üretebilir (ör. openapi-typescript). Swagger
(`/docs`) yalnız yerelde açıktır; dosya, sunucu çalışmadan da sözleşmeyi gösterir.

Kullanım (backend/ klasöründen):
    .venv/bin/python scripts/export_openapi.py          # dosyayı yeniden yaz
    .venv/bin/python scripts/export_openapi.py --check  # dosya güncel mi? değilse çıkış kodu 1

Bir uç nokta ya da şema değişince komutu çalıştırıp dosyayı aynı commit'e ekleyin. Birim testi
(tests/unit/test_openapi_export.py) dosya eskiyse kırmızı yanar.

Çıktı ortam ayarlarına (.env) BAĞLI DEĞİLDİR: sabit, sahte ayarlarla üretilir; böylece her
makinede aynı dosya çıkar.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OUTPUT = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"

# Yalnız uygulamayı kurmak için: veritabanına bağlanılmaz, token imzalanmaz.
_PLACEHOLDER_DB = (
    "mssql+pyodbc://export:export@127.0.0.1:1433/ftl?driver=ODBC+Driver+18+for+SQL+Server"
)
_PLACEHOLDER_SECRET = "openapi-export-only-0123456789-abcdefghijklmnop"


def build_spec() -> dict[str, Any]:
    from app.core.config import Settings
    from app.main import create_app

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=_PLACEHOLDER_DB,
        jwt_secret=_PLACEHOLDER_SECRET,
        app_env="local",
        mfa_enabled=False,  # SMTP ayarı istemesin; uç noktalar ve şemalar aynıdır
    )
    return create_app(settings).openapi()


def render(spec: dict[str, Any]) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="OpenAPI sözleşmesini docs/api/openapi.json'a yazar.")
    p.add_argument("--check", action="store_true", help="Yazma; dosya güncel değilse 1 döndür.")
    args = p.parse_args(argv)

    content = render(build_spec())
    if args.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != content:
            print(f"{OUTPUT} güncel değil: scripts/export_openapi.py çalıştırın.")
            return 1
        print(f"{OUTPUT} güncel.")
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(content, encoding="utf-8")
    print(f"Yazıldı: {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
