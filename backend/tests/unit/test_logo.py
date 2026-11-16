"""core/logo.py birim testleri: güvenilmez dosya doğrulaması (DB gerekmez).

Her saldırı vektörü AYRI bir testtir; biri gevşetilirse hangisinin bozulduğu adından anlaşılır.
"""

from __future__ import annotations

import pytest

from app.core.logo import (
    MAX_LOGO_BYTES,
    MAX_SIDE_PX,
    LogoError,
    normalize_content_type,
    validate_logo,
)
from tests.image_samples import GOOD_SVG, make_jpeg, make_png


def svg(inner: str, attrs: str = "") -> bytes:
    return f'<svg xmlns="http://www.w3.org/2000/svg" {attrs}>{inner}</svg>'.encode()


# ----------------------------------------------------------------------------- içerik türü


class TestContentType:
    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ("image/png", "image/png"),
            ("IMAGE/PNG", "image/png"),
            ("image/jpeg; charset=binary", "image/jpeg"),
            (" image/svg+xml ", "image/svg+xml"),
        ],
    )
    def test_accepts_and_normalizes(self, header: str, expected: str) -> None:
        assert normalize_content_type(header) == expected

    @pytest.mark.parametrize(
        "header", [None, "", "image/gif", "image/webp", "text/html", "application/pdf", "image/*"]
    )
    def test_rejects_other_types(self, header: str | None) -> None:
        with pytest.raises(LogoError):
            normalize_content_type(header)


# ----------------------------------------------------------------------------- PNG / JPEG


class TestRaster:
    def test_valid_png_and_jpeg(self) -> None:
        validate_logo("image/png", make_png())
        validate_logo("image/jpeg", make_jpeg())

    def test_empty_and_oversized(self) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/png", b"")
        with pytest.raises(LogoError, match="512 KB"):
            validate_logo("image/png", make_png() + b"\x00" * MAX_LOGO_BYTES)

    def test_size_limit_is_exact(self) -> None:
        """DB kısıtı DATALENGTH <= 524288: tam sınırda kabul, 1 bayt fazlada ret."""
        base = make_png()
        validate_logo("image/png", base + b"\x00" * (MAX_LOGO_BYTES - len(base)))
        with pytest.raises(LogoError):
            validate_logo("image/png", base + b"\x00" * (MAX_LOGO_BYTES - len(base) + 1))

    def test_content_type_must_match_magic_bytes(self) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/png", make_jpeg())  # JPEG'i PNG diye göndermek
        with pytest.raises(LogoError):
            validate_logo("image/jpeg", make_png())
        with pytest.raises(LogoError):
            validate_logo("image/png", b"<html><script>alert(1)</script></html>")
        with pytest.raises(LogoError):
            validate_logo("image/jpeg", b"GIF89a" + b"\x00" * 50)

    def test_png_signature_is_checked_independently_of_the_header(self) -> None:
        """İlk 8 bayt bozuk ama IHDR ve boyutlar geçerli: PNG DEĞİL, reddedilmeli."""
        forged = b"NOTAPNG!" + make_png()[8:]
        with pytest.raises(LogoError, match="PNG değil"):
            validate_logo("image/png", forged)

    def test_jpeg_soi_is_checked_independently_of_the_segments(self) -> None:
        """SOI (ff d8 ff) yok ama sonraki bölümler geçerli: JPEG DEĞİL, reddedilmeli."""
        forged = b"XX" + make_jpeg()[2:]
        with pytest.raises(LogoError, match="JPEG değil"):
            validate_logo("image/jpeg", forged)

    def test_png_dimension_bomb_rejected(self) -> None:
        """Küçük dosyada devasa piksel sayısı: tarayıcıyı/belleği şişirir."""
        with pytest.raises(LogoError, match="piksel"):
            validate_logo("image/png", make_png(width=MAX_SIDE_PX + 1, height=10))
        with pytest.raises(LogoError, match="piksel"):
            validate_logo("image/png", make_png(width=3999, height=3999))  # alan sınırı

    def test_jpeg_dimension_bomb_rejected(self) -> None:
        with pytest.raises(LogoError, match="piksel"):
            validate_logo("image/jpeg", make_jpeg(width=60000, height=60000))

    def test_png_at_the_side_limit_is_fine(self) -> None:
        validate_logo("image/png", make_png(width=MAX_SIDE_PX, height=1))

    def test_zero_dimensions_rejected(self) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/png", make_png(width=0, height=10))

    def test_truncated_and_corrupt_headers(self) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 4)
        broken_ihdr = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rXXXX" + b"\x00" * 20
        with pytest.raises(LogoError):
            validate_logo("image/png", broken_ihdr)
        with pytest.raises(LogoError):
            validate_logo("image/jpeg", b"\xff\xd8\xff\xe0\x00\x02")  # SOF yok
        with pytest.raises(LogoError):
            validate_logo("image/jpeg", b"\xff\xd8\xff")  # çok kısa


