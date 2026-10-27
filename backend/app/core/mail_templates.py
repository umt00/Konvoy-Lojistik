# ruff: noqa: E501  (HTML satırları e-posta istemcileri için satır içi stille uzundur)
"""E-posta şablonları: aynı içerikten hem düz metin hem HTML üretir.

Neden tek içerik, iki çıktı? Düz metin (eski istemciler, testler, HTML kapalı okuyucular) ve
HTML'in söylediği şey AYNI olmalı; ikisini ayrı yazınca biri unutulur. Bir `MailContent`
doldurulur, ikisi de ondan üretilir.

Güvenlik:
  * HTML'e giren HER değişken `html.escape` ile kaçırılır (ör. davet edilen kişinin adı
    kullanıcı girdisidir: `<script>` yazılırsa metin olarak görünür, çalışmaz).
  * Bağlantılar yalnızca http(s) olabilir (`javascript:` gibi şemalar reddedilir).
  * Harici resim/izleme pikseli YOKTUR: istemciler engeller, ayrıca okuma bilgisi sızdırırdı.
    Marka, metin olarak yazılır.
  * Kod ve bağlantı log'a yazılmaz (bkz. mail.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape

BRAND = "Konvoy"
TAGLINE = "Nakliye ofisi yönetimi"
# Renkler tek yerde. Açık zeminde de koyu modda ters çevrilse de okunur kontrast bırakılır.
COLOR_BRAND = "#1f3a5f"
COLOR_ACCENT = "#2563eb"
COLOR_TEXT = "#1f2937"
COLOR_MUTED = "#6b7280"
COLOR_BACKGROUND = "#f3f4f6"
COLOR_CARD = "#ffffff"
COLOR_CODE_BOX = "#eef2ff"


@dataclass(frozen=True, slots=True)
class MailContent:
    """Bir e-postanın içeriği (biçimden bağımsız)."""

    preheader: str  # gelen kutusu önizlemesinde konunun yanında görünen kısa metin
    greeting: str  # "Merhaba Ayşe,"
    intro: str
    code: str | None = None  # 6 haneli doğrulama kodu
    action_label: str | None = None  # düğme yazısı
    action_url: str | None = None
    details: list[str] = field(default_factory=list)  # süre, tek kullanımlık vb.
    notice: str = ""  # "bu isteği siz yapmadıysanız..." güvenlik notu


def _check_url(url: str) -> str:
    if not url.startswith(("https://", "http://")):
        raise ValueError("E-posta bağlantısı http(s) olmalı.")
    return url


def render_text(content: MailContent) -> str:
    """Düz metin sürümü."""
    parts = [content.greeting, content.intro]
    if content.code is not None:
        parts.append(f"    {content.code}")
    if content.action_url is not None:
        parts.append(f"    {_check_url(content.action_url)}")
    parts.extend(content.details)
    if content.notice:
        parts.append(content.notice)
    parts.append(BRAND)
    return "\n\n".join(parts)


def _paragraph(text: str, *, muted: bool = False) -> str:
    color = COLOR_MUTED if muted else COLOR_TEXT
    size = 14 if muted else 16
    return (
        f'<p style="margin:0 0 16px 0;font-size:{size}px;line-height:1.55;color:{color};">'
        f"{escape(text)}</p>"
    )


def render_html(content: MailContent) -> str:
    """HTML sürümü: tablo yerleşimi, satır içi stil, 600 px (e-posta istemcileri için)."""
    blocks = [_paragraph(content.greeting), _paragraph(content.intro)]
    if content.code is not None:
        blocks.append(
            f'<div style="margin:8px 0 24px 0;padding:18px 12px;background:{COLOR_CODE_BOX};'
            "border-radius:10px;text-align:center;font-family:'SFMono-Regular',Menlo,Consolas,"
            f'monospace;font-size:34px;font-weight:700;letter-spacing:10px;color:{COLOR_BRAND};">'
            f"{escape(content.code)}</div>"
        )
    if content.action_url is not None and content.action_label is not None:
        url = escape(_check_url(content.action_url), quote=True)
        blocks.append(
            '<table role="presentation" cellspacing="0" cellpadding="0" style="margin:8px 0 20px 0;">'
            f'<tr><td style="border-radius:8px;background:{COLOR_ACCENT};">'
            f'<a href="{url}" style="display:inline-block;padding:13px 26px;font-size:16px;'
            f'font-weight:600;color:#ffffff;text-decoration:none;border-radius:8px;">'
            f"{escape(content.action_label)}</a></td></tr></table>"
            f'<p style="margin:0 0 20px 0;font-size:13px;line-height:1.5;color:{COLOR_MUTED};">'
            "Düğme çalışmazsa bu bağlantıyı tarayıcınıza yapıştırın:<br>"
            f'<span style="word-break:break-all;color:{COLOR_ACCENT};">{escape(url)}</span></p>'
        )
    blocks.extend(_paragraph(detail) for detail in content.details)
    if content.notice:
        blocks.append(
            f'<p style="margin:8px 0 0 0;padding-top:16px;border-top:1px solid #e5e7eb;'
            f'font-size:13px;line-height:1.5;color:{COLOR_MUTED};">{escape(content.notice)}</p>'
        )
    body = "\n".join(blocks)
    preheader = escape(content.preheader)
    return f"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{BRAND}</title>
</head>
<body style="margin:0;padding:0;background:{COLOR_BACKGROUND};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">{preheader}</div>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{COLOR_BACKGROUND};">
<tr><td align="center" style="padding:32px 12px;">
<table role="presentation" width="600" cellspacing="0" cellpadding="0" style="width:100%;max-width:600px;">
<tr><td style="padding:0 4px 16px 4px;font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;">
<span style="font-size:22px;font-weight:800;letter-spacing:3px;color:{COLOR_BRAND};">{BRAND.upper()}</span><br>
<span style="font-size:12px;color:{COLOR_MUTED};">{TAGLINE}</span>
</td></tr>
<tr><td style="background:{COLOR_CARD};border-radius:14px;padding:32px 30px;font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;">
{body}
</td></tr>
<tr><td style="padding:18px 8px 0 8px;font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;font-size:12px;line-height:1.5;color:{COLOR_MUTED};text-align:center;">
Bu e-posta {BRAND} tarafından otomatik gönderildi, lütfen yanıtlamayın.
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""
