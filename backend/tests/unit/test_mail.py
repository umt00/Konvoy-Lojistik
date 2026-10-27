"""core/mail.py birim testleri: gerçek SMTP sunucusuna bağlanmadan (smtplib taklit edilir)."""

from __future__ import annotations

import logging
import smtplib
from typing import Any, ClassVar

import pytest

from app.core import mail
from app.core.mail import OutgoingMail, SmtpEmailSender, build_login_code_mail, deliver


class FakeSmtp:
    """smtplib.SMTP / SMTP_SSL yerine geçen kayıtçı."""

    instances: ClassVar[list[FakeSmtp]] = []

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls: list[str] = []
        self.sent: list[Any] = []
        self.esmtp_features: dict[str, str] = {"auth": "LOGIN PLAIN XOAUTH2"}
        self.reject_login = False
        FakeSmtp.instances.append(self)

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *args: object) -> None:
        self.calls.append("quit")

    def starttls(self, **kwargs: Any) -> None:
        self.calls.append("starttls")
        assert kwargs["context"] is not None  # sertifika doğrulayan bağlam verilmeli

    def ehlo_or_helo_if_needed(self) -> None:
        self.calls.append("ehlo")

    def auth_plain(self, challenge: object = None) -> str:
        return "plain"

    def auth_login(self, challenge: object = None) -> str:
        return "login"

    def auth(self, mechanism: str, authobject: Any) -> None:
        self.calls.append(f"auth:{mechanism}:{self.user}")
        if self.reject_login:
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")

    def send_message(self, message: Any) -> None:
        self.calls.append("send")
        self.sent.append(message)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSmtp]:
    FakeSmtp.instances = []
    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", FakeSmtp)
    return FakeSmtp


def sender(**overrides: Any) -> SmtpEmailSender:
    args: dict[str, Any] = {
        "host": "smtp.gmail.com",
        "port": 587,
        "security": "starttls",
        "username": "gonderen@gmail.com",
        "password": "uygulama-sifresi",
        "mail_from": "gonderen@gmail.com",
    }
    args.update(overrides)
    return SmtpEmailSender(**args)


def a_mail() -> OutgoingMail:
    return build_login_code_mail(to="kisi@example.com", code="042917", ttl_minutes=10)


def test_starttls_flow_logs_in_and_sends() -> None:
    sender().send(a_mail())
    smtp = FakeSmtp.instances[0]
    assert (smtp.host, smtp.port) == ("smtp.gmail.com", 587)
    assert smtp.calls == ["starttls", "ehlo", "auth:PLAIN:gonderen@gmail.com", "send", "quit"]
    assert smtp.password == "uygulama-sifresi"
    assert smtp.kwargs["timeout"] == mail.SMTP_TIMEOUT_SECONDS


def test_message_headers_and_body() -> None:
    sender().send(a_mail())
    message = FakeSmtp.instances[0].sent[0]
    assert message["From"] == "gonderen@gmail.com"
    assert message["To"] == "kisi@example.com"
    assert message["Subject"] == "Konvoy giriş doğrulama kodunuz"
    text = message.get_body(("plain",)).get_content()
    assert "042917" in text
    assert "10 dakika" in text
    html = message.get_body(("html",)).get_content()
    assert "042917" in html


def test_ssl_mode_uses_ssl_connection_without_starttls() -> None:
    sender(security="ssl", port=465).send(a_mail())
    smtp = FakeSmtp.instances[0]
    assert "starttls" not in smtp.calls
    assert smtp.kwargs["context"] is not None
    assert smtp.port == 465


def test_none_mode_skips_tls_and_login_without_credentials() -> None:
    sender(security="none", username="", password="", port=1025).send(a_mail())
    assert FakeSmtp.instances[0].calls == ["send", "quit"]


def test_code_is_not_in_mail_repr() -> None:
    assert "042917" not in repr(a_mail())


def test_deliver_swallows_errors_and_logs_only_the_error_type(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Boom:
        def send(self, _mail: OutgoingMail) -> None:
            raise ConnectionRefusedError("kisi@example.com 042917 uygulama-sifresi")

    with caplog.at_level(logging.ERROR, logger="app.mail"):
        deliver(Boom(), a_mail())  # istisna fırlatmamalı

    assert "ConnectionRefusedError" in caplog.text
    for secret in ("kisi@example.com", "042917", "uygulama-sifresi"):
        assert secret not in caplog.text


def test_rejected_credentials_surface_as_authentication_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gerçek 535 hatası, 'bağlantı kesildi' arkasında GİZLENMEMELİ (Gmail'de yaşanan sorun)."""
    original_init = FakeSmtp.__init__

    def rejecting(self: FakeSmtp, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        self.reject_login = True

    monkeypatch.setattr(FakeSmtp, "__init__", rejecting)
    with pytest.raises(smtplib.SMTPAuthenticationError) as info:
        sender().send(a_mail())
    assert info.value.smtp_code == 535
    assert FakeSmtp.instances[0].calls.count("auth:PLAIN:gonderen@gmail.com") == 1  # tek deneme
    assert "send" not in FakeSmtp.instances[0].calls


def test_login_method_is_used_when_plain_is_not_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_init = FakeSmtp.__init__

    def only_login(self: FakeSmtp, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        self.esmtp_features = {"auth": "LOGIN"}

    monkeypatch.setattr(FakeSmtp, "__init__", only_login)
    sender().send(a_mail())
    assert "auth:LOGIN:gonderen@gmail.com" in FakeSmtp.instances[0].calls


def test_server_without_supported_login_method_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_init = FakeSmtp.__init__

    def nothing(self: FakeSmtp, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        self.esmtp_features = {"auth": "XOAUTH2"}

    monkeypatch.setattr(FakeSmtp, "__init__", nothing)
    with pytest.raises(smtplib.SMTPNotSupportedError):
        sender().send(a_mail())


def test_sender_name_is_shown_and_reply_to_is_set() -> None:
    sender(from_name="Konvoy", reply_to="destek@konvoy.example").send(a_mail())
    message = FakeSmtp.instances[0].sent[0]
    assert message["From"] == "Konvoy <gonderen@gmail.com>"
    assert message["Reply-To"] == "destek@konvoy.example"
    assert message["Auto-Submitted"] == "auto-generated"


def test_non_ascii_sender_name_is_encoded_safely() -> None:
    sender(from_name="Konvoy Bildirim Şirketi").send(a_mail())
    message = FakeSmtp.instances[0].sent[0]
    assert message["From"].addresses[0].display_name == "Konvoy Bildirim Şirketi"
    assert message["From"].addresses[0].addr_spec == "gonderen@gmail.com"


def test_mail_is_multipart_with_plain_text_first() -> None:
    sender().send(a_mail())
    message = FakeSmtp.instances[0].sent[0]
    assert message.get_content_type() == "multipart/alternative"
    assert [part.get_content_type() for part in message.iter_parts()] == [
        "text/plain",
        "text/html",
    ]


def test_header_injection_through_the_sender_name_is_refused() -> None:
    with pytest.raises(ValueError):
        sender(from_name="Konvoy\r\nBcc: kurban@example.com").send(a_mail())
