"""Demo veri üreticisi: `database/seeds/demo_seed.sql` dosyasını yazar (P8).

Neden betik, elle yazılmış SQL değil?
  * Tutarlılık: tutarlar `app.services.pricing`, irsaliye alanları `note_snapshot.build_snapshot` ile
    üretilir. Yani seed, uygulamanın kendi kurallarıyla hesaplanır; elle yazılmış bir rakam sapamaz.
  * Gerçek hayat: bozulan form, iptal edilip yeniden kesilen fatura, fiyatsız teslim, asgari tonaj,
    avans, açılış bakiyesi, pasif araç, kiralık araç... hepsi bilerek içeride.

Tarihler "yükleme günü"ne göredir (`@today`), seed hep "taze" görünür. Sefer/fatura numaralarındaki yıl
yükleme yılıdır (`@year`); uygulama da yeni numaraları bu yılla üretir.

Kullanım (backend/ klasöründen):
    python scripts/build_demo_seed.py            # dosyayı yeniden yazar
    python scripts/build_demo_seed.py --check    # dosya güncel mi? (değilse çıkış kodu 1)

Seed boş veritabanı ister (korumalı). Kullanıcılar PASİF ve kullanılamaz parolayla gelir; giriş için
`scripts/demo_users.py` ile parola verilip etkinleştirilir.
"""

# ruff: noqa: E501
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.money import q_money, q_qty
from app.models.driver import Driver
from app.models.location import District, Province
from app.models.party import Party
from app.models.tenant import Tenant
from app.models.transport_job import TransportJob
from app.models.vehicle import Vehicle
from app.services.note_snapshot import TEMPLATE_VERSION, build_snapshot
from app.services.pricing import (
    compute_totals,
    effective_withholding_rate,
    item_description,
    line_for_job,
)
from scripts.build_location_migration import District as SourceDistrict
from scripts.build_location_migration import read_source

OUT = Path(__file__).resolve().parents[2] / "database" / "seeds" / "demo_seed.sql"
UNUSABLE_HASH = "!demo-user-not-activated"  # Argon2 biçiminde değil: giriş imkânsız

# İl/ilçe referans listesi (migration 024 ile aynı kaynak): (il, ilçe) adı -> kayıt.
DISTRICTS: dict[int, SourceDistrict] = {row.code: row for row in read_source()}
PLACES: dict[tuple[str, str], SourceDistrict] = {
    (row.province_name, row.name): row for row in DISTRICTS.values()
}


class D:
    """Bugünden `n` gün ÖNCE (negatif = gelecek). SQL ifadesi olarak yazılır."""

    def __init__(self, n: int) -> None:
        self.n = n

    def sql(self) -> str:
        return f"DATEADD(DAY, {-self.n}, @today)"

    def at(self, hour: int, minute: int = 0) -> T:
        return T(self.n, hour * 60 + minute)

    def real(self) -> date:
        return date(2000, 1, 1)  # yalnızca snapshot hesabı için; çıktıya yazılmaz


class T:
    """Bugünden `n` gün önce, günün `minutes`. dakikası (DATETIME2(0))."""

    def __init__(self, n: int, minutes: int) -> None:
        self.n, self.minutes = n, minutes

    def sql(self) -> str:
        return f"DATEADD(MINUTE, {self.minutes}, CAST(DATEADD(DAY, {-self.n}, @today) AS DATETIME2(0)))"


class YearNo:
    """`<önek>-<yükleme yılı>-<sıra>`: yıl SQL'de `@year` ile (yükleme gününe göre) üretilir."""

    def __init__(self, prefix: str, seq: int, width: int) -> None:
        self.prefix, self.seq, self.width = prefix, seq, width

    def sql(self) -> str:
        return f"N'{self.prefix}-' + CAST(@year AS NVARCHAR(4)) + N'-{self.seq:0{self.width}d}'"


class Raw:
    """Olduğu gibi yazılan SQL ifadesi."""

    def __init__(self, expr: str) -> None:
        self.expr = expr

    def sql(self) -> str:
        return self.expr


def cat(*parts: Any) -> Raw:
    """Metin ve `YearNo` parçalarını SQL'de birleştirir (ör. "F-<yıl>-0001 numaralı fatura")."""
    return Raw(" + ".join(p.sql() if hasattr(p, "sql") else lit(p) for p in parts))


def lit(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (D, T, YearNo, Raw)):
        return v.sql()
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, Decimal)):
        return str(v)
    return "N'" + str(v).replace("'", "''") + "'"


@dataclass
class Seed:
    out: list[str] = field(default_factory=list)
    ids: dict[str, int] = field(default_factory=dict)

    def nid(self, table: str) -> int:
        self.ids[table] = self.ids.get(table, 0) + 1
        return self.ids[table]

    def raw(self, text: str = "") -> None:
        self.out.append(text)

    def insert(self, table: str, row: dict[str, Any], identity: bool = True) -> None:
        cols = ", ".join(row)
        vals = ", ".join(lit(v) for v in row.values())
        if identity:
            self.out.append(f"SET IDENTITY_INSERT dbo.{table} ON;")
        self.out.append(f"INSERT INTO dbo.{table} ({cols}) VALUES ({vals});")
        if identity:
            self.out.append(f"SET IDENTITY_INSERT dbo.{table} OFF;")

    def update(self, table: str, sets: dict[str, Any], where: str) -> None:
        body = ", ".join(f"{k} = {lit(v)}" for k, v in sets.items())
        self.out.append(f"UPDATE dbo.{table} SET {body} WHERE {where};")


S = Seed()


def new(table: str, row: dict[str, Any]) -> dict[str, Any]:
    row = {"id": S.nid(table), **row}
    S.insert(table, row)
    return row


