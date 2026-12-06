"""Entegrasyon testi altyapısı: GERÇEK SQL Server'a bağlanır (PROJECT_SOURCE bölüm 12).

Kurallar:
  * Her test kendi şirketini (tenant) ve kullanıcısını açar; başka testin verisine dokunmaz.
  * Test bitince açılan kayıtlar silinir. İş tablolarının (irsaliye, cari, olay) silmeyi
    engelleyen trigger'ları vardır; `purge_tenant_domain_data` bunları sahip hesabıyla geçici
    kapatıp temizler (uygulama hesabı bunu yapamaz).
  * SQL Server'a ulaşılamazsa testler başarısız sayılmaz, ATLANIR ve nedeni yazılır.
    Böylece veritabanı olmayan bir makinede de `pytest` anlamlı çalışır.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import get_email_sender
from app.core.config import Settings, get_settings
from app.core.db import get_engine
from app.core.mail import OutgoingMail
from app.core.security import hash_password
from app.main import create_app
from app.models import Tenant, User
from tests.db_guard import unsafe_test_database
from tests.integration.harness_scope import build_harness_engine
from tests.integration.sql_helpers import purge_audit_log, purge_tenant_domain_data

TEST_PASSWORD = "Test-Parola-123!"
CODE_PATTERN = re.compile(r"\b(\d{6})\b")
LINK_TOKEN_PATTERN = re.compile(r"#(invite|reset)=([A-Za-z0-9_-]{20,})")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Bu klasördeki her teste `integration` işaretini ekler (`-m integration` ile seçilir)."""
    for item in items:
        if "tests/integration" in str(item.fspath).replace("\\", "/"):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def settings() -> Settings:
    get_settings.cache_clear()
    try:
        loaded = get_settings()
    except Exception as exc:  # eksik DATABASE_URL gibi ayar sorunları
        pytest.skip(f"Ayarlar okunamadı: {type(exc).__name__}")
    # Ortak veriyi korur: ortak sunucuda yalnızca *_test veritabanına izin verilir.
    problem = unsafe_test_database(loaded.database_url.get_secret_value())
    if problem:
        pytest.fail(problem, pytrace=False)
    return loaded


@pytest.fixture(scope="session")
def engine(settings: Settings) -> Engine:
    """Testlerin KENDİ kurulum/temizlik bağlantıları: sistem kapsamında (bkz. harness_scope).

    Uygulama bu havuzu kullanmaz; API çağrıları şirket duvarının (RLS) tam arkasında çalışır.
    """
    try:
        get_engine()  # uygulamanın havuzu da aynı ayarlarla hazır olsun
        eng = build_harness_engine(settings)
        with eng.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"SQL Server'a bağlanılamadı: {type(exc).__name__}")
    return eng


@pytest.fixture(autouse=True)
def clean_login_throttle(engine: Engine) -> Iterator[None]:
    """Deneme sayaçları testler arasında sızmasın (IP anahtarı tüm testlerde aynıdır)."""
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM login_throttle"))
    yield
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM login_throttle"))


@pytest.fixture
def client(settings: Settings, engine: Engine) -> Iterator[TestClient]:
    del engine
    # raise_server_exceptions=False: beklenmeyen hata, gerçek sunucudaki gibi 500 zarfı döndürsün.
    with TestClient(create_app(settings), raise_server_exceptions=False) as test_client:
        yield test_client


@dataclass(frozen=True)
class Account:
    """Test için açılmış şirket + kullanıcı."""

    tenant_id: int
    user_id: int
    email: str
    password: str
    role: str


@pytest.fixture
def create_account(engine: Engine) -> Iterator[Callable[..., Account]]:
    """`create_account(role=..., active=..., tenant_active=..., tenant_id=...)` üretir."""
    tenant_ids: set[int] = set()

    def make(
        *,
        role: str = "OPERATOR",
        active: bool = True,
        tenant_active: bool = True,
        tenant_id: int | None = None,
    ) -> Account:
        suffix = uuid.uuid4().hex[:10]
        email = f"user-{suffix}@konvoytest.com"
        with Session(engine) as session, session.begin():
            if tenant_id is None:
                tenant = Tenant(
                    code=f"T{suffix}",
                    title=f"Test Şirketi {suffix}",
                    tax_office="Test VD",
                    tax_number="1234567890",
                    address="Test adresi",
                    is_active=tenant_active,
                )
                session.add(tenant)
                session.flush()
                tenant_id = tenant.id
                tenant_ids.add(tenant_id)
            user = User(
                tenant_id=tenant_id,
                email=email,
                password_hash=hash_password(TEST_PASSWORD),
                full_name="Test Kullanıcı",
                role=role,
                is_active=active,
            )
            session.add(user)
            session.flush()
            return Account(tenant_id, user.id, email, TEST_PASSWORD, role)

    yield make

    # Temizlik: önce bağlantı/kod kayıtları, sonra kullanıcılar, sonra şirketler (yabancı anahtar
    # sırası).
    if tenant_ids:
        with engine.begin() as connection:
            for tid in tenant_ids:
                # İş tabloları (sefer, irsaliye, fatura, cari...) kullanıcılara bağlıdır: ilk onlar.
                purge_tenant_domain_data(connection, tid)
                # login_codes, users'a bağlıdır: önce o silinir.
                purge_audit_log(connection, "tenant_id = :t", t=tid)
                connection.execute(
                    text("DELETE FROM account_tokens WHERE tenant_id = :t"), {"t": tid}
                )
                connection.execute(text("DELETE FROM login_codes WHERE tenant_id = :t"), {"t": tid})
                connection.execute(text("DELETE FROM users WHERE tenant_id = :t"), {"t": tid})
                connection.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tid})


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

    def last_link(self) -> tuple[str, str]:
        """Son postadaki davet/sıfırlama bağlantısının (tür, anahtar) değerini verir."""
        match = LINK_TOKEN_PATTERN.search(self.mails[-1].body)
        assert match is not None, "postada davet/sıfırlama bağlantısı yok"
        return match.group(1), match.group(2)


@pytest.fixture
def mailbox() -> MailBox:
    return MailBox()


@pytest.fixture
def make_client(
    settings: Settings, engine: Engine, mailbox: MailBox
) -> Callable[..., TestClient]:
    """MFA AÇIK uygulama istemcisi üretir; ayarlar `overrides` ile değiştirilebilir."""
    del engine

    def make(*, peer: tuple[str, int] | None = None, **overrides: object) -> TestClient:
        """`peer`: TCP bağlantısının geldiği adres (ör. ters vekil); verilmezse "testclient"."""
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
        if peer is not None:
            return TestClient(app, raise_server_exceptions=False, client=peer)
        return TestClient(app, raise_server_exceptions=False)

    return make
