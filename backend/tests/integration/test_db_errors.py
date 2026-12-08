"""core/db_errors.py canlı veritabanı doğrulaması.

Birim testleri örnek mesajlarla çalışır; burada GERÇEK SQL Server hatalarını üretip eşleyicinin
onları tanıdığını doğrularız. Böylece sürücü ya da sunucu mesaj biçimini değiştirirse test kırılır
(sessizce 500'e düşmek yerine).

Her deneme bir transaction içinde yapılır ve GERİ ALINIR: kalıcı test verisi bırakılmaz.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Engine, bindparam, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.db_errors import (
    SERVICE_HANDLED,
    UNIQUE_RULES,
    ViolationKind,
    parse_db_error,
    translate_db_error,
    translate_db_errors,
)
from app.core.errors import AppError, ErrorCode
from app.models import User
from app.repositories.base import TenantRepository
from tests.integration.conftest import Account

TENANT_INSERT = (
    "INSERT INTO dbo.tenants (code, title, tax_office, tax_number, address) "
    "OUTPUT inserted.id VALUES (:code, 't', 'vd', :vkn, 'adres')"
)


def _capture(engine: Engine, *statements: tuple[str, dict[str, object]]) -> DBAPIError:
    """İfadeleri tek transaction'da çalıştırır; son ifadenin hatasını döndürür; GERİ ALIR."""
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            for sql, params in statements:
                connection.execute(text(sql), params)
        except DBAPIError as exc:
            return exc
        finally:
            transaction.rollback()
    raise AssertionError("Beklenen veritabanı hatası oluşmadı")


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


class TestRealMessages:
    def test_unique_constraint_2627(self, engine: Engine) -> None:
        code = f"D{_suffix()}"
        error = _capture(
            engine,
            (TENANT_INSERT, {"code": code, "vkn": "1234567890"}),
            (TENANT_INSERT, {"code": code, "vkn": "1234567890"}),
        )
        violation = parse_db_error(error)
        assert violation is not None
        assert (violation.kind, violation.number) == (ViolationKind.UNIQUE, 2627)
        assert violation.constraint == "UQ_tenants_code"
        mapped = translate_db_error(error)
        assert mapped is not None
        assert mapped.code is ErrorCode.VALIDATION_ERROR

    def test_filtered_unique_index_2601_maps_to_field(self, engine: Engine) -> None:
        """UX_parties_tenant_tax_number filtreli indeks: farklı mesaj biçimi (2601)."""
        insert_party = (
            "INSERT INTO dbo.parties (tenant_id, name, tax_number, is_customer) "
            "SELECT id, 'Firma', '9876543210', 1 FROM dbo.tenants WHERE code = :code"
        )
        code = f"P{_suffix()}"
        error = _capture(
            engine,
            (TENANT_INSERT, {"code": code, "vkn": "1234567890"}),
            (insert_party, {"code": code}),
            (insert_party, {"code": code}),
        )
        violation = parse_db_error(error)
        assert violation is not None
        assert (violation.kind, violation.number) == (ViolationKind.UNIQUE, 2601)
        assert violation.constraint == "UX_parties_tenant_tax_number"
        mapped = translate_db_error(error)
        assert mapped is not None
        assert mapped.details is not None
        assert mapped.details[0].field == "tax_number"

    def test_foreign_key_547(self, engine: Engine) -> None:
        error = _capture(
            engine,
            (
                "INSERT INTO dbo.users (tenant_id, email, password_hash, full_name, role) "
                "VALUES (999999999, 'x@y.z', 'h', 'n', 'ADMIN')",
                {},
            ),
        )
        violation = parse_db_error(error)
        assert violation is not None
        assert violation.kind is ViolationKind.FOREIGN_KEY
        assert violation.constraint == "FK_users_tenant"
        mapped = translate_db_error(error)
        assert mapped is not None
        assert mapped.status_code == 422

    def test_check_547(self, engine: Engine) -> None:
        error = _capture(
            engine, (TENANT_INSERT, {"code": f"C{_suffix()}", "vkn": "abc"})
        )  # VKN rakam olmalı
        violation = parse_db_error(error)
        assert violation is not None
        assert violation.kind is ViolationKind.CHECK
        assert violation.constraint == "CK_tenants_tax_number"

    def test_series_unavailable_50002_inside_transaction(self, engine: Engine) -> None:
        error = _capture(
            engine,
            ("DECLARE @n INT; EXEC dbo.sp_allocate_note_number 1, 999999999, @n OUTPUT", {}),
        )
        violation = parse_db_error(error)
        assert violation is not None
        assert (violation.kind, violation.number) == (ViolationKind.CUSTOM, 50002)
        mapped = translate_db_error(error)
        assert mapped is not None
        assert mapped.code is ErrorCode.SERIES_EXHAUSTED

    def test_sp_outside_transaction_50001_is_not_translated(self, engine: Engine) -> None:
        """ADR-04: SP transaction dışında çağrılırsa kod hatasıdır; kullanıcıya 409 gösterilmez."""
        autocommit = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        with autocommit as connection, pytest.raises(DBAPIError) as caught:
            connection.execute(
                text("DECLARE @n INT; EXEC dbo.sp_allocate_note_number 1, 1, @n OUTPUT")
            )
        violation = parse_db_error(caught.value)
        assert violation is not None
        assert violation.number == 50001
        assert translate_db_error(caught.value) is None

    def test_context_manager_translates_and_rolls_back_to_caller(self, engine: Engine) -> None:
        # Servis deseni: çeviri, transaction bloğunun DIŞINDA; hata önce geri almayı tetikler.
        with (
            pytest.raises(AppError) as caught,
            translate_db_errors(),
            Session(engine) as session,
            session.begin(),
        ):
            session.execute(
                text(
                    "INSERT INTO dbo.users (tenant_id, email, password_hash, full_name, role) "
                    "VALUES (999999999, 'x@y.z', 'h', 'n', 'ADMIN')"
                )
            )
        assert caught.value.code is ErrorCode.VALIDATION_ERROR


