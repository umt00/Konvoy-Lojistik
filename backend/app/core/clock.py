"""Zaman yardımcıları (ADR-13).

İki ayrı kavram vardır ve karıştırılmaz:
  - ZAMAN DAMGASI (`created_at`, `issued_at`...): `DATETIME2(0)`, UTC, saat dilimsiz saklanır.
  - İŞ TARİHİ (`issue_date`, `invoice_date`, `expense_date`): `DATE`, Europe/Istanbul YEREL tarih.

Gece 23:30'da (İstanbul) düzenlenen bir irsaliye, UTC'de hâlâ aynı gün olabilir ya da değil;
bu yüzden iş tarihi ASLA `datetime.now(UTC).date()` ile üretilmez, `today_istanbul()` kullanılır.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("Europe/Istanbul")


def utc_now_naive() -> datetime:
    """Şimdi (UTC), saat dilimsiz, SANİYE hassasiyetinde (DATETIME2 saat dilimi tutmaz).

    Zaman damgası kolonları `DATETIME2(0)`'dır (saniye). Mikrosaniyeli değer yazılırsa DB onu
    YUVARLAR; yazma yanıtı (`06:05:40.909714`) ile sonraki okuma (`06:05:41`) ayrışır. Bu yüzden
    değer baştan saniyeye KESİLİR: bellekte tuttuğumuz ile DB'ye yazdığımız aynıdır."""
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def today_istanbul(now: datetime | None = None) -> date:
    """Europe/Istanbul yerel takvim günü. `now` verilirse (test) saat dilimli olmalıdır."""
    moment = now if now is not None else datetime.now(UTC)
    if moment.tzinfo is None:
        raise ValueError("today_istanbul: 'now' saat dilimli (tz-aware) olmalı")
    return moment.astimezone(BUSINESS_TZ).date()


def istanbul_day_start_utc(day: date) -> datetime:
    """İstanbul yerel gününün başlangıcı (UTC, saat dilimsiz)."""
    return datetime.combine(day, time.min, tzinfo=BUSINESS_TZ).astimezone(UTC).replace(tzinfo=None)


def istanbul_day_end_utc(day: date) -> datetime:
    """`day` (İstanbul yerel günü) BİTTİĞİ anın UTC karşılığı (hariç sınır), saat dilimsiz.

    "Teslim tarihi <= 10 Kasım" filtresi `delivered_at < istanbul_day_end_utc(10 Kasım)` olarak
    yazılır: `delivered_at` UTC saklanır, gün sınırı ise İstanbul'dadır (ADR-13).
    """
    next_midnight = datetime.combine(day + timedelta(days=1), time.min, tzinfo=BUSINESS_TZ)
    return next_midnight.astimezone(UTC).replace(tzinfo=None)
