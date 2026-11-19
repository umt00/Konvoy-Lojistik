"""Kart başvurularını (firma, araç, şoför) doğrulama: master_data modülünün dışa açık API'si.

ADR-06 modüllerin birbirinin repository'sini değil service'ini çağırmasını ister. Ama bu projede
service metodu kendi transaction'ını açar (`session.begin()`, ADR-07) ve transaction İÇ İÇE
açılamaz. Bu yüzden sefer/irsaliye/fatura servisleri, KENDİ transaction'ları içinde, master_data
modülünün bu sınıfını çağırır: kartlara erişim ve kurallar (aktif mi, rolü uyuyor mu) master_data'da
kalır, çağıran modül kart tablolarına dokunmaz.

Hata biçimi: kayıt yok / başka şirketin / pasif / yanlış rol aynı 422 ailesidir (AT-02): istek
gövdesindeki bir kimlik geçersizdir, URL'deki kaynak değil. "Başka şirketin" ile "yok" ayrılmaz.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy.orm import Session

from app.core.envelope import ErrorDetail
from app.core.errors import AppError, ErrorCode
from app.models.driver import Driver
from app.models.party import Party
from app.models.tenant import Tenant
from app.models.vehicle import Vehicle
from app.repositories.driver_repository import DriverRepository
from app.repositories.party_repository import PartyRepository
from app.repositories.tenant_repository import TenantProfileRepository
from app.repositories.vehicle_repository import VehicleRepository

PartyRole = Literal["customer", "shipper", "receiver"]
_ROLE_LABEL = {"customer": "müşteri", "shipper": "gönderen", "receiver": "alıcı"}


def _invalid(field: str, rule: str, message: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, message, [ErrorDetail(field=field, rule=rule)])


class MasterDataRefs:
    """Çağıranın AÇIK transaction'ı içinde çalışır; kendi transaction'ını açmaz."""

    def __init__(self, session: Session, tenant_id: int) -> None:
        self._tenants = TenantProfileRepository(session, tenant_id)
        self._parties = PartyRepository(session, tenant_id)
        self._vehicles = VehicleRepository(session, tenant_id)
        self._drivers = DriverRepository(session, tenant_id)

    def party(self, party_id: int, *, field: str, role: PartyRole) -> Party:
        party = self._parties.get(party_id)
        if party is None:
            raise _invalid(field, "not_found", "Seçilen firma bulunamadı.")
        if not party.is_active:
            raise _invalid(field, "inactive", f"'{party.name}' pasif; seçilemez.")
        has_role = {
            "customer": party.is_customer,
            "shipper": party.is_shipper,
            "receiver": party.is_receiver,
        }[role]
        if not has_role:
            raise _invalid(
                field,
                "party_role",
                f"'{party.name}' {_ROLE_LABEL[role]} olarak işaretli değil; "
                "firma kartını güncelleyin.",
            )
        return party

    def vehicle(self, vehicle_id: int, *, field: str = "vehicle_id") -> Vehicle:
        vehicle = self._vehicles.get(vehicle_id)
        if vehicle is None:
            raise _invalid(field, "not_found", "Seçilen araç bulunamadı.")
        if not vehicle.is_active:
            raise _invalid(field, "inactive", f"'{vehicle.plate_number}' plakalı araç pasif.")
        return vehicle

    def driver(self, driver_id: int, *, field: str = "driver_id") -> Driver:
        driver = self._drivers.get(driver_id)
        if driver is None:
            raise _invalid(field, "not_found", "Seçilen şoför bulunamadı.")
        if not driver.is_active:
            raise _invalid(field, "inactive", f"'{driver.full_name}' pasif; seçilemez.")
        return driver

    # ---- Doğrulamasız yükleme: snapshot ve ön koşul kontrolleri için (aktif mi vb. çağıran bakar)

    def load_carrier(self) -> Tenant | None:
        """Belgeyi düzenleyen şirket (taşıyıcı): unvan, vergi, adres."""
        return self._tenants.get()

    def load_party(self, party_id: int) -> Party | None:
        return self._parties.get(party_id)

    def matching_cards(
        self,
    ) -> tuple[
        list[tuple[int, str, bool, bool, bool]], list[tuple[int, str]], list[tuple[int, str]]
    ]:
        """AI eşleştirmesi için aktif firma/araç/şoför adları (yalnız id ve ad; TC kimlik YOK)."""
        return (
            self._parties.list_for_matching(),
            self._vehicles.list_for_matching(),
            self._drivers.list_for_matching(),
        )

    def load_party_for_update(self, party_id: int) -> Party | None:
        """Firma satırını kilitleyerek yükler (D9: açılış bakiyesi yarışı)."""
        return self._parties.get_for_update(party_id)

    def load_vehicle(self, vehicle_id: int) -> Vehicle | None:
        return self._vehicles.get(vehicle_id)

    def load_driver(self, driver_id: int) -> Driver | None:
        return self._drivers.get(driver_id)