@dataclass
class TenantCtx:
    id: int
    row: dict[str, Any]
    admin: int = 0
    operator: int = 0
    finance: int = 0
    job_seq: int = 0
    inv_seq: int = 0
    seq_by_series: dict[int, int] = field(default_factory=dict)
    daily: dict[int, int] = field(default_factory=dict)  # kaç gün önce -> o gün verilen son "Sıra"
    jobs: dict[int, dict[str, Any]] = field(default_factory=dict)
    parties: dict[int, dict[str, Any]] = field(default_factory=dict)
    vehicles: dict[int, dict[str, Any]] = field(default_factory=dict)
    drivers: dict[int, dict[str, Any]] = field(default_factory=dict)


def tx(t: TenantCtx, **kw: Any) -> dict[str, Any]:
    return {"tenant_id": t.id, **kw}


def mk_tenant(
    code: str,
    title: str,
    office: str,
    vkn: str,
    address: str,
    phone: str,
    *,
    limits: tuple[int | None, int | None, bool] = (None, None, True),
) -> TenantCtx:
    row = {
        "code": code,
        "title": title,
        "tax_office": office,
        "tax_number": vkn,
        "address": address,
        "phone": phone,
        "default_vat_rate": Decimal("0.2000"),
        "default_withholding_rate": Decimal("0.2000"),
        "is_active": True,
        "max_users": limits[0],
        "max_admins": limits[1],
        "ai_enabled": limits[2],
        "created_at": T(90, 600),
    }
    r = new("tenants", row)
    return TenantCtx(id=r["id"], row=r)


def mk_users(t: TenantCtx, domain: str, who: list[tuple[str, str, str]]) -> None:
    for role, name, key in who:
        r = new(
            "users",
            tx(
                t,
                email=f"demo.{key}@{domain}",
                password_hash=UNUSABLE_HASH,
                full_name=name,
                role=role,
                is_active=False,
                created_at=T(90, 610),
            ),
        )
        if role == "ADMIN":
            t.admin = r["id"]
        elif role == "OPERATOR":
            t.operator = r["id"]
        elif role == "FINANCE":
            t.finance = r["id"]


def mk_party(
    t: TenantCtx,
    name: str,
    vkn: str | None,
    office: str | None,
    addr: str | None,
    place: tuple[str, str] | None,  # (il, ilçe), listedeki adlarla
    phone: str | None,
    email: str | None,
    *,
    customer: bool = False,
    shipper: bool = False,
    receiver: bool = False,
    wh: bool = True,
    active: bool = True,
) -> int:
    r = new(
        "parties",
        tx(
            t,
            name=name,
            tax_office=office,
            tax_number=vkn,
            address=addr,
            province_code=PLACES[place].province_code if place else None,
            district_id=PLACES[place].code if place else None,
            phone=phone,
            email=email,
            is_customer=customer,
            is_shipper=shipper,
            is_receiver=receiver,
            withholding_applies=wh,
            is_active=active,
            created_at=T(89, 600),
            created_by=t.admin,
        ),
    )
    t.parties[r["id"]] = r
    return int(r["id"])


def mk_vehicle(
    t: TenantCtx,
    plate: str,
    vtype: str,
    own: str,
    trailer: str | None,
    owner: str | None = None,
    active: bool = True,
) -> int:
    r = new(
        "vehicles",
        tx(
            t,
            plate_number=plate,
            vehicle_type=vtype,
            ownership_type=own,
            default_trailer_plate=trailer,
            owner_title=owner,
            is_active=active,
            created_at=T(89, 620),
            created_by=t.admin,
        ),
    )
    t.vehicles[r["id"]] = r
    return int(r["id"])


def mk_driver(
    t: TenantCtx, name: str, phone: str | None, ident: str | None = None, active: bool = True
) -> int:
    r = new(
        "drivers",
        tx(
            t,
            full_name=name,
            identity_number=ident,
            phone=phone,
            is_active=active,
            created_at=T(89, 630),
            created_by=t.admin,
        ),
    )
    t.drivers[r["id"]] = r
    return int(r["id"])


def mk_series(
    t: TenantCtx, code: str, start: int, end: int, nxt: int, desc: str, active: bool
) -> dict[str, Any]:
    return new(
        "note_series",
        tx(
            t,
            series_code=code,
            start_number=start,
            end_number=end,
            next_number=nxt,
            number_width=6,
            description=desc,
            is_active=active,
            created_at=T(88, 600),
            created_by=t.admin,
        ),
    )


@dataclass
class JobSpec:
    cust: int | None
    shipper: int | None
    receiver: int | None
    vehicle: int | None
    driver: int | None
    cargo: str | None
    qty: str | None
    unit: str | None
    ptype: str
    price: str | None
    day: int
    state: str  # DRAFT | DISPATCHED | DELIVERED | CANCELLED
    origin: str | None = None
    dest: str | None = None
    billable: str | None = None
    trailer: str | None = None
    ref: str | None = None
    notes: str | None = None
    product: str | None = None
    delivered_after_days: int = 1
    cancel_reason: str | None = None


def mk_job(t: TenantCtx, sp: JobSpec) -> dict[str, Any]:
    t.job_seq += 1
    delivered = sp.state == "DELIVERED"
    row = tx(
        t,
        job_number=YearNo("S", t.job_seq, 6),
        customer_id=sp.cust,
        shipper_id=sp.shipper,
        receiver_id=sp.receiver,
        origin_address=sp.origin,
        destination_address=sp.dest,
        vehicle_id=sp.vehicle,
        trailer_plate=sp.trailer,
        driver_id=sp.driver,
        cargo_description=sp.cargo,
        actual_quantity=Decimal(sp.qty) if sp.qty else None,
        unit=sp.unit,
        product_code=sp.product,
        price_type=sp.ptype,
        billable_quantity=Decimal(sp.billable) if sp.billable else None,
        unit_price=Decimal(sp.price) if sp.price else None,
        currency="TRY",
        shipper_waybill_ref=sp.ref,
        planned_date=D(sp.day),
        delivered_at=D(sp.day - sp.delivered_after_days).at(16, 30) if delivered else None,
        execution_status=sp.state,
        invoicing_status="UNBILLED",
        cancel_reason=sp.cancel_reason,
        notes=sp.notes,
        created_at=D(sp.day + 1).at(9, 15),
        created_by=t.operator,
    )
    row = {"id": S.nid("transport_jobs"), **row}
    S.insert("transport_jobs", row)
    t.jobs[row["id"]] = row
    return row


