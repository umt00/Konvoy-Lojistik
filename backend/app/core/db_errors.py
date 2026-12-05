"""SQL Server hatalarını API hata kodlarına çevirir (CLAUDE.md: merkezi hata yönetimi).

Neden gerekli? Veritabanı son savunma hattıdır (benzersiz kısıtlar, bileşik FK, CHECK, SP'lerin
THROW'u). Bir yarış durumunda (iki istek aynı anda) kısıt ihlali olağan bir sonuçtur; kullanıcı
500 değil, anlaşılır bir 409/422 görmelidir.

Mesaj biçimleri GERÇEK SQL Server + ODBC Driver 18 çıktısından alınmıştır
(`tests/integration/test_db_errors.py` bunu canlı veritabanında doğrular):

    Violation of UNIQUE KEY constraint 'UQ_tenants_code'. ... (2627) (SQLExecDirectW)
    Cannot insert duplicate key row in object 'dbo.x' with unique index 'UX_y'. ... (2601) (...)
    The INSERT statement conflicted with the FOREIGN KEY constraint "FK_z". ... (547) (...)
    The INSERT statement conflicted with the CHECK constraint "CK_w". ... (547) (...)
    SERIES_EXHAUSTED_OR_INACTIVE (50002) (SQLExecDirectW)

KULLANIM (service katmanında, `session.begin()` bloğunun DIŞINDA; böylece transaction geri alınır):

    with translate_db_errors():
        with self._session.begin():
            ...

Çevrilemeyen hata (bilinmeyen kısıt, trigger THROW'u, programlama hatası) olduğu gibi yeniden
fırlatılır; genel işleyici bunu 500 `INTERNAL_ERROR` yapar ve ayrıntı yalnız log'a yazılır.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.exc import DBAPIError

from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode

# SQL Server hata numaraları
ERR_UNIQUE_CONSTRAINT = 2627  # UNIQUE KEY / PRIMARY KEY kısıtı
ERR_UNIQUE_INDEX = 2601  # benzersiz indeks (filtreli UNIQUE'ler dahil)
ERR_CONSTRAINT = 547  # FOREIGN KEY ya da CHECK
ERR_TX_REQUIRED = 50001  # sp_*: transaction dışında çağrıldı (programlama hatası)
ERR_SERIES_UNAVAILABLE = 50002  # sp_allocate_note_number: yok / pasif / tükendi

_NATIVE_NUMBER = re.compile(r"\((\d{3,5})\)\s*\(SQL")
_UNIQUE_NAME = re.compile(r"(?:unique key constraint|unique index) '([^']+)'", re.IGNORECASE)
_CONSTRAINT_NAME = re.compile(
    r'(?:foreign key|check|reference) constraint "([^"]+)"', re.IGNORECASE
)


class ViolationKind(StrEnum):
    UNIQUE = "unique"
    FOREIGN_KEY = "foreign_key"
    CHECK = "check"
    CUSTOM = "custom"  # THROW 5xxxx (SP / trigger)
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class DbViolation:
    """Ayrıştırılmış veritabanı hatası. `constraint` kısıt/indeks adıdır (varsa)."""

    kind: ViolationKind
    number: int | None
    constraint: str | None


@dataclass(frozen=True, slots=True)
class _UniqueRule:
    code: ErrorCode
    message: str
    field: str | None = None
    rule: str = "unique"


# Kısıt adı -> kullanıcıya dönecek hata. Adlar database/migrations/ içindeki gerçek adlardır;
# test_db_errors.py bu adların hâlâ veritabanında var olduğunu doğrular (sessiz kopma olmasın).
UNIQUE_RULES: dict[str, _UniqueRule] = {
    "UX_transport_notes_active_job": _UniqueRule(
        ErrorCode.NOTE_ALREADY_ISSUED, "Bu seferin zaten aktif bir irsaliyesi var."
    ),
    "UX_invoice_items_active_note": _UniqueRule(
        ErrorCode.NOTE_ALREADY_INVOICED, "Bu irsaliye zaten aktif bir faturada."
    ),
    "UX_ledger_entries_reversal": _UniqueRule(
        ErrorCode.INVALID_STATE_TRANSITION, "Bu cari kayıt zaten ters çevrilmiş."
    ),
    "UQ_vehicles_tenant_plate": _UniqueRule(
        ErrorCode.VALIDATION_ERROR, "Bu plaka zaten kayıtlı.", "plate_number"
    ),
    "UX_parties_tenant_tax_number": _UniqueRule(
        ErrorCode.VALIDATION_ERROR, "Bu vergi numarası başka bir firmada kayıtlı.", "tax_number"
    ),
    "UX_drivers_tenant_identity": _UniqueRule(
        ErrorCode.VALIDATION_ERROR,
        "Bu kimlik numarası başka bir şoförde kayıtlı.",
        "identity_number",
    ),
    "UQ_note_series_range": _UniqueRule(
        ErrorCode.VALIDATION_ERROR, "Bu koçan aralığı zaten tanımlı.", "start_number"
    ),
    "UX_note_series_active_code": _UniqueRule(
        ErrorCode.VALIDATION_ERROR,
        "Bu seri kodunda zaten aktif bir aralık var; önce onu pasifleştirin.",
        "series_code",
    ),
}

# Servisin kendisinin işlemesi gereken kısıtlar: burada ÇEVRİLMEZ (None döner). Örneğin
# idempotency çakışmasında doğru yanıt hata değil, mevcut belgenin dönmesidir (BR-NOTE-06).
SERVICE_HANDLED = frozenset({"UX_transport_notes_idempotency"})

GENERIC_UNIQUE = _UniqueRule(ErrorCode.VALIDATION_ERROR, "Bu kayıt zaten mevcut.")


def parse_db_error(exc: BaseException) -> DbViolation | None:
    """SQLAlchemy `DBAPIError`'ı ayrıştırır. SQL Server hatası değilse `None`."""
    if not isinstance(exc, DBAPIError):
        return None
    text = " ".join(str(arg) for arg in getattr(exc.orig, "args", ()))
    found = _NATIVE_NUMBER.search(text)
    if found is None:
        return None
    number = int(found.group(1))

    if number in (ERR_UNIQUE_CONSTRAINT, ERR_UNIQUE_INDEX):
        match = _UNIQUE_NAME.search(text)
        return DbViolation(ViolationKind.UNIQUE, number, match.group(1) if match else None)
    if number == ERR_CONSTRAINT:
        match = _CONSTRAINT_NAME.search(text)
        name = match.group(1) if match else None
        lowered = text.lower()
        if "foreign key constraint" in lowered or "reference constraint" in lowered:
            return DbViolation(ViolationKind.FOREIGN_KEY, number, name)
        if "check constraint" in lowered:
            return DbViolation(ViolationKind.CHECK, number, name)
        return DbViolation(ViolationKind.OTHER, number, name)
    if number >= 50000:
        return DbViolation(ViolationKind.CUSTOM, number, None)
    return DbViolation(ViolationKind.OTHER, number, None)


