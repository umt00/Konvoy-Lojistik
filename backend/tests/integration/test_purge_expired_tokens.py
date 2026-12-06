"""Eski giriş kodu ve bağlantı anahtarı temizliği (KVKK saklama süresi): gerçek SQL Server.

* Yalnız işi bitmiş kayıtlar silinir: süresi dolmuş kodlar, kullanılmış/iptal edilmiş bağlantılar,
  süresi dolmuş parola sıfırlama bağlantıları.
* Kabul edilmemiş DAVET süresi dolsa da kalır: kullanıcının "davet edildi" durumunu o belirler.
* --dry-run hiçbir şey silmez; tüm şirketlerde çalışır (RLS sistem kapsamı).
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.repositories.user_repository import UserRepository
from scripts import purge_expired_tokens
from tests.integration.conftest import Account

NOW = datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


def add_code(
    engine: Engine, a: Account, *, expires: datetime, consumed: datetime | None = None
) -> int:
    with engine.begin() as c:
        return int(
            c.execute(
                text(
                    "INSERT INTO login_codes (tenant_id, user_id, code_hash, expires_at, "
                    "consumed_at, created_at) OUTPUT inserted.id VALUES (:t, :u, :h, :e, :c, :cr)"
                ),
                {
                    "t": a.tenant_id,
                    "u": a.user_id,
                    "h": secrets.token_hex(32),
                    "e": expires,
                    "c": consumed,
                    "cr": expires - timedelta(minutes=10),
                },
            ).scalar_one()
        )


def add_token(
    engine: Engine,
    a: Account,
    purpose: str,
    *,
    expires: datetime,
    consumed: datetime | None = None,
) -> int:
    with engine.begin() as c:
        return int(
            c.execute(
                text(
                    "INSERT INTO account_tokens (tenant_id, user_id, purpose, token_hash, "
                    "expires_at, consumed_at, created_at) OUTPUT inserted.id "
                    "VALUES (:t, :u, :p, :h, :e, :c, :cr)"
                ),
                {
                    "t": a.tenant_id,
                    "u": a.user_id,
                    "p": purpose,
                    "h": secrets.token_hex(32),
                    "e": expires,
                    "c": consumed,
                    "cr": expires - timedelta(days=1),
                },
            ).scalar_one()
        )


def existing(engine: Engine, table: str, ids: list[int]) -> set[int]:
    with engine.connect() as c:
        rows = c.execute(text(f"SELECT id FROM {table}")).scalars()
        return set(ids) & {int(r) for r in rows}


@pytest.fixture
def three(create_account: Callable[..., Account]) -> tuple[Account, Account, Account]:
    first = create_account(role="OPERATOR", active=False)
    return (
        first,
        create_account(role="OPERATOR", tenant_id=first.tenant_id),
        create_account(role="OPERATOR", tenant_id=first.tenant_id),
    )


def test_only_finished_records_older_than_the_window_are_deleted(
    engine: Engine, three: tuple[Account, Account, Account], capsys: pytest.CaptureFixture[str]
) -> None:
    u1, u2, u3 = three
    codes = {
        "old_unused": add_code(engine, u1, expires=ago(40)),
        "recent": add_code(engine, u2, expires=ago(10), consumed=ago(10)),
        "old_used": add_code(engine, u3, expires=ago(40), consumed=ago(40)),
    }
    tokens = {
        "pending_invite_expired": add_token(engine, u1, "INVITE", expires=ago(40)),
        "reset_used_old": add_token(
            engine, u1, "PASSWORD_RESET", expires=ago(40), consumed=ago(40)
        ),
        "reset_expired_old": add_token(engine, u2, "PASSWORD_RESET", expires=ago(40)),
        "invite_used_recent": add_token(engine, u2, "INVITE", expires=ago(5), consumed=ago(5)),
        "invite_used_old": add_token(engine, u3, "INVITE", expires=ago(40), consumed=ago(40)),
        "reset_valid": add_token(engine, u3, "PASSWORD_RESET", expires=NOW + timedelta(hours=1)),
    }

    # --dry-run: sayar, hiçbir şey silmez.
    assert purge_expired_tokens.main(["--dry-run"], now=NOW) == 0
    assert "silinecek" in capsys.readouterr().out
    assert existing(engine, "login_codes", list(codes.values())) == set(codes.values())
    assert existing(engine, "account_tokens", list(tokens.values())) == set(tokens.values())

    assert purge_expired_tokens.main([], now=NOW) == 0
    assert "silindi" in capsys.readouterr().out
    assert existing(engine, "login_codes", list(codes.values())) == {codes["recent"]}
    assert existing(engine, "account_tokens", list(tokens.values())) == {
        tokens["pending_invite_expired"],
        tokens["invite_used_recent"],
        tokens["reset_valid"],
    }

    # Kullanıcının "davet edildi" durumu değişmedi (süresi dolmuş ama kabul edilmemiş davet).
    with Session(engine) as session, session.begin():
        assert UserRepository(session, u1.tenant_id).has_pending_invite(u1.user_id) is True


def test_window_and_arguments_are_validated() -> None:
    for argv in (["--days", "0"], ["--days", "-3"], ["--days", "99999"]):
        with pytest.raises(SystemExit):
            purge_expired_tokens.main(argv, now=NOW)