# ----------------------------------------------------------------------------- SVG


class TestSvgAccepted:
    def test_ordinary_logo_svg(self) -> None:
        validate_logo("image/svg+xml", GOOD_SVG.encode())

    def test_bom_and_xml_declaration_are_fine(self) -> None:
        raw = b"\xef\xbb\xbf" + b'<?xml version="1.0" encoding="UTF-8"?>' + GOOD_SVG.encode()
        validate_logo("image/svg+xml", raw)

    def test_embedded_raster_is_allowed(self) -> None:
        inner = '<image href="data:image/png;base64,iVBORw0KGgo=" width="10" height="10"/>'
        validate_logo("image/svg+xml", svg(inner))

    def test_internal_references_and_safe_css_are_allowed(self) -> None:
        inner = (
            "<defs><style>.a{fill:#c00} .b{fill:url(#g)}</style>"
            '<g id="x"><rect class="a"/></g></defs><use href="#x"/><rect filter="url(#blur)"/>'
        )
        validate_logo("image/svg+xml", svg(inner))


class TestSvgAttacks:
    """Her biri tarayıcıda kod çalıştırır ya da veri sızdırır: HEPSİ reddedilmeli."""

    @pytest.mark.parametrize(
        "payload",
        [
            svg("<script>alert(1)</script>"),
            svg('<script xlink:href="x.js" xmlns:xlink="http://www.w3.org/1999/xlink"/>'),
            svg("<SCRIPT>alert(1)</SCRIPT>"),
            svg('<ns:script xmlns:ns="http://www.w3.org/2000/svg">alert(1)</ns:script>'),
        ],
    )
    def test_script_elements(self, payload: bytes) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", payload)

    @pytest.mark.parametrize(
        "attrs",
        ['onload="alert(1)"', 'onclick="x()"', 'ONLOAD="x()"', 'onmouseover="x()"'],
    )
    def test_event_handlers_on_root(self, attrs: str) -> None:
        with pytest.raises(LogoError, match="olay"):
            validate_logo("image/svg+xml", svg("<rect/>", attrs))

    def test_event_handler_on_child(self) -> None:
        with pytest.raises(LogoError, match="olay"):
            validate_logo("image/svg+xml", svg('<rect width="1" onfocus="x()"/>'))

    @pytest.mark.parametrize(
        "inner",
        [
            '<a href="javascript:alert(1)"><rect/></a>',
            '<a xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="javascript:alert(1)"/>',
            '<a href=" javascript:alert(1)"><rect/></a>',
            '<a href="http://evil.example/"><rect/></a>',
            '<image href="https://evil.example/pixel.png"/>',
            '<use href="http://evil.example/x.svg#a"/>',
            '<use href="//evil.example/x.svg#a"/>',
            '<image href="data:text/html;base64,PHNjcmlwdD4="/>',
            '<image href="data:image/svg+xml;base64,PHN2Zy8+"/>',
        ],
    )
    def test_dangerous_or_external_links(self, inner: str) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", svg(inner))

    @pytest.mark.parametrize(
        "inner",
        [
            "<foreignObject><iframe src='x'/></foreignObject>",
            "<foreignobject><body xmlns='http://www.w3.org/1999/xhtml'/></foreignobject>",
            "<iframe/>",
            "<object data='x'/>",
            "<embed src='x'/>",
            "<video/>",
            "<link rel='stylesheet' href='x'/>",
            "<meta http-equiv='refresh' content='0;url=http://evil'/>",
            "<base href='http://evil/'/>",
        ],
    )
    def test_active_content_elements(self, inner: str) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", svg(inner))

    @pytest.mark.parametrize(
        "inner",
        [
            '<a href="#x"><animate attributeName="href" to="javascript:alert(1)"/></a>',
            '<set attributeName="onmouseover" to="alert(1)"/>',
            '<animateTransform attributeName="transform"/>',
            "<animateMotion/>",
        ],
    )
    def test_smil_animation_can_rewrite_links(self, inner: str) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", svg(inner))

    @pytest.mark.parametrize(
        "tag",
        ["animate", "set", "animateTransform", "animateMotion", "ANIMATE"],
    )
    def test_smil_elements_are_rejected_on_their_own(self, tag: str) -> None:
        """Başka bir kuralın (javascript:, on*) YAKALAMAYACAĞI masum görünümlü animasyonlar.

        `<a href="#x"><animate attributeName="href" to="https://evil/"/></a>` bağlantıyı tıklanınca
        dış siteye çevirir; içinde `javascript:` yoktur, yani yalnızca eleman yasağı yakalar.
        """
        inner = f'<a href="#x"><{tag} attributeName="href" to="https://evil.example/"/></a>'
        with pytest.raises(LogoError, match="izin verilmeyen eleman"):
            validate_logo("image/svg+xml", svg(inner))

    @pytest.mark.parametrize(
        "css",
        [
            "@import url(http://evil.example/x.css);",
            "@import 'x.css';",
            "rect{fill:url(http://evil.example/a)}",
            "rect{background:url('//evil.example/a')}",
            "rect{width:expression(alert(1))}",
            "rect{behavior:url(x.htc)}",
            "rect{-moz-binding:url(x)}",
            "a{background:url(javascript:alert(1))}",
        ],
    )
    def test_dangerous_css_in_style_element(self, css: str) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", svg(f"<style>{css}</style><rect/>"))

    @pytest.mark.parametrize(
        "attr",
        [
            'style="fill:url(http://evil.example/a)"',
            'style="background:url(//evil/x)"',
            'fill="url(http://evil.example/a)"',
            'filter="url(https://evil.example/f.svg#x)"',
            'clip-path="url(//evil/c)"',
        ],
    )
    def test_external_urls_in_attributes(self, attr: str) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", svg(f"<rect {attr}/>"))

    @pytest.mark.parametrize(
        "prefix",
        [
            '<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>',
            '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://evil/x.dtd">',
            '<!doctype svg><!entity a "b">',
            '<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>',
            '<?xml-stylesheet href="http://evil.example/x.css"?>',
        ],
    )
    def test_xxe_and_entity_expansion_rejected_before_parsing(self, prefix: str) -> None:
        raw = (prefix + GOOD_SVG).encode()
        with pytest.raises(LogoError, match=r"DOCTYPE|ENTITY"):
            validate_logo("image/svg+xml", raw)

    def test_javascript_scheme_in_any_attribute(self) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", svg('<rect data-x="JaVaScRiPt:alert(1)"/>'))

    def test_src_attribute_rejected(self) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", svg('<rect src="x"/>'))


