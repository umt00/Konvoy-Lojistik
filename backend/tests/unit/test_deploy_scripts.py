"""Kurulum betikleri ve satır sonu kuralları (Windows ev sahibi paketi dahil).

Windows'ta klonlanınca `.sh` dosyaları CRLF olursa bash çalışmaz, `.sql` dosyaları CRLF olursa
migration checksum'ı değişir. `.gitattributes` bunu önler; bu testler kuralın yerinde ve
dosyaların bozulmamış olduğunu doğrular. Betikler çalıştırılmaz, yalnızca sözdizimi denetlenir.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
# `_env.sh` çalıştırılmaz, `source` ile yüklenir (shebang'i yoktur).
SHELL_SCRIPTS = sorted(
    (
        p
        for p in [*ROOT.glob("deploy/**/*.sh"), *ROOT.glob("backend/scripts/*.sh")]
        if p.name != "_env.sh"
    ),
    key=str,
)


def test_gitattributes_forces_lf_for_scripts_and_migrations() -> None:
    rules = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    for required in ("*.sh text eol=lf", "*.sql text eol=lf", "* text=auto eol=lf"):
        assert required in rules


@pytest.mark.parametrize("path", SHELL_SCRIPTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_shell_scripts_are_lf_with_a_shebang_and_valid_syntax(path: Path) -> None:
    data = path.read_bytes()
    assert b"\r" not in data, "CRLF satır sonu: bash çalıştıramaz"
    assert data.startswith(b"#!/usr/bin/env bash")
    if shutil.which("bash"):
        result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr


def test_migrations_are_lf_so_checksums_match_across_machines() -> None:
    for path in (ROOT / "database" / "migrations").glob("*.sql"):
        assert b"\r" not in path.read_bytes(), f"{path.name} CRLF içeriyor (checksum bozulur)"


def test_powershell_script_has_a_bom_so_turkish_text_survives_windows_powershell() -> None:
    data = (ROOT / "deploy" / "windows" / "1-hazirlik.ps1").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")


def test_windows_guides_reference_files_that_exist() -> None:
    guide = (ROOT / "deploy" / "windows" / "KURULUM.md").read_text(encoding="utf-8")
    for name in ("1-hazirlik.ps1", "2-kur.sh", "durum.sh"):
        assert name in guide
        assert (ROOT / "deploy" / "windows" / name).exists()
    assert (ROOT / "deploy" / "windows" / "3-ekip-baglanti.md").exists()
