"""2 adımlı doğrulama (e-posta kodu) entegrasyon testleri.

GERÇEK SQL Server kullanılır; e-posta ise SAHTE göndericiyle yakalanır (gerçek posta gitmez).
Her test kendi şirketini/kullanıcısını açar (conftest.py `create_account`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.deps import get_email_sender
from app.core.config import Settings, get_settings
from app.core.context import Role
from app.core.mail import OutgoingMail
from app.core.security import create_access_token, create_mfa_challenge_token
from app.main import create_app
from tests.integration.conftest import Account

LOGIN = "/api/v1/auth/login"
VERIFY = "/api/v1/auth/mfa/verify"
RESEND = "/api/v1/auth/mfa/resend"
ME = "/api/v1/auth/me"
AccountFactory = Callable[..., Account]
CODE_PATTERN = re.compile(r"\b(\d{6})\b")


class MailBox:
    """E-posta göndericinin yerine geçer: gönderilecek postaları kaydeder."""

    def __init__(self) -> None:
        self.mails: list[OutgoingMail] = []

    def send(self, mail: OutgoingMail) -> None:
        self.mails.append(mail)

    def last_code(self) -> str:
        match = CODE_PATTERN.search(self.mails[-1].body)
        assert match is not None, "postada 6 haneli kod yok"
        return match.group(1)


@pytest.fixture
def mailbox() -> MailBox:
    return MailBox()


@pytest.fixture
def make_client(
    settings: Settings, engine: Engine, mailbox: MailBox
) -> Callable[..., TestClient]:
    """MFA AÇIK uygulama istemcisi üretir; ayarlar `overrides` ile değiştirilebilir."""
    del engine

    def make(**overrides: object) -> TestClient:
        mfa_settings = settings.model_copy(
            update={
                "mfa_enabled": True,
                "smtp_host": "smtp.test.invalid",
                "mail_from": "gonderen@test.invalid",
                **overrides,
            }
        )
        app = create_app(mfa_settings)
        app.dependency_overrides[get_settings] = lambda: mfa_settings
        app.dependency_overrides[get_email_sender] = lambda: mailbox
        return TestClient(app, raise_server_exceptions=False)

    return make


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:  # type: ignore[override]
    return make_client()


def start(client: TestClient, account: Account) -> dict[str, object]:
    """1. adım: parolayı gönderir, doğrulama biletini içeren `data` bölümünü döndürür."""
    response = client.post(LOGIN, json={"email": account.email, "password": account.password})
    assert response.status_code == 200, response.text
    data: dict[str, object] = response.json()["data"]
    return data


def verify(client: TestClient, challenge: object, code: str):  # type: ignore[no-untyped-def]
    return client.post(VERIFY, json={"challenge_token": challenge, "code": code})


def run_sql(engine: Engine, sql: str, **params: object) -> None:
    with engine.begin() as connection:
        connection.execute(text(sql), params)


def scalar(engine: Engine, sql: str, **params: object) -> object:
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------- 1. adım


def test_password_step_returns_challenge_and_sends_code(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    account = create_account()
    data = start(client, account)

    # Erişim token'ı HENÜZ verilmemeli.
    assert data["status"] == "mfa_required"
    assert "access_token" not in data
    assert data["expires_in"] == 600
    local, _, domain = account.email.partition("@")
    assert data["masked_email"] == f"{local[:1]}***@{domain}"

    # Kod e-postaya gitti, yanıtta YOK, veritabanında düz değil özet olarak duruyor.
    assert len(mailbox.mails) == 1
    assert mailbox.mails[0].to == account.email
    code = mailbox.last_code()
    stored = scalar(
        engine, "SELECT code_hash FROM login_codes WHERE user_id = :u", u=account.user_id
    )
    assert isinstance(stored, str) and len(stored.strip()) == 64 and code not in stored
    assert code not in str(data)


def test_failed_password_sends_no_mail(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    account = create_account()
    wrong = client.post(LOGIN, json={"email": account.email, "password": "yanlis-parola"})
    unknown = client.post(LOGIN, json={"email": "yok@konvoytest.com", "password": "x"})

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"] == unknown.json()["error"]
    assert mailbox.mails == []


def test_inactive_user_gets_no_code(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    account = create_account(active=False)
    response = client.post(LOGIN, json={"email": account.email, "password": account.password})
    assert response.status_code == 401
    assert mailbox.mails == []


# --------------------------------------------------------------------------- 2. adım


def test_full_two_step_flow(
    client: TestClient,
    create_account: AccountFactory,
    mailbox: MailBox,
    settings: Settings,
    engine: Engine,
) -> None:
    account = create_account(role="ADMIN")
    challenge = start(client, account)["challenge_token"]
    last_login_sql = "SELECT last_login_at FROM users WHERE id = :u"
    assert scalar(engine, last_login_sql, u=account.user_id) is None

    response = verify(client, challenge, mailbox.last_code())

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["status"] == "authenticated"
    assert data["user"]["email"] == account.email and data["user"]["role"] == "ADMIN"
    # Giriş tamamlanınca (yalnızca o zaman) son giriş zamanı yazılır.
    assert scalar(engine, last_login_sql, u=account.user_id)
    # Token artık /me'de çalışır ve parola + kod ile alındığını söyler.
    me = client.get(ME, headers=bearer(data["access_token"]))
    assert me.status_code == 200 and me.json()["data"]["email"] == account.email
    import jwt

    from app.core.security import TOKEN_TYPE_ACCESS, signing_key

    claims = jwt.decode(
        data["access_token"],
        signing_key(settings.jwt_secret.get_secret_value(), TOKEN_TYPE_ACCESS),
        algorithms=["HS256"],
    )
    assert claims["amr"] == ["pwd", "otp"]


def test_code_can_only_be_used_once(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    challenge = start(client, create_account())["challenge_token"]
    code = mailbox.last_code()

    assert verify(client, challenge, code).status_code == 200
    assert verify(client, challenge, code).status_code == 401  # aynı kod ikinci kez


def test_wrong_code_is_rejected_and_attempt_is_persisted(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    account = create_account()
    challenge = start(client, account)["challenge_token"]
    right = mailbox.last_code()
    wrong = "000000" if right != "000000" else "111111"

    response = verify(client, challenge, wrong)

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Doğrulama kodu geçersiz veya süresi doldu."
    # Hata fırlatılsa da deneme sayacı geri ALINMAMALI (commit-sonra-hata kuralı).
    attempts_sql = "SELECT attempts FROM login_codes WHERE user_id = :u"
    attempts = scalar(engine, attempts_sql, u=account.user_id)
    assert attempts == 1
    assert right not in response.text and wrong not in response.text


def test_code_burns_after_max_attempts_even_if_right_code_follows(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    account = create_account()
    challenge = start(client, account)["challenge_token"]
    right = mailbox.last_code()
    wrong = "000000" if right != "000000" else "111111"

    for _ in range(5):
        assert verify(client, challenge, wrong).status_code == 401

    # Sınır doldu: doğru kod bile artık geçersiz, kod yanmış durumda.
    assert verify(client, challenge, right).status_code == 401
    active = scalar(
        engine,
        "SELECT COUNT(*) FROM login_codes WHERE user_id = :u AND consumed_at IS NULL",
        u=account.user_id,
    )
    assert active == 0


def test_expired_code_is_rejected(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    account = create_account()
    challenge = start(client, account)["challenge_token"]
    run_sql(
        engine,
        "UPDATE login_codes SET expires_at = DATEADD(minute, -1, SYSUTCDATETIME()) "
        "WHERE user_id = :u",
        u=account.user_id,
    )
    assert verify(client, challenge, mailbox.last_code()).status_code == 401


@pytest.mark.parametrize("bad_code", ["12345", "1234567", "abcdef", "12 456", ""])
def test_code_format_is_validated_without_echo(
    client: TestClient, create_account: AccountFactory, bad_code: str
) -> None:
    challenge = start(client, create_account())["challenge_token"]
    response = verify(client, challenge, bad_code)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    if bad_code:
        assert bad_code not in response.text


def test_paralel_wrong_guesses_cannot_exceed_attempt_limit(
    client: TestClient,
    create_account: AccountFactory,
    mailbox: MailBox,
    make_client: Callable[..., TestClient],
    engine: Engine,
) -> None:
    account = create_account()
    challenge = start(client, account)["challenge_token"]
    right = mailbox.last_code()
    wrong = "000000" if right != "000000" else "111111"
    clients = [make_client() for _ in range(10)]

    with ThreadPoolExecutor(max_workers=10) as pool:
        statuses = list(pool.map(lambda c: verify(c, challenge, wrong).status_code, clients))

    assert statuses == [401] * 10
    attempts_sql = "SELECT attempts FROM login_codes WHERE user_id = :u"
    attempts = scalar(engine, attempts_sql, u=account.user_id)
    assert attempts == 5  # 10 paralel tahmin olsa da en fazla 5 deneme sayıldı, sonra kod yandı
    assert verify(client, challenge, right).status_code == 401


# --------------------------------------------------------------------------- bilet güvenliği


def test_garbage_challenge_is_rejected(client: TestClient) -> None:
    response = verify(client, "bu.bir.bilet-degil", "123456")
    assert response.status_code == 401
    assert "yeniden giriş" in response.json()["error"]["message"]


def test_access_token_is_not_accepted_as_challenge(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    account = create_account()
    access, _ = create_access_token(
        user_id=account.user_id,
        tenant_id=account.tenant_id,
        role=Role.OPERATOR,
        amr=("pwd", "otp"),
        secret=settings.jwt_secret.get_secret_value(),
        expires_minutes=60,
    )
    assert verify(client, access, "123456").status_code == 401


def test_challenge_token_is_not_accepted_as_access_token(
    client: TestClient, create_account: AccountFactory
) -> None:
    challenge = start(client, create_account())["challenge_token"]
    assert client.get(ME, headers=bearer(str(challenge))).status_code == 401


def test_expired_challenge_is_rejected(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, settings: Settings
) -> None:
    account = create_account()
    start(client, account)
    old, _ = create_mfa_challenge_token(
        user_id=account.user_id,
        tenant_id=account.tenant_id,
        secret=settings.jwt_secret.get_secret_value(),
        expires_minutes=10,
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    assert verify(client, old, mailbox.last_code()).status_code == 401


def test_challenge_for_another_tenant_cannot_use_a_code(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, settings: Settings
) -> None:
    alice = create_account()
    bob = create_account()
    start(client, alice)
    code = mailbox.last_code()
    # Alice'in kodu, Bob'un kimliğiyle imzalı bir biletle kullanılamaz.
    forged, _ = create_mfa_challenge_token(
        user_id=bob.user_id,
        tenant_id=bob.tenant_id,
        secret=settings.jwt_secret.get_secret_value(),
        expires_minutes=10,
    )
    assert verify(client, forged, code).status_code == 401


def test_user_deactivated_between_steps_is_rejected(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox, engine: Engine
) -> None:
    account = create_account()
    challenge = start(client, account)["challenge_token"]
    run_sql(engine, "UPDATE users SET is_active = 0 WHERE id = :u", u=account.user_id)
    assert verify(client, challenge, mailbox.last_code()).status_code == 401


def test_password_only_token_is_rejected_when_mfa_is_enabled(
    client: TestClient, create_account: AccountFactory, settings: Settings
) -> None:
    """MFA sonradan açılırsa, yalnızca parolayla alınmış eski token'lar da düşer."""
    account = create_account()
    password_only, _ = create_access_token(
        user_id=account.user_id,
        tenant_id=account.tenant_id,
        role=Role(account.role),
        amr=("pwd",),
        secret=settings.jwt_secret.get_secret_value(),
        expires_minutes=60,
    )
    assert client.get(ME, headers=bearer(password_only)).status_code == 401