def find_db_error(exc: BaseException) -> DBAPIError | None:
    """Hata zincirinde (`raise ... from`) bir veritabanı hatası varsa onu döndürür."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, DBAPIError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def describe_db_error(exc: DBAPIError) -> str:
    """Log için GÜVENLİ özet: tür, SQLSTATE, SQL Server hata no ve kısıt adı (OBS-02).

    Sürücünün mesaj metni BİLEREK yazılmaz: SQL Server bazı hatalarda kullanıcının girdiği
    değeri metne geri koyar ("'x@y.com' yinelenen anahtar", "'...' int'e çevrilemedi").
    Kısıt adları şemaya aittir, kişisel veri değildir.
    """
    args = getattr(exc.orig, "args", ())
    first = args[0] if args else None
    sqlstate = first if isinstance(first, str) and len(first) == 5 else "?"
    violation = parse_db_error(exc)
    number = violation.number if violation else "?"
    constraint = violation.constraint if violation and violation.constraint else "-"
    return (
        f"{type(exc).__name__} ({type(exc.orig).__name__}) sqlstate={sqlstate} "
        f"native={number} constraint={constraint}"
    )


def translate_db_error(exc: BaseException) -> AppError | None:
    """Bilinen veritabanı hatasını `AppError`'a çevirir; bilinmiyorsa `None` (yeniden fırlat)."""
    violation = parse_db_error(exc)
    if violation is None:
        return None

    if violation.kind is ViolationKind.UNIQUE:
        if violation.constraint in SERVICE_HANDLED:
            return None
        rule = UNIQUE_RULES.get(violation.constraint or "", GENERIC_UNIQUE)
        details = [ErrorDetail(field=rule.field, rule=rule.rule)] if rule.field else None
        return AppError(rule.code, rule.message, details)

    if violation.kind is ViolationKind.FOREIGN_KEY:
        # Bileşik FK: başka tenant'ın (ya da olmayan) kaydına başvuru (ADR-05, AT-02).
        return AppError(
            ErrorCode.VALIDATION_ERROR,
            "Başvurulan kayıt bulunamadı.",
            [ErrorDetail(field="reference", rule="not_found")],
        )

    if violation.kind is ViolationKind.CHECK:
        return AppError(
            ErrorCode.VALIDATION_ERROR,
            "Girilen değer izin verilen kurallara uymuyor.",
            [ErrorDetail(field="value", rule="check")],
        )

    if violation.number == ERR_SERIES_UNAVAILABLE:
        return AppError(ErrorCode.SERIES_EXHAUSTED, "Koçan aralığı bitti ya da aktif seri yok.")

    # 50001 (transaction yok), trigger THROW'ları (50010/50011/50020/50030/50040) ve diğerleri:
    # bunlar kullanıcı hatası değil, kod hatasıdır. Çevrilmez; 500 olarak log'lanır.
    return None


@contextmanager
def translate_db_errors() -> Iterator[None]:
    """`with` bloğundaki bilinen DB hatasını `AppError`'a çevirir (bkz. modül açıklaması)."""
    try:
        yield
    except DBAPIError as exc:
        mapped = translate_db_error(exc)
        if mapped is None:
            raise
        raise mapped from exc
