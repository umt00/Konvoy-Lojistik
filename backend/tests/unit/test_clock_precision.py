"""`utc_now_naive` saniye hassasiyetindedir: DATETIME2(0) kolonlarıyla birebir uyumlu olmak için."""

from __future__ import annotations

from app.core.clock import utc_now_naive


def test_now_has_no_microseconds_so_it_matches_datetime2_0_storage() -> None:
    for _ in range(200):
        value = utc_now_naive()
        assert value.microsecond == 0 and value.tzinfo is None