# --------------------------------------------------------------------------- yeniden gönderme


def test_resend_is_blocked_during_cooldown_and_keeps_old_code(
    client: TestClient, create_account: AccountFactory, mailbox: MailBox
) -> None:
    challenge = start(client, create_account())["challenge_token"]
    first_code = mailbox.last_code()

    response = client.post(RESEND, json={"challenge_token": challenge})

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sent"] is False
    assert 1 <= data["retry_after_seconds"] <= 61
    assert len(mailbox.mails) == 1  # yeni posta gitmedi
    assert verify(client, challenge, first_code).status_code == 200  # eski kod hâlâ geçerli


def test_resend_after_cooldown_sends_new_code_and_invalidates_old(
    client: TestClient,
    create_account: AccountFactory,
    mailbox: MailBox,
    engine: Engine,
) -> None:
    account = create_account()
    challenge = start(client, account)["challenge_token"]
    old_code = mailbox.last_code()
    run_sql(
        engine,
        "UPDATE login_codes SET created_at = DATEADD(second, -120, created_at) "
        "WHERE user_id = :u",
        u=account.user_id,
    )

    response = client.post(RESEND, json={"challenge_token": challenge})

    assert response.json()["data"]["sent"] is True
    assert len(mailbox.mails) == 2
    new_code = mailbox.last_code()
    if new_code != old_code:  # nadiren (1/10^6) aynı çıkabilir
        assert verify(client, challenge, old_code).status_code == 401
    assert verify(client, challenge, new_code).status_code == 200


