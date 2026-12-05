"""Gerçek istemci IP'sinin bulunması (DOS-03).

Ters vekilin (Caddy) arkasında TCP bağlantısı vekilden gelir; istemcinin adresini vekil
`X-Forwarded-For` başlığına yazar. Bu başlığı istemci de yazabilir, bu yüzden kural:

  1. Doğrudan bağlanan adres GÜVENİLİR bir vekil DEĞİLSE başlık hiç okunmaz; istemci odur.
  2. Güvenilirse başlık SAĞDAN SOLA okunur (her vekil kendi gördüğünü sona ekler) ve güvenilir
     olmayan ilk adres istemcidir. Soldaki değerler istemcinin uydurmuş olabileceği kısımdır;
     oraya hiç bakılmaz.

Yalnızca adres biçimi kabul edilir. Güvenilir bir vekil bozuk değer yazdıysa (yanlış ayar) o
vekilin kendi adresi kullanılır: bozuk metin denetim kaydına ya da sınır anahtarına girmez.
"""

from __future__ import annotations

from collections.abc import Iterable
from ipaddress import IPv4Address, IPv6Address, ip_address

from app.core.config import IPNetwork

# Başlıkta bakılacak en fazla adım. Gerçek zincir 1-3 vekildir; sınır, şişirilmiş başlıkla
# işlemci harcatmayı önler. Sınır aşılırsa ulaşılan son güvenilir adres kullanılır.
MAX_FORWARDED_HOPS = 16


def _parse(value: str) -> IPv4Address | IPv6Address | None:
    try:
        parsed = ip_address(value.strip())
    except ValueError:
        return None
    # "::ffff:1.2.3.4" aynı IPv4 istemcisidir; farklı anahtar sayılırsa sınır iki kez sayar.
    if isinstance(parsed, IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _is_trusted(address: IPv4Address | IPv6Address, trusted: Iterable[IPNetwork]) -> bool:
    return any(address in network for network in trusted)


def resolve_client_ip(
    peer: str | None,
    forwarded_for: Iterable[str],
    trusted: tuple[IPNetwork, ...],
) -> str | None:
    """Doğrudan bağlanan adres (`peer`) ve `X-Forwarded-For` değerlerinden istemci IP'si."""
    if peer is None:
        return None
    current = _parse(peer)
    if current is None or not trusted or not _is_trusted(current, trusted):
        return str(current) if current is not None else peer

    hops = [hop for value in forwarded_for for hop in value.split(",")]
    for raw in list(reversed(hops))[:MAX_FORWARDED_HOPS]:
        hop = _parse(raw)
        if hop is None:
            break  # güvenilir vekil bozuk değer yazdı: bildiğimiz son adresle yetin
        current = hop
        if not _is_trusted(hop, trusted):
            return str(hop)
    # Başlık yok/bozuk/çok uzun ya da zincirin tamamı güvenilir: bilinen son adres.
    return str(current)
