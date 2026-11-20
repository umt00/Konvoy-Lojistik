"""Özet ekranı (dashboard) şemaları (P7). Para `Decimal`; `float` yok (ADR-13).

Her BÖLÜM kendi verisinin zaten gerektirdiği izinle korunur; izni olmayan role bölüm `null`
gelir (yeni izin yok). Tutarlar TRY, 2 ondalık. Kâr/zarar HESAPLANMAZ: fatura tutarı KDV HARİÇ
(ara toplam), gider tutarı KDV DAHİLDİR; ikisinin farkı yanıltıcı olurdu.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from app.core.money import Money


class JobsCard(BaseModel):
    """İşlerin durumu. Açık işler ŞU AN'ı, teslim/iptal ise DÖNEMİ gösterir."""

    draft: int = Field(description="Şu an taslak olan işler (tüm zamanlar).")
    dispatched: int = Field(
        description="Şu an yolda olan işler: irsaliyesi düzenlenmiş, teslim yok."
    )
    open_total: int = Field(description="`draft + dispatched`.")
    delivered_in_period: int = Field(
        description="Dönemde teslim edilen işler (teslim tarihine göre)."
    )
    cancelled_in_period: int = Field(description="Dönemde iptal edilen işler.")


class UnbilledCard(BaseModel):
    """Teslim edilmiş ama faturaya girmemiş işler (ŞU AN)."""

    ready_count: int = Field(description="Fiyatı ve müşterisi tam, faturaya hazır iş sayısı.")
    ready_total: Money = Field(description="Hazır işlerin fatura kalemi toplamı (KDV HARİÇ).")
    incomplete_count: int = Field(description="Fiyatı/müşterisi/miktarı eksik teslim edilmiş iş.")


class Debtor(BaseModel):
    party_id: int
    party_name: str
    balance: Money = Field(description="Borç − alacak; pozitif: müşteri bize borçlu.")


class DebtorsCard(BaseModel):
    top: list[Debtor] = Field(description="Bize en çok borcu olan müşteriler (en çok 5).")
    debtor_count: int = Field(description="Bakiyesi POZİTİF olan müşteri sayısı.")
    total_receivable: Money = Field(description="Pozitif bakiyelerin toplamı (alacağımız).")


class MonthPoint(BaseModel):
    month: str = Field(description="`YYYY-MM`.")
    invoiced: Money | None = Field(
        description="Düzenlenmiş faturaların ara toplamı (KDV HARİÇ). `null`: `invoice:read` yok."
    )
    invoice_count: int | None
    expenses: Money | None = Field(
        description="İptal edilmemiş giderler (KDV DAHİL). `null`: `expense:read` yok."
    )
    expense_count: int | None


class VehicleExpense(BaseModel):
    vehicle_id: int
    plate: str
    total: Money = Field(description="Dönemde iptal edilmemiş gider toplamı (KDV DAHİL).")
    count: int


class DashboardSummary(BaseModel):
    currency: str = "TRY"
    months: int = Field(description="Dönemdeki ay sayısı (bu ay DAHİL).")
    date_from: date = Field(description="Dönemin ilk günü.")
    date_to: date = Field(description="Dönemin son günü (bu ayın sonu).")
    jobs: JobsCard | None
    unbilled: UnbilledCard | None
    debtors: DebtorsCard | None
    monthly: list[MonthPoint] | None
    monthly_note: str | None = Field(
        description="Fatura (KDV hariç) ile gider (KDV dahil) KARŞILAŞTIRILAMAZ; kâr hesaplanmaz."
    )
    vehicle_expenses: list[VehicleExpense] | None = Field(
        description="Dönemde en çok gider yapan araçlar (en çok 10)."
    )
