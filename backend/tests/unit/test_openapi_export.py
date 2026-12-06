"""docs/api/openapi.json, kodla aynı sözleşmeyi göstermeli (ön yüz ekibi bu dosyayı kullanır).

Kırmızıysa: `.venv/bin/python scripts/export_openapi.py` çalıştırın ve dosyayı commit'e ekleyin.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import export_openapi


def test_committed_contract_matches_the_code() -> None:
    assert export_openapi.OUTPUT.exists(), "docs/api/openapi.json yok: export_openapi.py çalıştırın"
    committed = export_openapi.OUTPUT.read_text(encoding="utf-8")
    assert committed == export_openapi.render(export_openapi.build_spec()), (
        "docs/api/openapi.json eski: scripts/export_openapi.py çalıştırın"
    )


def test_export_ignores_the_local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Makineye özel ayar (ör. JWT süresi, CORS) sözleşme dosyasını değiştirmez."""
    baseline = export_openapi.render(export_openapi.build_spec())
    monkeypatch.setenv("JWT_EXPIRE_MINUTES", "15")
    monkeypatch.setenv("CORS_ORIGINS", "https://x.example.com")
    monkeypatch.setenv("APP_ENV", "prod")
    assert export_openapi.render(export_openapi.build_spec()) == baseline


def test_contract_lists_the_session_endpoints() -> None:
    paths = json.loads(export_openapi.render(export_openapi.build_spec()))["paths"]
    for path in (
        "/api/v1/auth/login",
        "/api/v1/auth/mfa/verify",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/accept-invite",
    ):
        assert path in paths


def test_check_mode_reports_a_stale_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale = tmp_path / "openapi.json"
    stale.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(export_openapi, "OUTPUT", stale)
    assert export_openapi.main(["--check"]) == 1
    assert export_openapi.main([]) == 0
    assert export_openapi.main(["--check"]) == 0
