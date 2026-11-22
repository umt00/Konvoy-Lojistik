# ruff: noqa: E501  (HTML satırları e-posta istemcileri için satır içi stille uzundur)
"""E-posta şablonları: aynı içerikten hem düz metin hem HTML üretir.

Neden tek içerik, iki çıktı? Düz metin (eski istemciler, testler, HTML kapalı okuyucular) ve
HTML'in söylediği şey AYNI olmalı; ikisini ayrı yazınca biri unutulur. Bir `MailContent`
doldurulur, ikisi de ondan üretilir.

MARKA (logo + renkler) TEK YERDE: `Brand`. Logo gelince yapılacak tek şey `.env` içine
`MAIL_LOGO_URL=https://.../logo.png` yazmak; renkler değişecekse `Brand` varsayılanları değişir.
Logo yoksa (varsayılan) başlıkta metin yazılır.

Görünüm: varsayılan HER ZAMAN açık (beyaz) temadır; karanlık mod `Brand.follow_dark_mode` ile açılır.

Güvenlik:
  * HTML'e giren HER değişken `html.escape` ile kaçırılır (ör. davet edilen kişinin adı
    kullanıcı girdisidir: `<script>` yazılırsa metin olarak görünür, çalışmaz).
  * Bağlantılar yalnızca http(s) olabilir (`javascript:` gibi şemalar reddedilir).
  * İzleme pikseli YOKTUR. Tek harici resim, isteğe bağlı marka logosudur ve yalnızca `https`
    olabilir (ayar doğrulaması). Logo bizim sunucumuzdan yüklenir: e-postanın açıldığı sunucu
    kaydında görünebilir; istemiyorsanız `MAIL_LOGO_URL` boş bırakılır (metin başlığı).
  * Kod ve bağlantı log'a yazılmaz (bkz. mail.py).

E-posta istemcileri modern CSS'i desteklemez: yerleşim tablo + satır içi stildir (her istemcide
çalışır). Üstüne `<style>` bloğu YALNIZCA iyileştirme ekler (telefonda boşluk, karanlık mod);
desteklemeyen istemci satır içi stile döner ve yine okunur kalır.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape

BRAND = "Konvoy"
TAGLINE = "Nakliye ofisi yönetimi"


@dataclass(frozen=True, slots=True)
class Brand:
    """Marka kimliği. Logo gelince yalnızca `logo_url` (ve gerekirse renkler) değişir."""

    name: str = BRAND
    tagline: str = TAGLINE
    logo_url: str | None = None  # https adresi; yoksa metin başlığı
    logo_width: int = 150  # piksel (yükseklik oranla)
    # Açık tema renkleri.
    color_brand: str = "#1f3a5f"  # başlık, kod rakamları
    color_accent: str = "#2563eb"  # düğme, bağlantı
    color_text: str = "#1f2937"
    color_muted: str = "#6b7280"
    color_background: str = "#f3f4f6"
    color_card: str = "#ffffff"
    color_code_box: str = "#eef2ff"
    color_line: str = "#e5e7eb"
    # Karanlık mod: varsayılan KAPALI (e-posta her zaman açık/beyaz görünür). Açılırsa (`True`)
    # cihazı/istemcisi karanlık moddaki alıcıda aşağıdaki renkler kullanılır.
    follow_dark_mode: bool = False
    dark_background: str = "#0f172a"
    dark_card: str = "#1e293b"
    dark_text: str = "#e5e7eb"
    dark_muted: str = "#94a3b8"
    dark_code_box: str = "#0f172a"
    dark_brand: str = "#93c5fd"
    dark_line: str = "#334155"


DEFAULT_BRAND = Brand()
FONT = "-apple-system,'Segoe UI',Roboto,Arial,sans-serif"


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


def render_text(content: MailContent, brand: Brand = DEFAULT_BRAND) -> str:
    """Düz metin sürümü."""
    parts = [content.greeting, content.intro]
    if content.code is not None:
        parts.append(f"    {content.code}")
    if content.action_url is not None:
        parts.append(f"    {_check_url(content.action_url)}")
    parts.extend(content.details)
    if content.notice:
        parts.append(content.notice)
    parts.append(brand.name)
    return "\n\n".join(parts)


def _paragraph(text: str, brand: Brand, *, muted: bool = False) -> str:
    color = brand.color_muted if muted else brand.color_text
    css = "muted" if muted else "txt"
    size = 14 if muted else 16
    return (
        f'<p class="{css}" style="margin:0 0 16px 0;font-size:{size}px;line-height:1.55;'
        f'color:{color};">{escape(text)}</p>'
    )


def _header(brand: Brand) -> str:
    """Logo varsa resim (alt metni marka adı: resim engellenirse de ad görünür), yoksa metin."""
    name = escape(brand.name)
    if brand.logo_url:
        if not brand.logo_url.startswith("https://"):
            raise ValueError("Logo adresi https olmalı.")
        return (
            f'<img src="{escape(brand.logo_url, quote=True)}" alt="{name}" '
            f'width="{brand.logo_width}" style="display:block;border:0;outline:none;'
            f"text-decoration:none;height:auto;max-width:{brand.logo_width}px;"
            f'font-size:22px;font-weight:800;color:{brand.color_brand};">'
        )
    return (
        f'<span class="brand" style="font-size:22px;font-weight:800;letter-spacing:3px;'
        f'color:{brand.color_brand};">{name.upper()}</span>'
    )


def _styles(brand: Brand) -> str:
    """İyileştirme: telefon (+ isteğe bağlı karanlık mod). Desteklemeyen istemci satır içi stile döner."""
    mobile = """@media only screen and (max-width:620px) {
  .wrap { padding:16px 8px !important; }
  .card { padding:24px 18px !important; border-radius:12px !important; }
  .code { font-size:28px !important; letter-spacing:6px !important; }
}"""
    if not brand.follow_dark_mode:
        return f"<style>\n:root {{ color-scheme: light; }}\n{mobile}\n</style>"
    return f"""<style>
{mobile}
@media (prefers-color-scheme: dark) {{
  .bg {{ background:{brand.dark_background} !important; }}
  .card {{ background:{brand.dark_card} !important; }}
  .txt {{ color:{brand.dark_text} !important; }}
  .muted {{ color:{brand.dark_muted} !important; }}
  .brand, .code {{ color:{brand.dark_brand} !important; }}
  .codebox {{ background:{brand.dark_code_box} !important; }}
  .line {{ border-color:{brand.dark_line} !important; }}
}}
</style>"""


def render_html(content: MailContent, brand: Brand = DEFAULT_BRAND) -> str:
    """HTML sürümü: tablo yerleşimi, satır içi stil, 600 px, telefon ve karanlık mod iyileştirmesi."""
    blocks = [_paragraph(content.greeting, brand), _paragraph(content.intro, brand)]
    if content.code is not None:
        blocks.append(
            f'<div class="codebox" style="margin:8px 0 24px 0;padding:18px 12px;'
            f'background:{brand.color_code_box};border-radius:10px;text-align:center;">'
            '<span class="code" style="font-family:\'SFMono-Regular\',Menlo,Consolas,monospace;'
            f'font-size:34px;font-weight:700;letter-spacing:10px;color:{brand.color_brand};">'
            f"{escape(content.code)}</span></div>"
        )
    if content.action_url is not None and content.action_label is not None:
        url = escape(_check_url(content.action_url), quote=True)
        blocks.append(
            '<table role="presentation" cellspacing="0" cellpadding="0" style="margin:8px 0 20px 0;">'
            f'<tr><td style="border-radius:8px;background:{brand.color_accent};">'
            f'<a href="{url}" style="display:inline-block;padding:14px 28px;font-size:16px;'
            f'font-weight:600;color:#ffffff;text-decoration:none;border-radius:8px;">'
            f"{escape(content.action_label)}</a></td></tr></table>"
            f'<p class="muted" style="margin:0 0 20px 0;font-size:13px;line-height:1.5;'
            f'color:{brand.color_muted};">'
            "Düğme çalışmazsa bu bağlantıyı tarayıcınıza yapıştırın:<br>"
            f'<span style="word-break:break-all;color:{brand.color_accent};">{escape(url)}</span></p>'
        )
    blocks.extend(_paragraph(detail, brand) for detail in content.details)
    if content.notice:
        blocks.append(
            f'<p class="muted line" style="margin:8px 0 0 0;padding-top:16px;'
            f"border-top:1px solid {brand.color_line};font-size:13px;line-height:1.5;"
            f'color:{brand.color_muted};">{escape(content.notice)}</p>'
        )
    body = "\n".join(blocks)
    preheader = escape(content.preheader)
    name = escape(brand.name)
    tagline = escape(brand.tagline)
    scheme = "light dark" if brand.follow_dark_mode else "light"
    return f"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="{scheme}">
<meta name="supported-color-schemes" content="{scheme}">
<title>{name}</title>
{_styles(brand)}
</head>
<body class="bg" style="margin:0;padding:0;background:{brand.color_background};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">{preheader}</div>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" class="bg" style="background:{brand.color_background};">
<tr><td align="center" class="wrap" style="padding:32px 12px;">
<table role="presentation" width="600" cellspacing="0" cellpadding="0" style="width:100%;max-width:600px;">
<tr><td style="padding:0 4px 18px 4px;font-family:{FONT};">
{_header(brand)}
</td></tr>
<tr><td class="card" style="background:{brand.color_card};border-radius:14px;border-top:4px solid {brand.color_accent};padding:32px 30px;font-family:{FONT};">
{body}
</td></tr>
<tr><td class="muted" style="padding:18px 8px 0 8px;font-family:{FONT};font-size:12px;line-height:1.6;color:{brand.color_muted};text-align:center;">
{name} · {tagline}<br>
Bu e-posta otomatik gönderildi, lütfen yanıtlamayın.
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""
