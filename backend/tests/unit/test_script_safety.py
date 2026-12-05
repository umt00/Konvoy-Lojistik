"""Betik ortam korumaları (CFG-03): canlıda demo betiği çalışmaz, işletme betikleri onay ister.

Her senaryoda veritabanına giden fonksiyon "patlayan" bir sahteyle değiştirilir: onay olmadan
çağrılırsa test başarısız olur (koruma, yazmadan ÖNCE çalışmalı).
"""

from __future__ import annotations

import io
from typing import Any

import pytest

import app.core.config as config_module
import scripts.create_admin as create_admin
import scripts.demo_users as demo_users
import scripts.provision_tenant as provision_tenant
import scripts.set_tenant_limits as set_tenant_limits
from scripts._safety import confirm_prod_write, describe_target, refuse_in_prod
from tests.unit.test_app_wiring import settings_for

SECRET_PASSWORD = "Gizli-Sifre-123"
PROD_URL = (
    f"mssql+pyodbc://ftl_app:{SECRET_PASSWORD}@db.canli.local:1433/ftl"
    "?driver=ODBC+Driver+18+for+SQL+Server"
)


class Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def prod() -> Any:
    return settings_for("prod", database_url=PROD_URL, trusted_proxies="none")


def local() -> Any:
    return settings_for("local", mfa_enabled=False)


def must_not_run(*args: object, **kwargs: object) -> Any:
    raise AssertionError("koruma atlandı: veritabanına yazan fonksiyon çağrıldı")


# --------------------------------------------------------------------------- yardımcılar


def test_describe_target_hides_credentials() -> None:
    text = describe_target(prod())
    assert text == "db.canli.local:1433/ftl"
    assert SECRET_PASSWORD not in text and "ftl_app" not in text


def test_refuse_in_prod_only_blocks_prod() -> None:
    refuse_in_prod(local(), "x")
    refuse_in_prod(settings_for("local", mfa_enabled=False, app_env="test"), "x")
    with pytest.raises(SystemExit, match="canlı"):
        refuse_in_prod(prod(), "x")


def test_confirm_is_silent_outside_prod() -> None:
    out = io.StringIO()
    confirm_prod_write(local(), action="a", assume_yes=False, stdin=io.StringIO(), out=out)
    assert out.getvalue() == ""


def test_confirm_with_yes_shows_target_without_password() -> None:
    out = io.StringIO()
    confirm_prod_write(prod(), action="şirket kur: ACME", assume_yes=True, out=out)
    assert "CANLI" in out.getvalue() and "db.canli.local:1433/ftl" in out.getvalue()
    assert "ACME" in out.getvalue()
    assert SECRET_PASSWORD not in out.getvalue()


def test_confirm_non_interactive_prod_requires_yes() -> None:
    with pytest.raises(SystemExit, match="--yes"):
        confirm_prod_write(
            prod(), action="a", assume_yes=False, stdin=io.StringIO(), out=io.StringIO()
        )


@pytest.mark.parametrize("answer", ["evet", " EVET "])
def test_confirm_interactive_accepts_the_word(answer: str) -> None:
    confirm_prod_write(
        prod(), action="a", assume_yes=False, stdin=Tty(), ask=lambda _: answer, out=io.StringIO()
    )


@pytest.mark.parametrize("answer", ["", "e", "yes", "hayır", "evet değil"])
def test_confirm_interactive_refuses_anything_else(answer: str) -> None:
    with pytest.raises(SystemExit, match="Onay verilmedi"):
        confirm_prod_write(
            prod(),
            action="a",
            assume_yes=False,
            stdin=Tty(),
            ask=lambda _: answer,
            out=io.StringIO(),
        )


# --------------------------------------------------------------------------- betikler


@pytest.fixture
def in_prod(monkeypatch: pytest.MonkeyPatch) -> None:
    """Betikler canlı ayarı görsün; stdin terminal değil (otomasyon gibi)."""
    settings = prod()
    monkeypatch.setattr(config_module, "get_settings", lambda: settings)
    monkeypatch.setattr(demo_users, "get_settings", lambda: settings)
    monkeypatch.setattr("sys.stdin", io.StringIO())


def test_demo_users_never_runs_in_prod(in_prod: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(demo_users, "read_password", must_not_run)
    monkeypatch.setattr(demo_users, "get_engine", must_not_run)
    with pytest.raises(SystemExit, match="canlı"):
        demo_users.main()


def test_set_tenant_limits_needs_yes_in_prod(
    in_prod: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(set_tenant_limits, "apply", must_not_run)
    with pytest.raises(SystemExit, match="--yes"):
        set_tenant_limits.main(["--code", "ACME", "--max-users", "5"])

    monkeypatch.setattr(set_tenant_limits, "apply", lambda args: "yazıldı")
    assert set_tenant_limits.main(["--code", "ACME", "--max-users", "5", "--yes"]) == 0


def test_set_tenant_limits_show_needs_no_confirmation(
    in_prod: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(set_tenant_limits, "apply", lambda args: "gösterildi")
    assert set_tenant_limits.main(["--code", "ACME", "--show"]) == 0


def test_create_admin_needs_yes_in_prod(in_prod: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(create_admin, "create_admin", must_not_run)
    monkeypatch.setattr(create_admin, "create_invited_user", must_not_run)
    monkeypatch.setattr(create_admin, "read_password", must_not_run)
    for extra in ([], ["--invite"]):
        with pytest.raises(SystemExit, match="--yes"):
            create_admin.main(["--email", "yeni@firma.com.tr", "--tenant-code", "ACME", *extra])


def test_provision_tenant_needs_yes_in_prod(in_prod: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provision_tenant, "provision", must_not_run)
    argv = [
        "--code", "ACME", "--title", "Acme Nakliyat", "--tax-office", "Kadıköy",
        "--tax-number", "1234567890", "--address", "İstanbul",
        "--invite", "yonetici@acme.com.tr:ADMIN",
    ]  # fmt: skip
    with pytest.raises(SystemExit, match="--yes"):
        provision_tenant.main(argv)

    monkeypatch.setattr(provision_tenant, "provision", lambda *a: "kuruldu")
    assert provision_tenant.main([*argv, "--yes"]) == 0
