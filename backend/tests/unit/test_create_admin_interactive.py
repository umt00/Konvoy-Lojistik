"""scripts/create_admin.py soru sorma (etkileşimli) modu: veritabanı gerekmez."""

from __future__ import annotations

import argparse
from collections.abc import Callable

import pytest

from scripts import create_admin

TENANTS = [("ACME", "Acme Nakliyat"), ("DEMO", "Demo Nakliyat A.Ş.")]


def scripted(*answers: str) -> Callable[[str], str]:
    queue = list(answers)
    return lambda _prompt: queue.pop(0)


def fresh_args() -> argparse.Namespace:
    return create_admin.parse_args([])


def test_asks_email_name_role_and_existing_company() -> None:
    args = fresh_args()
    create_admin.fill_interactively(
        args,
        ask=scripted("Musteri@Sirket.com", "Ayşe Yılmaz", "2", "1", "2"),  # OPERATOR, davet, DEMO
        tenants=TENANTS,
    )
    assert args.email == "musteri@sirket.com"
    assert args.full_name == "Ayşe Yılmaz"
    assert args.role == "OPERATOR"
    assert args.invite is True  # "davet e-postası gönder" seçildi
    assert args.tenant_code == "DEMO"


def test_blank_name_keeps_default() -> None:
    args = fresh_args()
    create_admin.fill_interactively(
        args, ask=scripted("a@konvoytest.com", "", "1", "2", "1"), tenants=TENANTS
    )
    assert args.full_name == "Sistem Yöneticisi"
    assert args.role == "ADMIN"
    assert args.invite is False  # "parolayı ben belirleyeyim" seçildi
    assert args.tenant_code == "ACME"


def test_asks_again_after_invalid_email_and_bad_menu_choice(
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = fresh_args()
    create_admin.fill_interactively(
        args,
        ask=scripted(
            "bu-bir-eposta-degil", "iyi@konvoytest.com", "Ad", "9", "x", "3", "9", "1", "1"
        ),
        tenants=TENANTS,
    )
    assert args.email == "iyi@konvoytest.com"
    assert args.role == "FINANCE"
    assert "Geçersiz e-posta" in capsys.readouterr().out


def test_new_company_collects_required_fields_and_validates_tax_number() -> None:
    args = fresh_args()
    create_admin.fill_interactively(
        args,
        ask=scripted(
            "yeni@konvoytest.com",
            "Veli",
            "1",
            "1",
            "3",  # "Yeni şirket oluştur"
            "bravo",
            "Bravo Lojistik",
            "Kadıköy VD",
            "123",
            "9876543210",
            "İstanbul",
        ),
        tenants=TENANTS,
    )
    assert args.tenant_code == "BRAVO"  # büyük harfe çevrildi
    assert args.tenant_title == "Bravo Lojistik"
    assert args.tax_office == "Kadıköy VD"
    assert args.tax_number == "9876543210"  # "123" reddedildi, tekrar soruldu
    assert args.address == "İstanbul"


def test_without_email_and_without_terminal_it_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="--email"):
        create_admin.main([])


def test_invite_flag_defaults_to_password_mode_when_not_asked() -> None:
    assert fresh_args().invite is False
    assert create_admin.parse_args(["--email", "a@konvoytest.com", "--invite"]).invite is True
