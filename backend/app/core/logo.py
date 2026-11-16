"""Tenant logosu doğrulaması (PNG / JPEG / SVG, en çok 512 KB).

Logo KULLANICIDAN gelir ve tarayıcıya GERİ servis edilir; bu yüzden güvenilmez veri sayılır.
Yeni bağımlılık eklemeden (Pillow/defusedxml yok) şu saldırılar kapatılır:

  * İçerik/başlık uyuşmazlığı: `image/png` denilip başka dosya gönderilmesi (magic-byte).
  * Görüntü bombası: küçük dosyada devasa piksel boyutu (PNG IHDR, JPEG SOF boyutları okunur).
  * SVG'de script: `<script>`, `on*=` olay işleyicileri, `javascript:` bağlantıları,
    `<foreignObject>`, SMIL animasyonlarıyla (`<animate>`/`<set>`) bağlantı değiştirme.
  * SVG'de harici kaynak / veri sızdırma: `href` yalnızca `#parça` ya da gömülü
    `data:image/png|jpeg` olabilir; CSS `url(...)` ve `@import` harici adres içeremez.
  * XXE / "billion laughs": `<!DOCTYPE` ve `<!ENTITY` AYRIŞTIRMADAN ÖNCE reddedilir.

Bunlar tek başına yetmez; uç nokta dosyayı ayrıca `Content-Security-Policy: sandbox` ve
`nosniff` başlıklarıyla döndürür (savunma derinliği). Burada tam bir görüntü çözümlemesi YAPILMAZ:
dosyanın tarayıcıda gerçekten çizilip çizilmediğini değil, yalnızca zararlı olmadığını doğrular.
"""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
from typing import Final

# DB kısıtı CK_tenants_logo (013) ile AYNI sınır: DATALENGTH(logo_data) <= 524288
MAX_LOGO_BYTES: Final = 524_288
ALLOWED_CONTENT_TYPES: Final = frozenset({"image/png", "image/jpeg", "image/svg+xml"})

MAX_SIDE_PX: Final = 4000
MAX_AREA_PX: Final = 10_000_000
MAX_SVG_ELEMENTS: Final = 5000
MAX_SVG_DEPTH: Final = 50

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SVG_NS = "http://www.w3.org/2000/svg"

# Yürütme / dış kaynak / animasyonla bağlantı değiştirme yolları: hiçbir koşulda izin verilmez.
_FORBIDDEN_TAGS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "object",
        "embed",
        "audio",
        "video",
        "canvas",
        "link",
        "meta",
        "base",
        "animate",
        "animatemotion",
        "animatetransform",
        "set",
        "handler",
        "listener",
    }
)
_SAFE_HREF = re.compile(r"^(#.*|data:image/(png|jpeg);base64,[A-Za-z0-9+/=\s]*)$", re.IGNORECASE)
_CSS_DANGER = re.compile(
    r"@import|javascript:|expression\s*\(|behaviou?r\s*:|-moz-binding", re.IGNORECASE
)
_CSS_URL = re.compile(r"url\s*\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE | re.DOTALL)
_DOCTYPE_OR_ENTITY = re.compile(r"<!\s*(DOCTYPE|ENTITY)|<\?xml-stylesheet", re.IGNORECASE)


class LogoError(ValueError):
    """Logo kabul edilmedi. Mesaj kullanıcıya gösterilebilir (Türkçe)."""


def normalize_content_type(header_value: str | None) -> str:
    """`image/PNG; charset=x` -> `image/png`. Boş/desteklenmeyen tür `LogoError`."""
    media = (header_value or "").split(";", 1)[0].strip().lower()
    if media not in ALLOWED_CONTENT_TYPES:
        raise LogoError(
            "Logo PNG, JPEG ya da SVG olmalı (Content-Type: image/png, image/jpeg, image/svg+xml)."
        )
    return media


def validate_logo(content_type: str, data: bytes) -> None:
    """Logo baytlarını doğrular; sorun varsa `LogoError`. `content_type` normalize olmalı."""
    if not data:
        raise LogoError("Logo dosyası boş.")
    if len(data) > MAX_LOGO_BYTES:
        raise LogoError("Logo en çok 512 KB olabilir.")
    if content_type == "image/png":
        _check_png(data)
    elif content_type == "image/jpeg":
        _check_jpeg(data)
    elif content_type == "image/svg+xml":
        _check_svg(data)
    else:  # normalize_content_type sonrası buraya gelinmemeli
        raise LogoError("Desteklenmeyen logo türü.")


def _check_dimensions(width: int, height: int) -> None:
    if width < 1 or height < 1:
        raise LogoError("Logo boyutu geçersiz.")
    if width > MAX_SIDE_PX or height > MAX_SIDE_PX or width * height > MAX_AREA_PX:
        raise LogoError(f"Logo en çok {MAX_SIDE_PX}x{MAX_SIDE_PX} piksel olabilir.")


def _check_png(data: bytes) -> None:
    if not data.startswith(_PNG_SIGNATURE):
        raise LogoError("Dosya PNG değil (içerik, belirtilen türle uyuşmuyor).")
    # İlk parça IHDR olmalı: 8 imza + 4 uzunluk + 4 'IHDR' + 4 genişlik + 4 yükseklik
    if len(data) < 24 or data[12:16] != b"IHDR":
        raise LogoError("PNG başlığı bozuk.")
    width, height = struct.unpack(">II", data[16:24])
    _check_dimensions(width, height)


_JPEG_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}  # DHT, JPG, DAC SOF değildir


