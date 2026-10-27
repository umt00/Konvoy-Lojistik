"""scripts/setup_mail.py birim testleri: gerçek Gmail'e HİÇ bağlanılmaz (taklit edilir)."""

from __future__ import annotations

import os
import smtplib
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from scripts import setup_mail

APP_PASSWORD = "abcdefghijklmnop"


def scripted(*answers: str) -> Callable[[str], str]:
    """Sırayla verilen cevapları döndüren sahte `input`."""
    queue = list(answers)
    return lambda _prompt: queue.pop(0)


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / ".env"
    path.write_text(
        "# yorum satırı korunmalı\nJWT_SECRET=gizli-deger\nMFA_ENABLED=false\n"
        "SMTP_HOST=localhost\n\nDATABASE_URL=mssql+pyodbc://u:p@h/db\n",
        encoding="utf-8",
    )
    return path


# ----------------------------------------------------------------------------- update_env


def test_update_env_replaces_adds_and_preserves_the_rest(env_file: Path) -> None:
    setup_mail.update_env(env_file, {"MFA_ENABLED": "true", "SMTP_USERNAME": "a@gmail.com"})
    lines = env_file.read_text(encoding="utf-8").splitlines()

    assert lines[0] == "# yorum satırı korunmalı"
    assert "JWT_SECRET=gizli-deger" in lines
    assert "DATABASE_URL=mssql+pyodbc://u:p@h/db" in lines
    assert "MFA_ENABLED=true" in lines and "MFA_ENABLED=false" not in lines
    assert lines[-1] == "SMTP_USERNAME=a@gmail.com"  # olmayan anahtar sona eklendi
    assert lines.count("") == 1  # boş satır da korundu


def test_update_env_sets_owner_only_permissions(env_file: Path) -> None:
    env_file.chmod(0o644)
    setup_mail.update_env(env_file, {"MFA_ENABLED": "true"})
    assert stat.S_IMODE(os.stat(env_file).st_mode) == 0o600


def test_update_env_creates_missing_file(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    setup_mail.update_env(path, {"A": "1"})
    assert path.read_text(encoding="utf-8") == "A=1\n"


@pytest.mark.parametrize("bad", ["a\nINJECTED=1", "a\rb"])
def test_update_env_rejects_newline_injection(env_file: Path, bad: str) -> None:
    before = env_file.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        setup_mail.update_env(env_file, {"SMTP_PASSWORD": bad})
    assert env_file.read_text(encoding="utf-8") == before


# ----------------------------------------------------------------------------- şifre biçimi


def test_google_style_password_with_spaces_is_normalized() -> None:
    assert setup_mail.normalize_app_password("abcd efgh ijkl mnop") == APP_PASSWORD
    assert setup_mail.check_app_password(APP_PASSWORD) is None


@pytest.mark.parametrize("bad", ["", "kisa", "NormalParola123!", "abcdefghijklmno1", "x" * 17])
def test_normal_looking_password_is_refused_without_echoing_it(bad: str) -> None:
    message = setup_mail.check_app_password(bad)
    assert message is not None
    if bad:
        assert bad not in message


# ----------------------------------------------------------------------------- Gmail akışı


def test_successful_setup_tests_mail_then_writes_env(
    env_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[tuple[str, str]] = []

    code = setup_mail.setup_gmail(
        None,
        env_path=env_file,
        ask=scripted("ben@gmail.com", "Konvoy Bildirim"),
        ask_secret=lambda _p: "abcd efgh ijkl mnop",
        tester=lambda address, password: sent.append((address, password)),
    )

    assert code == 0
    assert sent == [("ben@gmail.com", APP_PASSWORD)]  # test postası denendi, boşluksuz şifreyle
    text = env_file.read_text(encoding="utf-8")
    for line in (
        "SMTP_HOST=smtp.gmail.com",
        "SMTP_PORT=587",
        "SMTP_SECURITY=starttls",
        "SMTP_USERNAME=ben@gmail.com",
        f"SMTP_PASSWORD={APP_PASSWORD}",
        "MAIL_FROM=ben@gmail.com",
        "MAIL_FROM_NAME=Konvoy Bildirim",
        "MFA_ENABLED=true",
    ):
        assert line in text.splitlines()
    assert "JWT_SECRET=gizli-deger" in text
    # Şifre ekrana yazdırılmadı.
    assert APP_PASSWORD not in capsys.readouterr().out


def test_failed_test_mail_leaves_env_untouched_and_explains(
    env_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = env_file.read_text(encoding="utf-8")

    def refuse(_address: str, _password: str) -> None:
        raise smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")

    code = setup_mail.setup_gmail(
        "ben@gmail.com",
        env_path=env_file,
        ask=scripted(),
        ask_secret=lambda _p: APP_PASSWORD,
        from_name="Konvoy",
        tester=refuse,
    )

    assert code == 1
    assert env_file.read_text(encoding="utf-8") == before  # .env DEĞİŞMEDİ
    captured = capsys.readouterr()
    assert "uygulama şifresi" in captured.err
    assert APP_PASSWORD not in captured.out + captured.err


def test_bad_password_format_is_refused_before_any_mail_is_sent(env_file: Path) -> None:
    called: list[bool] = []

    code = setup_mail.setup_gmail(
        "ben@gmail.com",
        env_path=env_file,
        ask=scripted(),
        ask_secret=lambda _p: "NormalGmailSifrem1!",
        tester=lambda *_a: called.append(True),
    )

    assert code == 1
    assert called == []


def test_invalid_email_is_refused(env_file: Path) -> None:
    code = setup_mail.setup_gmail(
        "adres-degil", env_path=env_file, ask=scripted(), ask_secret=lambda _p: APP_PASSWORD
    )
    assert code == 1


def test_mailpit_preset_switches_back_to_local_inbox(env_file: Path) -> None:
    assert setup_mail.setup_mailpit(env_file) == 0
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert "SMTP_HOST=localhost" in lines
    assert "SMTP_PORT=1025" in lines
    assert "SMTP_SECURITY=none" in lines
    assert "MFA_ENABLED=true" in lines
