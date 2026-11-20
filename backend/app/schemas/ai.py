"""Yapay zekâ "Metinden Doldur" şemaları (P6, spec §9.4). Parser DB'ye YAZMAZ (BR-AI-01)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.money import Quantity

DraftUnit = Literal["TON", "KG", "PIECE", "PALLET", "M3"]
_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ParseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ] = Field(description="Serbest metin (örn. WhatsApp mesajı). En çok 4000 karakter.")


class Candidate(BaseModel):
    id: int | None = Field(description="Eşleşen kayıt; `null` = kayıtlı değil ('yeni').")
    label: str
    score: float = Field(ge=0, le=1, description="Benzerlik, 0..1. Eşik 0.80.")


class DispatchDraft(BaseModel):
    """Form ÖNERİSİ. Hiçbir alan kaydedilmez; operatör düzeltip kaydeder."""

    customer: list[Candidate] = []
    shipper: list[Candidate] = []
    receiver: list[Candidate] = []
    origin_address: str | None = None
    destination_address: str | None = None
    vehicle: list[Candidate] = []
    trailer_plate: str | None = None
    driver: list[Candidate] = []
    cargo_description: str | None = None
    quantity: Quantity | None = None
    unit: DraftUnit | None = None
    planned_date: date | None = None
    source: Literal["LLM", "FALLBACK"]
    warnings: list[str] = []


class AiStatus(BaseModel):
    enabled: bool = Field(description="Ana düğme (`AI_ENABLED`). Kapalıysa özellik yoktur.")
    mode: Literal["OFF", "FALLBACK_ONLY", "LLM"] = Field(
        description="OFF: kapalı · FALLBACK_ONLY: yalnız yerel kurallar (veri dışarı çıkmaz) · "
        "LLM: yapay zekâ hizmeti de kullanılır."
    )
