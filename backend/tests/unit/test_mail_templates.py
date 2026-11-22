"""E-posta şablonları: içerik, kaçış (XSS), bağlantı kuralı, düz metin/HTML eşliği."""

from __future__ import annotations

import re

import pytest

from app.core.mail import (
    brand_from,
    build_invite_mail,
    build_login_code_mail,
    build_reset_mail,
)
from app.core.mail_templates import Brand, MailContent, render_html, render_text

LINK = "https://konvoy.example/#invite=" + "A" * 43


def test_login_code_mail_shows_the_code_in_both_formats() -> None:
    mail = build_login_code_mail(to="a@x.com", code="042917", ttl_minutes=10)

    assert "042917" in mail.body and mail.html is not None and "042917" in mail.html
    assert "10 dakika" in mail.body and "10 dakika" in mail.html
    assert "kimseyle paylaşmayın" in mail.body and "kimseyle paylaşmayın" in mail.html
    assert "Doğrulama kodunuz: 042917" in mail.html  # gelen kutusu önizlemesi


def test_invite_mail_has_a_button_and_a_plain_link_fallback() -> None:
    mail = build_invite_mail(to="a@x.com", full_name="Ayşe", link=LINK, ttl_hours=48)

    assert mail.html is not None
    assert f'href="{LINK}"' in mail.html
    assert mail.html.count(LINK) == 2  # düğme + yapıştırılabilir düz bağlantı
    assert f"    {LINK}" in mail.body
    assert "48 saat" in mail.body and "48 saat" in mail.html


def test_reset_mail_mentions_the_ignore_notice() -> None:
    mail = build_reset_mail(to="a@x.com", link=LINK.replace("invite", "reset"), ttl_minutes=30)

    assert mail.html is not None
    assert "yok sayın" in mail.body and "yok sayın" in mail.html
    assert "30 dakika" in mail.html


@pytest.mark.parametrize(
    "name",
    ["<script>alert(1)</script>", '"><img src=x onerror=alert(1)>', "Ayşe & <b>Ali</b>"],
)
def test_user_supplied_name_cannot_inject_html(name: str) -> None:
    mail = build_invite_mail(to="a@x.com", full_name=name, link=LINK, ttl_hours=48)

    assert mail.html is not None
    assert "<script" not in mail.html and "<img" not in mail.html and "<b>" not in mail.html
    assert "&lt;" in mail.html or "&amp;" in mail.html
    assert name in mail.body  # düz metinde olduğu gibi (HTML değil)


def test_link_must_be_http_or_https() -> None:
    content = MailContent(
        preheader="x", greeting="Merhaba", intro="Aç", action_label="Aç",
        action_url="javascript:alert(1)",
    )  # fmt: skip
    with pytest.raises(ValueError):
        render_html(content)
    with pytest.raises(ValueError):
        render_text(content)


def test_link_attribute_is_escaped() -> None:
    content = MailContent(
        preheader="x", greeting="Merhaba", intro="Aç", action_label="Aç",
        action_url='https://x.example/?a="><script>',
    )  # fmt: skip
    html = render_html(content)
    assert '"><script>' not in html and "&quot;&gt;&lt;script&gt;" in html


def test_html_has_no_external_resources_or_scripts() -> None:
    mail = build_login_code_mail(to="a@x.com", code="123456", ttl_minutes=10)

    assert mail.html is not None
    assert not re.search(r"<(script|img|link|iframe)\b", mail.html, re.IGNORECASE)
    assert "url(" not in mail.html  # arka plan görseli/izleme yok


def test_html_is_a_complete_document_with_language_and_viewport() -> None:
    mail = build_login_code_mail(to="a@x.com", code="123456", ttl_minutes=10)

    assert mail.html is not None
    assert mail.html.startswith("<!doctype html>")
    assert '<html lang="tr">' in mail.html and "viewport" in mail.html


def test_code_never_appears_in_repr() -> None:
    mail = build_login_code_mail(to="a@x.com", code="042917", ttl_minutes=10)
    assert "042917" not in repr(mail)


# ------------------------------------------------------------------ marka: logo, renk, karanlık mod

LOGO = "https://konvoy.example/brand/logo-email.png"
CONTENT = MailContent(preheader="x", greeting="Merhaba", intro="Selam")


def test_without_a_logo_the_header_is_the_text_wordmark() -> None:
    html = render_html(CONTENT)
    assert "<img" not in html and "KONVOY" in html


def test_a_configured_logo_is_shown_with_the_brand_name_as_alt_text() -> None:
    html = render_html(CONTENT, Brand(logo_url=LOGO))
    assert f'<img src="{LOGO}" alt="Konvoy"' in html  # resim engellenirse ad görünür
    assert "KONVOY" not in html  # logo varken metin başlığı yok
    assert html.count("<img") == 1  # tek harici resim: logo


@pytest.mark.parametrize("bad", ["http://x.example/logo.png", "javascript:alert(1)", "//x/l.png"])
def test_logo_must_be_https(bad: str) -> None:
    with pytest.raises(ValueError, match="https"):
        render_html(CONTENT, Brand(logo_url=bad))


def test_brand_name_and_logo_url_are_escaped() -> None:
    html = render_html(CONTENT, Brand(name='<b>"X"</b>', logo_url=LOGO + '?a="><script>'))
    assert "<b>" not in html and "<script>" not in html
    assert "&lt;b&gt;" in html


def test_brand_colors_come_from_one_place() -> None:
    html = render_html(CONTENT, Brand(color_accent="#ff0000", color_brand="#00aa00"))
    assert "#ff0000" in html and "#00aa00" in html
    assert "#2563eb" not in html  # varsayılan vurgu rengi kalmadı


def test_default_is_always_light_even_for_dark_mode_viewers() -> None:
    html = render_html(MailContent(preheader="x", greeting="M", intro="S", code="123456"))
    assert "prefers-color-scheme" not in html  # karanlık stil yok
    assert 'name="color-scheme" content="light"' in html
    assert "color-scheme: light" in html
    assert "@media only screen and (max-width:620px)" in html  # telefon uyumu durur
    # Satır içi stil (her istemcide geçerli) açık renkleri taşır.
    assert 'style="margin:0;padding:0;background:#f3f4f6;"' in html
    assert "font-size:34px" in html


def test_dark_mode_can_be_switched_on_explicitly() -> None:
    html = render_html(CONTENT, Brand(follow_dark_mode=True))
    assert "@media (prefers-color-scheme: dark)" in html
    assert 'name="color-scheme" content="light dark"' in html
    assert "@media only screen and (max-width:620px)" in html


def test_brand_from_settings_only_sets_a_logo_when_configured() -> None:
    class Cfg:
        mail_logo_url = ""

    assert brand_from(Cfg()).logo_url is None  # type: ignore[arg-type]
    Cfg.mail_logo_url = LOGO
    mail = build_login_code_mail(
        to="a@x.com",
        code="123456",
        ttl_minutes=10,
        brand=brand_from(Cfg()),  # type: ignore[arg-type]
    )
    assert mail.html is not None and LOGO in mail.html
    assert LOGO not in mail.body  # düz metinde logo yok