def _check_jpeg(data: bytes) -> None:
    if not data.startswith(b"\xff\xd8\xff"):
        raise LogoError("Dosya JPEG değil (içerik, belirtilen türle uyuşmuyor).")
    position = 2
    size = len(data)
    while position + 4 <= size:
        if data[position] != 0xFF:
            raise LogoError("JPEG yapısı bozuk.")
        marker = data[position + 1]
        if marker == 0xFF:  # dolgu baytı
            position += 1
            continue
        if marker in _JPEG_SOF:
            if position + 9 > size:
                raise LogoError("JPEG başlığı eksik.")
            height, width = struct.unpack(">HH", data[position + 5 : position + 9])
            _check_dimensions(width, height)
            return
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:  # uzunluksuz işaretler
            position += 2
            continue
        if marker == 0xDA or marker == 0xD9:  # veri başladı / bitti: SOF bulunamadı
            break
        (length,) = struct.unpack(">H", data[position + 2 : position + 4])
        if length < 2:
            raise LogoError("JPEG yapısı bozuk.")
        position += 2 + length
    raise LogoError("JPEG boyut bilgisi bulunamadı (dosya bozuk olabilir).")


def _local(name: str) -> str:
    """'{ns}etiket' -> 'etiket' (küçük harf)."""
    return name.rsplit("}", 1)[-1].lower()


def _check_css(text: str) -> None:
    if _CSS_DANGER.search(text):
        raise LogoError("SVG içinde güvensiz CSS var.")
    for match in _CSS_URL.finditer(text):
        target = match.group(2).strip()
        if not (target.startswith("#") or _SAFE_HREF.match(target)):
            raise LogoError("SVG harici kaynağa başvuruyor (yalnızca gömülü içerik kabul edilir).")


def _check_svg(data: bytes) -> None:
    if b"\x00" in data:
        raise LogoError("SVG geçerli bir metin dosyası değil.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LogoError("SVG UTF-8 olmalı.") from exc

    # AYRIŞTIRMADAN ÖNCE: varlık tanımları XXE ve "billion laughs" yolunu açar.
    if _DOCTYPE_OR_ENTITY.search(text):
        raise LogoError("SVG içinde DOCTYPE/ENTITY ya da stil sayfası bildirimi olamaz.")

    try:
        root = ET.fromstring(text)  # DOCTYPE/ENTITY yukarıda reddedildi
    except ET.ParseError as exc:
        raise LogoError("SVG geçerli bir XML değil.") from exc

    if _local(root.tag) != "svg" or (
        root.tag.startswith("{") and not root.tag.startswith("{" + _SVG_NS + "}")
    ):
        raise LogoError("Kök eleman SVG değil.")

    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        count += 1
        if count > MAX_SVG_ELEMENTS or depth > MAX_SVG_DEPTH:
            raise LogoError("SVG çok karmaşık (eleman sayısı ya da iç içelik sınırı aşıldı).")
        tag = _local(element.tag)
        if tag in _FORBIDDEN_TAGS:
            raise LogoError(f"SVG içinde izin verilmeyen eleman var: <{tag}>.")
        if tag == "style" and element.text:
            _check_css(element.text)
        for raw_name, value in element.attrib.items():
            name = _local(raw_name)
            if name.startswith("on"):
                raise LogoError("SVG içinde olay işleyicisi (on*) olamaz.")
            if name == "href" and not _SAFE_HREF.match(value.strip()):
                raise LogoError(
                    "SVG bağlantısı yalnızca iç parçaya (#) ya da gömülü görüntüye gidebilir."
                )
            if name == "style" or "url(" in value.lower():
                _check_css(
                    value
                )  # style="..." ve fill="url(...)", filter="url(...)" gibi öznitelikler
            if name in {"src", "base"} or "javascript:" in value.lower():
                raise LogoError("SVG içinde güvensiz öznitelik var.")
        stack.extend((child, depth + 1) for child in element)
