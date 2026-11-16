"""core/db_errors.py birim testleri.

Örnek mesajlar GERÇEK SQL Server + ODBC Driver 18 çıktısından kopyalanmıştır
(tests/integration/test_db_errors.py aynı biçimleri canlı veritabanında yeniden üretir).
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from app.core.db_errors import (
    SERVICE_HANDLED,
    UNIQUE_RULES,
    ViolationKind,
    parse_db_error,
    translate_db_error,
    translate_db_errors,
)
from app.core.errors import AppError, ErrorCode

PREFIX = "[23000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"


def _error(cls: type[Exception], message: str) -> Exception:
    orig = Exception("23000", message)
    return cls("INSERT ...", {}, orig)  # type: ignore[call-arg]


def unique_constraint(name: str) -> Exception:
    return _error(
        IntegrityError,
        f"{PREFIX}Violation of UNIQUE KEY constraint '{name}'. Cannot insert duplicate key in "
        "object 'dbo.x'. The duplicate key value is (A). (2627) (SQLExecDirectW)",
    )


def unique_index(name: str) -> Exception:
    return _error(
        IntegrityError,
        f"{PREFIX}Cannot insert duplicate key row in object 'dbo.x' with unique index '{name}'. "
        "The duplicate key value is (1). (2601) (SQLExecDirectW)",
    )


FK = _error(
    IntegrityError,
    f'{PREFIX}The INSERT statement conflicted with the FOREIGN KEY constraint "FK_users_tenant". '
    'The conflict occurred in database "ftl_test", table "dbo.tenants", column \'id\'. (547) '
    "(SQLExecDirectW)",
)
CHECK = _error(
    IntegrityError,
    f'{PREFIX}The INSERT statement conflicted with the CHECK constraint "CK_tenants_tax_number". '
    'The conflict occurred in database "ftl_test", table "dbo.tenants", column \'tax_number\'. '
    "(547) (SQLExecDirectW)",
)
THROW_50002 = _error(
    ProgrammingError,
    "[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"
    "SERIES_EXHAUSTED_OR_INACTIVE (50002) (SQLExecDirectW)",
)
THROW_50001 = _error(
    ProgrammingError,
    "[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"
    "TX_REQUIRED: sp_allocate_note_number must run inside a transaction (50001) (SQLExecDirectW)",
)
TRIGGER_50010 = _error(
    ProgrammingError,
    "[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"
    "IMMUTABLE_NOTE: number, series, issue_date, job_id and ss_* columns cannot change "
    "(50010) (SQLExecDirectW)",
)


class TestParse:
    def test_unique_constraint(self) -> None:
        violation = parse_db_error(unique_constraint("UQ_vehicles_tenant_plate"))
        assert violation is not None
        assert (violation.kind, violation.number) == (ViolationKind.UNIQUE, 2627)
        assert violation.constraint == "UQ_vehicles_tenant_plate"

    def test_filtered_unique_index(self) -> None:
        violation = parse_db_error(unique_index("UX_transport_notes_active_job"))
        assert violation is not None
        assert (violation.kind, violation.number) == (ViolationKind.UNIQUE, 2601)
        assert violation.constraint == "UX_transport_notes_active_job"

    def test_foreign_key_and_check_are_told_apart(self) -> None:
        fk, check = parse_db_error(FK), parse_db_error(CHECK)
        assert fk is not None
        assert check is not None
        assert (fk.kind, fk.constraint) == (ViolationKind.FOREIGN_KEY, "FK_users_tenant")
        assert (check.kind, check.constraint) == (ViolationKind.CHECK, "CK_tenants_tax_number")

    def test_custom_throw(self) -> None:
        violation = parse_db_error(THROW_50002)
        assert violation is not None
        assert (violation.kind, violation.number) == (ViolationKind.CUSTOM, 50002)

    def test_non_sql_server_error_is_ignored(self) -> None:
        assert parse_db_error(ValueError("x")) is None
        assert parse_db_error(_error(OperationalError, "Login timeout expired")) is None


class TestTranslate:
    @pytest.mark.parametrize(
        ("constraint", "code"),
        [
            ("UX_transport_notes_active_job", ErrorCode.NOTE_ALREADY_ISSUED),
            ("UX_invoice_items_active_note", ErrorCode.NOTE_ALREADY_INVOICED),
            ("UX_ledger_entries_reversal", ErrorCode.INVALID_STATE_TRANSITION),
            ("UQ_vehicles_tenant_plate", ErrorCode.VALIDATION_ERROR),
        ],
    )
    def test_known_unique_constraints(self, constraint: str, code: ErrorCode) -> None:
        mapped = translate_db_error(unique_index(constraint))
        assert mapped is not None
        assert mapped.code is code

    def test_validation_error_carries_field(self) -> None:
        mapped = translate_db_error(unique_constraint("UQ_vehicles_tenant_plate"))
        assert mapped is not None
        assert mapped.details is not None
        assert (mapped.details[0].field, mapped.details[0].rule) == ("plate_number", "unique")

    def test_unknown_unique_is_generic_validation_error(self) -> None:
        mapped = translate_db_error(unique_constraint("UQ_something_new"))
        assert mapped is not None
        assert mapped.code is ErrorCode.VALIDATION_ERROR

    def test_idempotency_conflict_is_left_to_the_service(self) -> None:
        """BR-NOTE-06: doğru yanıt hata değil, mevcut belge. Bu yüzden çevrilmez."""
        assert "UX_transport_notes_idempotency" in SERVICE_HANDLED
        assert translate_db_error(unique_index("UX_transport_notes_idempotency")) is None

    def test_foreign_key_is_422_not_found(self) -> None:
        mapped = translate_db_error(FK)
        assert mapped is not None
        assert (mapped.code, mapped.status_code) == (ErrorCode.VALIDATION_ERROR, 422)

    def test_check_violation_is_422(self) -> None:
        mapped = translate_db_error(CHECK)
        assert mapped is not None
        assert mapped.code is ErrorCode.VALIDATION_ERROR

    def test_series_unavailable_is_series_exhausted(self) -> None:
        mapped = translate_db_error(THROW_50002)
        assert mapped is not None
        assert (mapped.code, mapped.status_code) == (ErrorCode.SERIES_EXHAUSTED, 409)

    @pytest.mark.parametrize("error", [THROW_50001, TRIGGER_50010])
    def test_programming_errors_are_not_translated(self, error: Exception) -> None:
        """Kod hatası kullanıcı hatası gibi gösterilmez; 500 olarak log'lanır."""
        assert translate_db_error(error) is None

    def test_every_rule_names_a_real_error_code(self) -> None:
        assert all(isinstance(rule.code, ErrorCode) for rule in UNIQUE_RULES.values())


class TestContextManager:
    def test_translates_known_error(self) -> None:
        with pytest.raises(AppError) as caught, translate_db_errors():
            raise unique_index("UX_invoice_items_active_note")  # type: ignore[misc]
        assert caught.value.code is ErrorCode.NOTE_ALREADY_INVOICED
        assert isinstance(caught.value.__cause__, IntegrityError)

    def test_reraises_unknown_error_unchanged(self) -> None:
        with pytest.raises(ProgrammingError), translate_db_errors():
            raise THROW_50001  # type: ignore[misc]

    def test_does_not_touch_other_exceptions(self) -> None:
        with pytest.raises(KeyError), translate_db_errors():
            raise KeyError("x")