def test_hourly_limit_stops_more_codes(
    make_client: Callable[..., TestClient],
    create_account: AccountFactory,
    mailbox: MailBox,
    engine: Engine,
) -> None:
    client = make_client(mfa_max_codes_per_hour=2)
    account = create_account()
    challenge = start(client, account)["challenge_token"]  # 1. kod

    def age_codes() -> None:
        run_sql(
            engine,
            "UPDATE login_codes SET created_at = DATEADD(second, -120, created_at) "
        "WHERE user_id = :u",
            u=account.user_id,
        )

    age_codes()
    assert client.post(RESEND, json={"challenge_token": challenge}).json()["data"]["sent"] is True
    age_codes()  # 2. kod da bekleme süresini aştı ama saatlik sınır (2) doldu

    blocked = client.post(RESEND, json={"challenge_token": challenge}).json()["data"]
    assert blocked["sent"] is False
    assert blocked["retry_after_seconds"] > 60  # bekleme değil, saatlik pencere
    assert len(mailbox.mails) == 2


def test_resend_with_invalid_challenge_is_401(client: TestClient) -> None:
    assert client.post(RESEND, json={"challenge_token": "gecersiz"}).status_code == 401


# --------------------------------------------------------------------------- sızıntı


def test_code_never_appears_in_logs_or_error_responses(
    client: TestClient,
    create_account: AccountFactory,
    mailbox: MailBox,
    caplog: pytest.LogCaptureFixture,
) -> None:
    account = create_account()
    with caplog.at_level(logging.DEBUG):
        challenge = start(client, account)["challenge_token"]
        code = mailbox.last_code()
        wrong = "000000" if code != "000000" else "111111"
        failed = verify(client, challenge, wrong)
        ok_response = verify(client, challenge, code)

    assert ok_response.status_code == 200
    for text_ in (caplog.text, failed.text):
        assert code not in text_
    assert account.password not in caplog.text


def test_swagger_documents_the_two_step_endpoints(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "/api/v1/auth/mfa/verify" in schema["paths"]
    assert "/api/v1/auth/mfa/resend" in schema["paths"]
    login_schema = schema["paths"]["/api/v1/auth/login"]["post"]["responses"]["200"]
    assert "mfa_required" in str(login_schema) or "LoginAuthenticated" in str(schema)
