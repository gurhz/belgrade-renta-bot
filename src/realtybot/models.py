"""Доменные модели. Всё, что дальше живёт в БД, — это Listing (сырое) и Property (склеенное)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Listing:
    """Одно объявление с одной площадки, как его отдал парсер."""

    source: str
    source_id: str
    url: str

    title: str = ""
    price_eur: float | None = None
    area_m2: float | None = None
    rooms: float | None = None          # 0.5 = garsonjera
    floor: str | None = None
    street: str | None = None
    opstina: str | None = None

    lat: float | None = None
    lon: float | None = None
    geo_precision: str = "none"         # exact | street | district | none

    phone: str | None = None
    parking: bool | None = None
    seller: str | None = None          # owner | agency | agency_no_fee

    description: str = ""
    photos: list[str] = field(default_factory=list)
    photo_hashes: list[int] = field(default_factory=list)

    infostan_eur: float | None = None
    deposit_eur: float | None = None
    min_term_months: int | None = None
    furnished: bool | None = None
    pets: bool | None = None
    available_from: str | None = None

    published_at: str | None = None     # ISO, если сайт отдаёт
    first_seen: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_id}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Listing":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class PairScore:
    score: float
    photo: float
    text: float
    price: float
    matched_photos: int
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MergedProperty:
    fields: dict[str, Any]
    sources: list[dict[str, Any]]
    field_sources: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fields": self.fields,
            "sources": self.sources,
            "field_sources": self.field_sources,
        }
