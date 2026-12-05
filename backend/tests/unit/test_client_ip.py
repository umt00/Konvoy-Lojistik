"""core/client_ip.py birim testleri: gerçek istemci IP'si ve sahte başlığa karşı koruma (DOS-03)."""

from __future__ import annotations

from ipaddress import ip_network

import pytest

from app.core.client_ip import MAX_FORWARDED_HOPS, resolve_client_ip

CADDY = "172.29.53.10"
TRUSTED = (ip_network(CADDY), ip_network("10.9.0.0/16"))


def test_without_trusted_proxies_header_is_ignored() -> None:
    assert resolve_client_ip("203.0.113.7", ["1.2.3.4"], ()) == "203.0.113.7"


def test_header_from_untrusted_peer_is_ignored() -> None:
    # İstemci API'ye doğrudan bağlanıp başlık uyduruyor: başlığa bakılmaz.
    assert resolve_client_ip("203.0.113.7", ["1.2.3.4"], TRUSTED) == "203.0.113.7"


def test_trusted_proxy_reveals_real_client() -> None:
    assert resolve_client_ip(CADDY, ["198.51.100.20"], TRUSTED) == "198.51.100.20"


def test_spoofed_left_part_is_never_used() -> None:
    # İstemci "1.2.3.4" yazdı, vekil gerçek adresi SONA ekledi: sağdan ilk güvenilmeyen alınır.
    assert resolve_client_ip(CADDY, ["1.2.3.4, 198.51.100.20"], TRUSTED) == "198.51.100.20"


def test_chain_of_trusted_proxies_is_skipped() -> None:
    header = ["1.2.3.4, 198.51.100.20, 10.9.4.4"]  # en sağdaki iç vekil (güvenilir ağ)
    assert resolve_client_ip(CADDY, header, TRUSTED) == "198.51.100.20"


def test_repeated_headers_are_joined_in_order() -> None:
    assert resolve_client_ip(CADDY, ["1.2.3.4", "198.51.100.20"], TRUSTED) == "198.51.100.20"


def test_missing_header_falls_back_to_peer() -> None:
    assert resolve_client_ip(CADDY, [], TRUSTED) == CADDY


@pytest.mark.parametrize(
    "header", ["", "evil\r\nX-Injected: 1", "not-an-ip", "198.51.100.20:4444", "1.2.3.4, <script>"]
)
def test_garbage_written_after_trusted_hop_is_never_returned(header: str) -> None:
    # Bozuk değer kayda/anahtara girmez: bilinen son güvenilir adres kullanılır.
    assert resolve_client_ip(CADDY, [header], TRUSTED) == CADDY


def test_garbage_left_of_real_client_does_not_matter() -> None:
    assert resolve_client_ip(CADDY, ["<script>, 198.51.100.20"], TRUSTED) == "198.51.100.20"


def test_all_trusted_chain_returns_leftmost_seen() -> None:
    assert resolve_client_ip(CADDY, ["10.9.1.1, 10.9.2.2"], TRUSTED) == "10.9.1.1"


def test_hop_limit_bounds_the_walk() -> None:
    inner = ", ".join(f"10.9.0.{i}" for i in range(1, MAX_FORWARDED_HOPS + 5))
    header = [f"198.51.100.20, {inner}"]
    # Sınır içinde güvenilmeyen adres bulunmadı: başlığın derinine inilmez.
    assert resolve_client_ip(CADDY, header, TRUSTED) != "198.51.100.20"
    short = ", ".join(f"10.9.0.{i}" for i in range(1, MAX_FORWARDED_HOPS))
    assert resolve_client_ip(CADDY, [f"198.51.100.20, {short}"], TRUSTED) == "198.51.100.20"


def test_ipv4_mapped_ipv6_is_normalized() -> None:
    assert resolve_client_ip("::ffff:172.29.53.10", ["::ffff:198.51.100.20"], TRUSTED) == (
        "198.51.100.20"
    )


def test_ipv6_client_through_trusted_proxy() -> None:
    assert resolve_client_ip(CADDY, [" 2001:db8::1 "], TRUSTED) == "2001:db8::1"


def test_non_ip_peer_is_kept_and_not_trusted() -> None:
    # Test istemcisi ya da unix soketi: adres değil, güvenilmez; başlık okunmaz.
    assert resolve_client_ip("testclient", ["1.2.3.4"], TRUSTED) == "testclient"


def test_no_peer_gives_none() -> None:
    assert resolve_client_ip(None, ["1.2.3.4"], TRUSTED) is None