class TestRegistryMatchesSchema:
    def test_every_named_constraint_exists_and_is_unique(self, engine: Engine) -> None:
        """Kısıt yeniden adlandırılırsa eşleme sessizce 'genel' hataya düşmesin."""
        names = sorted(set(UNIQUE_RULES) | set(SERVICE_HANDLED))
        with engine.connect() as connection:
            found = {
                row[0]
                for row in connection.execute(
                    text(
                        "SELECT name FROM sys.indexes WHERE is_unique = 1 AND name IN :n"
                    ).bindparams(bindparam("n", expanding=True)),
                    {"n": names},
                )
            }
        assert found == set(names), f"veritabanında olmayan kısıtlar: {sorted(set(names) - found)}"


class _UserRepository(TenantRepository[User]):
    model = User


class TestPaginate:
    def test_pages_and_total(self, engine: Engine, create_account: Callable[..., Account]) -> None:
        first = create_account(role="ADMIN")
        for _ in range(4):
            create_account(role="VIEWER", tenant_id=first.tenant_id)  # aynı şirkette 5 kullanıcı
        create_account(role="ADMIN")  # BAŞKA şirket: sayıma girmemeli

        # Uygulamanın get_session()'ı ile aynı ayar: commit sonrası nesneler sönmez.
        with Session(engine, expire_on_commit=False) as session, session.begin():
            repo = _UserRepository(session, first.tenant_id)
            page1, total = repo._paginate(repo._select(), User.id, page=1, page_size=2)
            page3, _ = repo._paginate(repo._select(), User.id, page=3, page_size=2)
            beyond, _ = repo._paginate(repo._select(), User.id, page=9, page_size=2)

        assert total == 5
        assert len(page1) == 2
        assert len(page3) == 1  # 5 kayıt, sayfa başına 2: son sayfada 1
        assert beyond == []
        assert all(user.tenant_id == first.tenant_id for user in page1 + page3)

    def test_requires_order_by_and_valid_page(self, engine: Engine) -> None:
        with Session(engine) as session, session.begin():
            repo = _UserRepository(session, 1)
            with pytest.raises(ValueError):
                repo._paginate(repo._select(), page=1, page_size=10)
            with pytest.raises(ValueError):
                repo._paginate(repo._select(), User.id, page=0, page_size=10)