class TestSvgStructure:
    def test_not_xml(self) -> None:
        with pytest.raises(LogoError, match="XML"):
            validate_logo("image/svg+xml", b"<svg><rect></svg>")

    def test_wrong_root(self) -> None:
        with pytest.raises(LogoError, match="Kök"):
            validate_logo("image/svg+xml", b"<html><body/></html>")
        with pytest.raises(LogoError, match="Kök"):
            validate_logo("image/svg+xml", b'<svg xmlns="http://evil.example/ns"/>')

    def test_html_disguised_as_svg(self) -> None:
        with pytest.raises(LogoError):
            validate_logo("image/svg+xml", b"<!DOCTYPE html><html><script>alert(1)</script></html>")

    def test_null_bytes_and_bad_encoding(self) -> None:
        with pytest.raises(LogoError, match="metin dosyası"):
            validate_logo("image/svg+xml", GOOD_SVG.encode() + b"\x00")
        with pytest.raises(LogoError, match="UTF-8"):
            validate_logo("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"/>\xff\xfe')

    def test_too_many_elements(self) -> None:
        with pytest.raises(LogoError, match="karmaşık"):
            validate_logo("image/svg+xml", svg("<rect/>" * 5001))

    def test_too_deep_nesting(self) -> None:
        deep = "<g>" * 60 + "</g>" * 60
        with pytest.raises(LogoError, match="karmaşık"):
            validate_logo("image/svg+xml", svg(deep))

    def test_exactly_at_depth_limit_is_fine(self) -> None:
        deep = "<g>" * 48 + "</g>" * 48  # kök(1) + 48 = 49 <= 50
        validate_logo("image/svg+xml", svg(deep))
