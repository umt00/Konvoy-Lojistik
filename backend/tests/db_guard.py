"""Entegrasyon testlerinin YANLIŞ veritabanına karşı çalışmasını engelleyen koruma.

Testler gerçek SQL Server'a yazar (şirket/kullanıcı açar, sonunda siler). Kendi bilgisayarındaki
geliştirme veritabanında bu sorun değildir, ama ORTAK sunucuda ortak verinin yanında koşmamalıdır.
Kural: sunucu bu bilgisayar DEĞİLSE, veritabanı adı `_test` ile bitmek zorundadır.
"""

from __future__ import annotations

from sqlalchemy.engine import make_url

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def unsafe_test_database(url: str) -> str | None:
    """Bağlantı adresi testler için güvensizse nedenini (Türkçe), güvenliyse None döndürür."""
    parsed = make_url(url)
    host = (parsed.host or "").lower()
    database = parsed.database or ""
    if host in LOCAL_HOSTS or database.lower().endswith("_test"):
        return None
    return (
        f"Entegrasyon testleri ortak bir sunucuda ({host}) yalnızca '_test' ile biten bir "
        f"veritabanına karşı çalışır; bulunan: '{database}'. TEST_DATABASE_URL ile ayrı bir test "
        "veritabanı verin (ör. .../ftl_test)."
    )