@dataclass
class NoteSpec:
    job: dict[str, Any]
    day: int  # düzenleme günü (kaç gün önce)
    prints: int = 0
    cancel: tuple[str, str | None, int] | None = None  # (kod, metin, kaç gün önce)
    minute: int = 600


NOTES: dict[int, list[NoteSpec]] = {}
NOTE_BY_JOB: dict[int, dict[str, Any]] = {}  # job_id -> AKTİF irsaliye satırı
ALL_NOTES: list[tuple[TenantCtx, dict[str, Any], NoteSpec]] = []


def model_of(cls: Any, row: dict[str, Any]) -> Any:
    cols = {k: v for k, v in row.items() if k != "id"}
    obj = cls(**cols)
    obj.id = row["id"]
    return obj


def party_model(row: dict[str, Any]) -> Party:
    """Snapshot için firma nesnesi; il/ilçe adları referans listesinden bağlanır."""
    party: Party = model_of(Party, row)
    if row["district_id"] is not None:
        source = DISTRICTS[row["district_id"]]
        party.province = Province(code=source.province_code, name=source.province_name)
        party.district = District(
            id=source.code, province_code=source.province_code, name=source.name
        )
    return party


def mk_notes(t: TenantCtx, series: dict[str, Any], specs: list[NoteSpec]) -> None:
    """Koçan numaralarını düzenleme sırasına göre (eski → yeni) dağıtır, satırları yazar."""
    ordered = sorted(specs, key=lambda s: (-s.day, s.minute))
    carrier = model_of(Tenant, t.row)
    for sp in ordered:
        seq = series["next_number"]
        series["next_number"] += 1
        job = sp.job
        ss = build_snapshot(
            carrier=carrier,
            job=model_of(TransportJob, job),
            shipper=party_model(t.parties[job["shipper_id"]]),
            receiver=party_model(t.parties[job["receiver_id"]]),
            vehicle=model_of(Vehicle, t.vehicles[job["vehicle_id"]]),
            driver=model_of(Driver, t.drivers[job["driver_id"]]),
            dispatch_date=date(2000, 1, 1),
        )
        ss["ss_dispatch_date"] = D(sp.day)
        issued_at = D(sp.day).at(sp.minute // 60, sp.minute % 60)
        row: dict[str, Any] = {
            "id": S.nid("transport_notes"),
            "tenant_id": t.id,
            "job_id": job["id"],
            "series_id": series["id"],
            "series_code": series["series_code"],
            "sequence_number": seq,
            "document_number": f"{series['series_code']}-{seq:0{series['number_width']}d}",
            "status": "CANCELLED" if sp.cancel else "ISSUED",
            "issue_date": D(sp.day),
            "daily_sequence": t.daily.get(sp.day, 0) + 1,
            "issued_at": issued_at,
            "issued_by": t.operator,
            "print_count": sp.prints,
            "last_printed_at": D(sp.day).at(sp.minute // 60, sp.minute % 60 + 20)
            if sp.prints
            else None,
            "last_printed_by": t.operator if sp.prints else None,
            "cancel_reason_code": sp.cancel[0] if sp.cancel else None,
            "cancel_reason_text": sp.cancel[1] if sp.cancel else None,
            "cancelled_at": D(sp.cancel[2]).at(11, 0) if sp.cancel else None,
            "cancelled_by": t.operator if sp.cancel else None,
            "template_version": TEMPLATE_VERSION,
            **ss,
            "created_at": issued_at,
            "created_by": t.operator,
        }
        t.daily[sp.day] = int(row["daily_sequence"])
        S.insert("transport_notes", row)
        ev = S.nid("transport_note_events")
        evs: list[tuple[str, T, str | None]] = [("ISSUED", issued_at, None)]
        for i in range(sp.prints):
            evs.append(
                (
                    "PRINTED" if i == 0 else "REPRINTED",
                    D(sp.day).at(sp.minute // 60, sp.minute % 60 + 20 + i),
                    None,
                )
            )
        if sp.cancel:
            evs.append(("CANCELLED", D(sp.cancel[2]).at(11, 0), sp.cancel[0]))
        for k, (etype, when, detail) in enumerate(evs):
            S.insert(
                "transport_note_events",
                {
                    "id": ev if k == 0 else S.nid("transport_note_events"),
                    "tenant_id": t.id,
                    "note_id": row["id"],
                    "event_type": etype,
                    "user_id": t.operator,
                    "occurred_at": when,
                    "detail": detail,
                },
            )
        if not sp.cancel:
            NOTE_BY_JOB[job["id"]] = row
        ALL_NOTES.append((t, row, sp))
    for day, last in sorted(t.daily.items(), reverse=True):
        S.insert(
            "note_daily_counters",
            {"tenant_id": t.id, "issue_date": D(day), "next_value": last + 1},
            identity=False,
        )


def finish_series(series: dict[str, Any]) -> None:
    S.update("note_series", {"next_number": series["next_number"]}, f"id = {series['id']}")


def mk_invoice(
    t: TenantCtx,
    customer: int,
    jobs: list[dict[str, Any]],
    inv_day: int,
    final: str,
    *,
    issue_day: int | None = None,
    cancel_day: int | None = None,
    cancel_reason: str | None = None,
    ext_no: str | None = None,
) -> dict[str, Any]:
    """DRAFT yazar, kalemleri ekler, sonra durumu ilerletir (trigger kuralları gereği)."""
    t.inv_seq += 1
    number = YearNo("F", t.inv_seq, 4)
    party = t.parties[customer]
    wh = effective_withholding_rate(
        bool(party["withholding_applies"]), t.row["default_withholding_rate"]
    )
    lines = []
    for j in jobs:
        lines.append(
            line_for_job(
                price_type=j["price_type"],
                actual_quantity=j["actual_quantity"],
                billable_quantity=j["billable_quantity"],
                unit=j["unit"],
                unit_price=j["unit_price"],
            )
        )
    totals = compute_totals([ln.total for ln in lines], t.row["default_vat_rate"], wh)
    inv_id = S.nid("invoices")
    created = D(inv_day).at(14, 0)
    S.insert(
        "invoices",
        {
            "id": inv_id,
            "tenant_id": t.id,
            "customer_id": customer,
            "invoice_number": number,
            "external_invoice_number": None,
            "invoice_date": D(inv_day),
            "period_start": None,
            "period_end": None,
            "currency": "TRY",
            "subtotal": totals.subtotal,
            "vat_rate": t.row["default_vat_rate"],
            "vat_amount": totals.vat_amount,
            "withholding_rate": wh,
            "withholding_amount": totals.withholding_amount,
            "grand_total": totals.grand_total,
            "payable_total": totals.payable_total,
            "status": "DRAFT",
            "created_at": created,
            "created_by": t.finance,
        },
    )
    item_ids = []
    for j, ln in zip(jobs, lines, strict=True):
        note = NOTE_BY_JOB[j["id"]]
        iid = S.nid("invoice_items")
        item_ids.append(iid)
        S.insert(
            "invoice_items",
            {
                "id": iid,
                "tenant_id": t.id,
                "invoice_id": inv_id,
                "transport_note_id": note["id"],
                "job_id": j["id"],
                "ss_description": item_description(
                    note["document_number"],
                    j["origin_address"],
                    j["destination_address"],
                    j["cargo_description"],
                ),
                "ss_quantity": q_qty(ln.quantity),
                "ss_unit": ln.unit,
                "ss_unit_price": q_money(ln.unit_price),
                "line_total": q_money(ln.total),
                "is_active": True,
                "created_at": created,
                "created_by": t.finance,
            },
        )
    inv = {"id": inv_id, "payable": totals.payable_total, "number": number, "customer": customer}
    if final == "DRAFT":
        return inv
    issued = D(issue_day if issue_day is not None else inv_day).at(15, 0)
    S.update(
        "invoices",
        {"status": "ISSUED", "issued_at": issued, "external_invoice_number": ext_no},
        f"id = {inv_id}",
    )
    for j in jobs:
        S.update("transport_jobs", {"invoicing_status": "INVOICED"}, f"id = {j['id']}")
        j["invoicing_status"] = "INVOICED"
    ledger(
        t,
        customer,
        "INVOICE",
        D(inv_day),
        debit=totals.payable_total,
        inv=inv_id,
        desc=cat(number, " numaralı fatura"),
        at=issued,
        var="@led_inv",
    )
    if final == "CANCELLED":
        cd = cancel_day if cancel_day is not None else inv_day
        at = D(cd).at(10, 0)
        for j in jobs:
            S.update("transport_jobs", {"invoicing_status": "UNBILLED"}, f"id = {j['id']}")
            j["invoicing_status"] = "UNBILLED"
        ledger(
            t,
            customer,
            "REVERSAL",
            D(cd),
            credit=totals.payable_total,
            inv=inv_id,
            desc=cat(number, " numaralı fatura iptali"),
            at=at,
            reversal_of="@led_inv",
        )
        S.update("invoice_items", {"is_active": False}, f"invoice_id = {inv_id}")
        S.update(
            "invoices",
            {"status": "CANCELLED", "cancelled_at": at, "cancel_reason": cancel_reason},
            f"id = {inv_id}",
        )
    return inv


def ledger(
    t: TenantCtx,
    party: int,
    etype: str,
    day: D,
    *,
    debit: Decimal = Decimal(0),
    credit: Decimal = Decimal(0),
    inv: int | None = None,
    desc: str | Raw | None = None,
    method: str | None = None,
    ref: str | None = None,
    at: T | None = None,
    var: str | None = None,
    reversal_of: str | None = None,
) -> None:
    cols = {
        "tenant_id": t.id,
        "party_id": party,
        "entry_type": etype,
        "invoice_id": inv,
        "entry_date": day,
        "debit": q_money(debit),
        "credit": q_money(credit),
        "currency": "TRY",
        "payment_method": method,
        "document_reference": ref,
        "description": desc,
        "created_at": at or day.at(12, 0),
        "created_by": t.finance,
    }
    names = [
        "tenant_id",
        "party_id",
        "entry_type",
        "invoice_id",
        "reversal_of_id",
        "entry_date",
        "debit",
        "credit",
        "currency",
        "payment_method",
        "document_reference",
        "description",
        "created_at",
        "created_by",
    ]
    vals = []
    for n in names:
        if n == "reversal_of_id":
            vals.append(reversal_of or "NULL")
        else:
            vals.append(lit(cols[n]))
    S.out.append(f"INSERT INTO dbo.ledger_entries ({', '.join(names)}) VALUES ({', '.join(vals)});")
    if var:
        S.out.append(f"SET {var} = SCOPE_IDENTITY();")


def expense(
    t: TenantCtx,
    vehicle: int,
    etype: str,
    amount: str,
    day: int,
    *,
    job: int | None = None,
    ref: str | None = None,
    desc: str | None = None,
    cancelled: bool = False,
) -> None:
    S.out.append(
        "INSERT INTO dbo.expenses (tenant_id, vehicle_id, job_id, expense_type, amount, currency, "
        "expense_date, document_reference, description, is_cancelled, created_at, created_by) VALUES "
        f"({t.id}, {vehicle}, {lit(job)}, {lit(etype)}, {Decimal(amount)}, N'TRY', {D(day).sql()}, "
        f"{lit(ref)}, {lit(desc)}, {lit(cancelled)}, {D(day).at(18, 0).sql()}, {t.finance});"
    )


def counters(t: TenantCtx) -> None:
    for ctype, nxt in (("JOB", t.job_seq + 1), ("INVOICE", t.inv_seq + 1)):
        S.insert(
            "document_counters",
            {"tenant_id": t.id, "counter_type": ctype, "year": Raw("@year"), "next_value": nxt},
            identity=False,
        )


# ---------------------------------------------------------------------------------------------
# SENARYO 1: Anadolu Çimento Nakliyat (dolu, gerçekçi hatalarla)
# ---------------------------------------------------------------------------------------------
def anadolu() -> None:
    t = mk_tenant(
        "ANADOLU",
        "Anadolu Çimento Nakliyat A.Ş.",
        "Gebze",
        "1234567890",
        "Çerkeşli OSB Mah. 4. Cad. No:12 Dilovası/Kocaeli",
        "0262 555 01 01",
        limits=(10, 2, True),  # demo paketi: 10 kullanıcı, 2 yönetici, AI açık
    )
    mk_users(
        t,
        "anadolu.example",
        [
            ("ADMIN", "Demo Yönetici", "admin"),
            ("OPERATOR", "Demo Operatör", "operator"),
            ("FINANCE", "Demo Muhasebe", "finance"),
            ("DISPATCHER", "Demo Sevkiyatçı", "dispatcher"),
            ("VIEWER", "Demo İzleyici", "viewer"),
        ],
    )

    marmara = mk_party(
        t,
        "Marmara Yapı Malzemeleri A.Ş.",
        "2345678901",
        "Bostancı",
        "Barbaros Mah. Yapı Sk. No:8",
        ("İstanbul", "Ataşehir"),
        "0216 555 02 02",
        "muhasebe@marmara-yapi.example",
        customer=True,
        receiver=True,
    )
    kuzey = mk_party(
        t,
        "Kuzey Hazır Beton Ltd. Şti.",
        "3456789012",
        "Çorlu",
        "Sanayi Cad. No:45",
        ("Tekirdağ", "Çorlu"),
        "0282 555 03 03",
        "finans@kuzeybeton.example",
        customer=True,
        receiver=True,
        wh=False,
    )
    akdeniz = mk_party(
        t,
        "Akdeniz İnşaat Taahhüt A.Ş.",
        "4567890123",
        "Seyhan",
        "Turhan Cemal Beriker Blv. No:101",
        ("Adana", "Seyhan"),
        None,
        None,
        customer=True,
        receiver=True,
    )
    trakya = mk_party(
        t,
        "Trakya Çimento Fabrikası A.Ş.",
        "5678901234",
        "Lüleburgaz",
        "Fabrika Yolu 3. Km",
        ("Kırklareli", "Lüleburgaz"),
        "0288 555 04 04",
        None,
        shipper=True,
    )
    agrega = mk_party(
        t,
        "Gebze Kum ve Agrega San. Tic. Ltd. Şti.",
        "6789012345",
        "Gebze",
        "Taşocakları Mevkii",
        ("Kocaeli", "Gebze"),
        "0262 555 05 05",
        None,
        shipper=True,
    )
    ankara = mk_party(
        t,
        "Ankara Yol Yapım Şantiyesi",
        None,
        None,
        "Eskişehir Yolu 18. Km",
        ("Ankara", "Çankaya"),
        None,
        None,
        receiver=True,
    )
    mk_party(
        t,
        "Eski Müşteri Nakliyat Ltd. Şti.",
        "7890123456",
        "Kadıköy",
        "Moda Cad. No:5",
        ("İstanbul", "Kadıköy"),
        None,
        None,
        customer=True,
        active=False,
    )

    v1 = mk_vehicle(t, "41ABC101", "TRACTOR", "OWNED", "41DR2001")
    v2 = mk_vehicle(t, "41ABC102", "TRACTOR", "OWNED", "41DR2002")
    v3 = mk_vehicle(t, "41KM303", "TRUCK", "OWNED", None)
    v4 = mk_vehicle(
        t, "34KRL404", "TRACTOR", "LEASED", "34DR4004", owner="Demir Nakliyat (taşeron)"
    )
    v5 = mk_vehicle(t, "41OLD505", "TRUCK", "OWNED", None, active=False)
    d1 = mk_driver(t, "Hasan Yılmaz", "0532 555 10 01", "12345678950")
    d2 = mk_driver(t, "Mehmet Kaya", "0533 555 10 02")
    d3 = mk_driver(t, "Ali Demirci", None)
    d4 = mk_driver(t, "Osman Çelik (taşeron şoförü)", "0535 555 10 04")
    mk_driver(t, "Ayrılmış Şoför", None, active=False)

    old = mk_series(t, "A", 1151, 1200, 1201, "Biten koçan (tamamı kullanıldı)", False)
    cur = mk_series(t, "A", 1201, 1225, 1201, "Güncel koçan 12", True)
    del old

    tr_org = "Trakya Çimento Fabrikası, Lüleburgaz/Kırklareli"
    gb_org = "Gebze Agrega Ocağı, Gebze/Kocaeli"
    cim = "Portland Çimento (dökme)"

    def job(**kw: Any) -> dict[str, Any]:
        return mk_job(t, JobSpec(**kw))

    j1 = job(
        cust=marmara,
        shipper=trakya,
        receiver=marmara,
        vehicle=v1,
        driver=d1,
        cargo=cim,
        qty="26.250",
        unit="TON",
        ptype="PER_UNIT",
        price="1450.00",
        day=44,
        state="DELIVERED",
        origin=tr_org,
        dest="Ataşehir/İstanbul şantiyesi",
        trailer="41DR2001",
        ref="FSI-90412",
    )
    j2 = job(
        cust=marmara,
        shipper=trakya,
        receiver=marmara,
        vehicle=v2,
        driver=d2,
        cargo=cim,
        qty="25.800",
        unit="TON",
        ptype="PER_UNIT",
        price="1450.00",
        day=43,
        state="DELIVERED",
        origin=tr_org,
        dest="Ataşehir/İstanbul şantiyesi",
        trailer="41DR2002",
        ref="FSI-90433",
    )
    j3 = job(
        cust=marmara,
        shipper=agrega,
        receiver=marmara,
        vehicle=v3,
        driver=d3,
        cargo="Kum (0-4 mm)",
        qty="30.100",
        unit="TON",
        ptype="PER_UNIT",
        price="320.00",
        day=42,
        state="DELIVERED",
        origin=gb_org,
        dest="Ataşehir/İstanbul şantiyesi",
    )
    j4 = job(
        cust=marmara,
        shipper=trakya,
        receiver=ankara,
        vehicle=v1,
        driver=d1,
        cargo=cim,
        qty="26.000",
        unit="TON",
        ptype="PER_UNIT",
        price="1450.00",
        day=41,
        state="DELIVERED",
        origin=tr_org,
        dest="Eskişehir Yolu 18. Km, Ankara",
        trailer="41DR2001",
        notes="Şantiye girişinde kantar var",
    )
    j5 = job(
        cust=marmara,
        shipper=agrega,
        receiver=marmara,
        vehicle=v3,
        driver=d3,
        cargo="Mıcır",
        qty="28.400",
        unit="TON",
        ptype="PER_UNIT",
        price="340.00",
        day=36,
        state="DELIVERED",
        origin=gb_org,
        dest="Ataşehir/İstanbul şantiyesi",
    )
    j6 = job(
        cust=marmara,
        shipper=trakya,
        receiver=marmara,
        vehicle=v4,
        driver=d4,
        cargo=cim,
        qty="24.500",
        unit="TON",
        ptype="PER_TRIP",
        price="42000.00",
        day=35,
        state="DELIVERED",
        origin=tr_org,
        dest="Ataşehir/İstanbul şantiyesi",
        trailer="34DR4004",
        notes="Kiralık araç, sefer başı sabit bedel",
    )
    j7 = job(
        cust=kuzey,
        shipper=agrega,
        receiver=kuzey,
        vehicle=v2,
        driver=d2,
        cargo="Beton agregası",
        qty="29.000",
        unit="TON",
        ptype="PER_UNIT",
        price="310.00",
        day=34,
        state="DELIVERED",
        origin=gb_org,
        dest="Çorlu/Tekirdağ santral",
        trailer="41DR2002",
    )
    j8 = job(
        cust=kuzey,
        shipper=agrega,
        receiver=kuzey,
        vehicle=v2,
        driver=d2,
        cargo="Beton agregası",
        qty="28.700",
        unit="TON",
        ptype="PER_UNIT",
        price="310.00",
        day=33,
        state="DELIVERED",
        origin=gb_org,
        dest="Çorlu/Tekirdağ santral",
        trailer="41DR2002",
    )
    j9 = job(
        cust=kuzey,
        shipper=agrega,
        receiver=kuzey,
        vehicle=v3,
        driver=d3,
        cargo="Beton agregası",
        qty="30.000",
        unit="TON",
        ptype="PER_UNIT",
        price="310.00",
        day=32,
        state="DELIVERED",
        origin=gb_org,
        dest="Çorlu/Tekirdağ santral",
    )
    j10 = job(
        cust=akdeniz,
        shipper=trakya,
        receiver=akdeniz,
        vehicle=v1,
        driver=d1,
        cargo=cim,
        qty="26.700",
        unit="TON",
        ptype="PER_UNIT",
        price="1480.00",
        day=27,
        state="DELIVERED",
        origin=tr_org,
        dest="Seyhan/Adana şantiyesi",
        trailer="41DR2001",
    )
    j11 = job(
        cust=akdeniz,
        shipper=trakya,
        receiver=akdeniz,
        vehicle=v3,
        driver=d3,
        cargo=cim,
        qty="27.100",
        unit="TON",
        ptype="PER_UNIT",
        price="1480.00",
        day=26,
        state="DELIVERED",
        origin=tr_org,
        dest="Seyhan/Adana şantiyesi",
        delivered_after_days=2,
    )
    j12 = job(
        cust=akdeniz,
        shipper=agrega,
        receiver=akdeniz,
        vehicle=v2,
        driver=d2,
        cargo="Kum (0-4 mm)",
        qty="31.000",
        unit="TON",
        ptype="PER_UNIT",
        price="330.00",
        day=22,
        state="DELIVERED",
        origin=gb_org,
        dest="Seyhan/Adana şantiyesi",
        trailer="41DR2002",
        delivered_after_days=2,
    )
    j13 = job(
        cust=akdeniz,
        shipper=trakya,
        receiver=akdeniz,
        vehicle=v1,
        driver=d1,
        cargo=cim,
        qty="26.000",
        billable="28.000",
        unit="TON",
        ptype="PER_UNIT",
        price="1480.00",
        day=18,
        state="DELIVERED",
        origin=tr_org,
        dest="Seyhan/Adana şantiyesi",
        trailer="41DR2001",
        delivered_after_days=2,
        notes="Asgari 28 ton üzerinden faturalanır (sözleşme)",
    )
    j14 = job(
        cust=akdeniz,
        shipper=agrega,
        receiver=akdeniz,
        vehicle=v3,
        driver=d3,
        cargo="Mıcır",
        qty="25.000",
        unit="TON",
        ptype="PER_UNIT",
        price=None,
        day=15,
        state="DELIVERED",
        origin=gb_org,
        dest="Seyhan/Adana şantiyesi",
        delivered_after_days=2,
        notes="Fiyat henüz netleşmedi",
    )
    j15 = job(
        cust=marmara,
        shipper=trakya,
        receiver=marmara,
        vehicle=v5,
        driver=d3,
        cargo="Çimento (paletli torba)",
        qty="22.000",
        unit="PALLET",
        ptype="PER_TRIP",
        price="18500.00",
        day=12,
        state="DELIVERED",
        origin=tr_org,
        dest="Ataşehir/İstanbul şantiyesi",
    )
    j16 = job(
        cust=marmara,
        shipper=trakya,
        receiver=marmara,
        vehicle=v1,
        driver=d1,
        cargo=cim,
        qty="26.400",
        unit="TON",
        ptype="PER_UNIT",
        price="1450.00",
        day=4,
        state="DISPATCHED",
        origin=tr_org,
        dest="Ataşehir/İstanbul şantiyesi",
        trailer="41DR2001",
    )
    j17 = job(
        cust=kuzey,
        shipper=agrega,
        receiver=kuzey,
        vehicle=v2,
        driver=d2,
        cargo="Beton agregası",
        qty="29.500",
        unit="TON",
        ptype="PER_UNIT",
        price="310.00",
        day=3,
        state="DISPATCHED",
        origin=gb_org,
        dest="Çorlu/Tekirdağ santral",
        trailer="41DR2002",
    )
    j18 = job(
        cust=akdeniz,
        shipper=trakya,
        receiver=akdeniz,
        vehicle=v4,
        driver=d4,
        cargo=cim,
        qty="27.460",
        unit="TON",
        ptype="PER_UNIT",
        price="1480.00",
        day=2,
        state="DISPATCHED",
        origin=tr_org,
        dest="Seyhan/Adana şantiyesi",
        trailer="34DR4004",
    )
    job(
        cust=marmara,
        shipper=trakya,
        receiver=marmara,
        vehicle=None,
        driver=None,
        cargo=cim,
        qty=None,
        unit="TON",
        ptype="PER_UNIT",
        price="1450.00",
        day=-1,
        state="DRAFT",
        notes="Araç ve şoför henüz belli değil",
    )
    job(
        cust=kuzey,
        shipper=agrega,
        receiver=kuzey,
        vehicle=v3,
        driver=d3,
        cargo="Beton agregası",
        qty="30.000",
        unit="TON",
        ptype="PER_UNIT",
        price="310.00",
        day=0,
        state="DRAFT",
        origin=gb_org,
        dest="Çorlu/Tekirdağ santral",
    )
    j21 = job(
        cust=akdeniz,
        shipper=trakya,
        receiver=akdeniz,
        vehicle=v1,
        driver=d1,
        cargo=cim,
        qty="26.000",
        unit="TON",
        ptype="PER_UNIT",
        price="1480.00",
        day=9,
        state="CANCELLED",
        origin=tr_org,
        dest="Seyhan/Adana şantiyesi",
        trailer="41DR2001",
        cancel_reason="Müşteri yüklemeyi iptal etti",
    )

    specs = [
        NoteSpec(j, j["planned_date"].n, prints=1)
        for j in (j1, j2, j3, j4, j5, j6, j7, j8, j9, j10, j11, j12, j13, j14, j15)
    ]
    specs[1].prints = 2  # kâğıt boş kaldı, yeniden basıldı
    specs += [
        NoteSpec(j16, 5, prints=0, cancel=("SPOILED_FORM", None, 5), minute=540),
        NoteSpec(j16, 4, prints=1, minute=560),
        NoteSpec(j17, 3, prints=2),
        NoteSpec(j18, 3, prints=0, cancel=("WRONG_DATA", None, 3), minute=700),
        NoteSpec(j18, 2, prints=1),
        NoteSpec(j21, 9, prints=1, cancel=("JOB_CANCELLED", None, 8)),
    ]
    mk_notes(t, cur, specs)
    finish_series(cur)

    S.raw("DECLARE @led_inv BIGINT;")
    # Faturalar: 1 düzenlendi + kısmen ödendi; 2 iptal (tarih hatalı) → 3 yeniden kesildi; 4 düzenlendi + tam ödendi;
    # 5 taslak (irsaliyeleri tutuyor).
    mk_invoice(t, marmara, [j1, j2, j3, j4], 38, "ISSUED", ext_no="ABC2026000000412")
    mk_invoice(
        t,
        marmara,
        [j5, j6],
        33,
        "CANCELLED",
        cancel_day=31,
        cancel_reason="Fatura tarihi hatalı girildi, yeniden kesilecek",
    )
    inv3 = mk_invoice(t, marmara, [j5, j6], 30, "ISSUED")
    inv4 = mk_invoice(t, kuzey, [j7, j8, j9], 28, "ISSUED")
    mk_invoice(t, akdeniz, [j10, j11], 3, "DRAFT")

    # Cari: açılış, avans, ödemeler
    ledger(
        t,
        akdeniz,
        "OPENING",
        D(60),
        debit=Decimal("18750.00"),
        desc="Açılış bakiyesi (eski sistemden)",
    )
    ledger(
        t,
        kuzey,
        "PAYMENT",
        D(40),
        credit=Decimal("5000.00"),
        method="BANK_TRANSFER",
        ref="DEKONT-7741",
        desc="Avans",
    )
    ledger(
        t,
        kuzey,
        "PAYMENT",
        D(20),
        credit=inv4["payable"] - Decimal("5000.00"),
        method="BANK_TRANSFER",
        ref="DEKONT-8120",
        desc=cat(inv4["number"], " bakiyesi"),
    )
    ledger(
        t,
        marmara,
        "PAYMENT",
        D(20),
        credit=(inv3["payable"] / 2).quantize(Decimal("0.01")),
        method="CHEQUE",
        ref="ÇEK-33017",
        desc=cat(inv3["number"], " kısmi ödeme"),
    )
    ledger(
        t,
        marmara,
        "PAYMENT",
        D(15),
        credit=Decimal("30000.00"),
        method="CASH",
        desc="Elden tahsilat",
    )

    # Giderler
    expense(t, v1, "FUEL", "8750.00", 44, job=j1["id"], ref="FIS-48211", desc="Mazot, Lüleburgaz")
    expense(t, v2, "TOLL", "640.50", 43, job=j2["id"], ref="HGS-9921")
    expense(t, v3, "DRIVER_ADVANCE", "1500.00", 42, job=j3["id"], desc="Şoför harcırahı")
    expense(t, v1, "MAINTENANCE", "4200.00", 30, desc="Yağ ve filtre bakımı")
    expense(t, v4, "REPAIR", "12800.00", 24, desc="Kampana değişimi", cancelled=True)
    expense(t, v4, "REPAIR", "12800.00", 24, ref="SRV-2210", desc="Kampana değişimi")
    expense(
        t,
        v2,
        "FUEL",
        "9100.00",
        27,
        job=j10["id"],
        ref="FIS-48977",
        desc="Yanlış araca girilmiş olabilir (sefer aracı 41ABC101)",
    )
    expense(t, v1, "TIRE", "26400.00", 14, ref="LAS-0099", desc="2 adet çekici lastiği")
    counters(t)


# ---------------------------------------------------------------------------------------------
# SENARYO 2: Ege Lojistik (küçük; tenant izolasyonu ve çoklu aktif koçan)
# ---------------------------------------------------------------------------------------------
def ege() -> None:
    t = mk_tenant(
        "EGE",
        "Ege Lojistik Taşımacılık Ltd. Şti.",
        "Konak",
        "8901234567",
        "Atatürk Cad. No:77 Konak/İzmir",
        "0232 555 06 06",
        limits=(3, 1, False),  # küçük paket; AI bu firmada kapalı (firma bazlı anahtar gösterimi)
    )
    mk_users(
        t,
        "ege.example",
        [("ADMIN", "Ege Yönetici", "admin"), ("OPERATOR", "Ege Operatör", "operator")],
    )
    t.finance = t.admin
    mobilya = mk_party(
        t,
        "Karşıyaka Mobilya A.Ş.",
        "9012345678",
        "Karşıyaka",
        "Sanayi Sitesi 5. Blok",
        ("İzmir", "Karşıyaka"),
        "0232 555 07 07",
        "odeme@karsiyaka-mobilya.example",
        customer=True,
        shipper=True,
    )
    depo = mk_party(
        t,
        "Bursa Merkez Depo",
        None,
        None,
        "Nilüfer OSB",
        ("Bursa", "Nilüfer"),
        None,
        None,
        receiver=True,
    )
    v1 = mk_vehicle(t, "35EGE101", "TRUCK", "OWNED", None)
    mk_vehicle(t, "35EGE102", "TRACTOR", "LEASED", "35TR2002", owner="Kuzey Taşımacılık")
    d1 = mk_driver(t, "Kemal Arslan", "0536 555 11 01")
    mk_driver(t, "Selim Aydın", None)
    e = mk_series(t, "E", 1, 50, 1, "Ana koçan", True)
    mk_series(t, "T", 1, 25, 1, "Taşeron koçan (kullanılmadı)", True)

    def job(**kw: Any) -> dict[str, Any]:
        return mk_job(t, JobSpec(**kw))

    base: dict[str, Any] = {
        "cust": mobilya,
        "shipper": mobilya,
        "receiver": depo,
        "vehicle": v1,
        "driver": d1,
        "origin": "Karşıyaka/İzmir deposu",
        "dest": "Nilüfer/Bursa",
        "unit": "PALLET",
    }
    a = job(
        **base,
        cargo="Mobilya (paletli)",
        qty="18.000",
        ptype="PER_UNIT",
        price="950.00",
        day=20,
        state="DELIVERED",
    )
    b = job(
        **base,
        cargo="Mobilya (paletli)",
        qty="12.000",
        ptype="PER_UNIT",
        price="950.00",
        day=16,
        state="DELIVERED",
    )
    c = job(
        **base,
        cargo="Mobilya (paletli)",
        qty="20.000",
        ptype="PER_UNIT",
        price="950.00",
        day=1,
        state="DISPATCHED",
    )
    job(
        **base,
        cargo="Mobilya (paletli)",
        qty="10.000",
        ptype="PER_UNIT",
        price="950.00",
        day=-2,
        state="DRAFT",
    )
    mk_notes(t, e, [NoteSpec(a, 20, prints=1), NoteSpec(b, 16, prints=1), NoteSpec(c, 1, prints=1)])
    finish_series(e)
    S.raw("SET @led_inv = NULL;")
    inv = mk_invoice(t, mobilya, [a, b], 10, "ISSUED")
    ledger(
        t,
        mobilya,
        "PAYMENT",
        D(5),
        credit=Decimal("10000.00"),
        method="BANK_TRANSFER",
        ref="DEKONT-EGE-1",
        desc=cat(inv["number"], " kısmi ödeme"),
    )
    expense(t, v1, "FUEL", "6300.00", 20, job=a["id"], ref="FIS-E-101")
    counters(t)


def build() -> str:
    S.out.clear()
    S.ids.clear()
    NOTE_BY_JOB.clear()
    ALL_NOTES.clear()
    head = [
        "-- Konvoy DEMO verisi. ELLE DEĞİŞTİRME: backend/scripts/build_demo_seed.py üretir.",
        "-- Yalnızca BOŞ veritabanına yüklenir. Kullanıcılar pasiftir (bkz. scripts/demo_users.py).",
        "-- Tarihler yükleme gününe göredir (@today, İstanbul takvimi).",
        "SET NOCOUNT ON;",
        "SET XACT_ABORT ON;",
        "-- Şirket duvarı (RLS, migration 018/019): seed TÜM şirketlere yazar ve boşluk kontrolü tüm",
        "-- şirketleri görmelidir. Sistem kapsamı bu bağlantı kapanana kadar geçerlidir.",
        "EXEC sys.sp_set_session_context @key = N'konvoy_scope', @value = N'system';",
        "IF EXISTS (SELECT 1 FROM dbo.tenants)",
        "    THROW 51000, 'DEMO_SEED_REQUIRES_EMPTY_DATABASE: dbo.tenants is not empty', 1;",
        "DECLARE @today DATE = CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'Turkey Standard Time' AS DATE);",
        "DECLARE @year SMALLINT = YEAR(@today);  -- numaralardaki yıl (uygulama da bu yılı kullanır)",
        "BEGIN TRANSACTION;",
        "",
    ]
    anadolu()
    ege()
    tail = ["", "COMMIT TRANSACTION;", ""]
    return "\n".join(head + S.out + tail)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--check", action="store_true", help="dosya güncel değilse çıkış kodu 1")
    args = ap.parse_args()
    text = build()
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            print("demo_seed.sql güncel değil: python scripts/build_demo_seed.py", file=sys.stderr)
            return 1
        print("demo_seed.sql güncel")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"yazıldı: {OUT} ({len(text.splitlines())} satır)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
