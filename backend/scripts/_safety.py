"""Komut satırı betikleri için ortam korumaları (yönerge CFG-03).

İki tür betik var:
  * Demo/geliştirme betikleri (ör. demo hesaplarına ortak parola veren `demo_users.py`): canlıda
    (APP_ENV=prod) HİÇ çalışmaz -> `refuse_in_prod`.
  * İşletme betikleri (şirket/kullanıcı açma, paket sınırı): canlıda gereklidir ama yanlış
    terminalde "yerel sanılarak" çalıştırılmamalıdır -> `confirm_prod_write`: hedef veritabanını
    gösterir ve `--yes` ya da terminalde açıkça "evet" yazılmasını ister. Etkileşimsiz çalışmada
    `--yes` şarttır.

Parola gibi gizli değerler ekrana YAZILMAZ: yalnızca sunucu ve veritabanı adı gösterilir.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TextIO

from sqlalchemy.engine import make_url

from app.core.config import Settings

CONFIRM_WORD = "evet"
PROD_YES_HELP = "Canlı ortamda (APP_ENV=prod) yazma onayı; etkileşimsiz çalıştırmada zorunlu."


def describe_target(settings: Settings) -> str:
    """`sunucu:port/veritabanı` (kullanıcı adı ve parola gösterilmez)."""
    try:
        url = make_url(settings.database_url.get_secret_value())
    except Exception:  # ayrıştırılamayan adresin kendisi de ekrana basılmaz
        return "(veritabanı adresi okunamadı)"
    return f"{url.host}:{url.port or 1433}/{url.database}"


def refuse_in_prod(settings: Settings, what: str) -> None:
    if settings.app_env == "prod":
        raise SystemExit(f"{what} canlı ortamda (APP_ENV=prod) çalıştırılamaz.")


def confirm_prod_write(
    settings: Settings,
    *,
    action: str,
    assume_yes: bool,
    stdin: TextIO | None = None,
    ask: Callable[[str], str] = input,
    out: TextIO | None = None,
) -> None:
    """Canlıda yazmadan önce açık onay ister; onay yoksa SystemExit (hiçbir şey yazılmaz)."""
    if settings.app_env != "prod":
        return
    stdin = stdin or sys.stdin
    out = out or sys.stderr
    print(f"DİKKAT: CANLI veritabanı ({describe_target(settings)}). İşlem: {action}", file=out)
    if assume_yes:
        return
    if not stdin.isatty():
        raise SystemExit("Canlı ortamda etkileşimsiz çalıştırma için --yes gerekir.")
    answer = ask(f'Devam etmek için "{CONFIRM_WORD}" yazın: ').strip().lower()
    if answer != CONFIRM_WORD:
        raise SystemExit("Onay verilmedi; hiçbir şey yazılmadı.")
