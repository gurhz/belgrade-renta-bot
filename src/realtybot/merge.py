"""Склейка дублей в одну карточку с провенансом.

Правило: каждое поле берём у источника, который его знает лучше, и запоминаем,
откуда оно пришло. Пользователь видит одну квартиру и все ссылки.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from .models import Listing, MergedProperty

SOURCE_PRIORITY = ["cityexpert", "oglasi", "4zida", "halooglasi", "nekretnine"]

# чем меньше индекс, тем выше доверие к полю
FIELD_PRIORITY: dict[str, list[str]] = {
    "infostan_eur": ["cityexpert", "oglasi", "4zida", "halooglasi", "nekretnine"],
    "deposit_eur": ["cityexpert", "oglasi", "4zida", "halooglasi", "nekretnine"],
    "lat": ["oglasi", "4zida", "halooglasi", "nekretnine", "cityexpert"],
    "lon": ["oglasi", "4zida", "halooglasi", "nekretnine", "cityexpert"],
    "published_at": ["oglasi", "4zida", "halooglasi", "nekretnine", "cityexpert"],
}


def _rank(source: str, field: str) -> int:
    order = FIELD_PRIORITY.get(field, SOURCE_PRIORITY)
    return order.index(source) if source in order else len(order)


def _pick(listings: list[Listing], field: str) -> tuple[Any, str | None]:
    """Значение поля по приоритету источника, иначе первое непустое. False — валидное значение."""
    ordered = sorted(listings, key=lambda l: _rank(l.source, field))
    for listing in ordered:
        value = getattr(listing, field, None)
        if value is None or value == "" or value == []:
            continue
        return value, listing.source
    return None, None


def _mode(values: list[float]) -> float | None:
    if not values:
        return None
    return Counter(values).most_common(1)[0][0]


def merge(listings: list[Listing]) -> MergedProperty:
    if not listings:
        raise ValueError("нечего склеивать")

    listings = sorted(listings, key=lambda l: (_rank(l.source, "price_eur"), l.source_id))
    field_sources: dict[str, str] = {}
    fields: dict[str, Any] = {}

    # цена — минимальная: у агентов бывает наценка
    prices = [l.price_eur for l in listings if l.price_eur]
    fields["price_eur"] = min(prices) if prices else None
    if prices:
        field_sources["price_eur"] = next(l.source for l in listings if l.price_eur == min(prices))

    areas = [l.area_m2 for l in listings if l.area_m2]
    fields["area_m2"] = _mode(areas)
    if fields["area_m2"]:
        field_sources["area_m2"] = next(l.source for l in listings if l.area_m2 == fields["area_m2"])

    rooms = [l.rooms for l in listings if l.rooms is not None]
    fields["rooms"] = _mode(rooms)
    if fields["rooms"] is not None:
        field_sources["rooms"] = next(l.source for l in listings if l.rooms == fields["rooms"])

    for field in ("lat", "lon", "geo_precision", "street", "opstina", "floor",
                  "infostan_eur", "deposit_eur", "min_term_months", "furnished",
                  "pets", "available_from", "published_at", "phone", "parking", "seller"):
        value, source = _pick(listings, field)
        fields[field] = value
        if source:
            field_sources[field] = source

    # координаты: точные важнее геокодированных
    exact = [l for l in listings if l.lat and l.lon and l.geo_precision == "exact"]
    if exact:
        fields["lat"], fields["lon"] = exact[0].lat, exact[0].lon
        fields["geo_precision"] = "exact"
        field_sources["lat"] = field_sources["lon"] = exact[0].source

    # описание — самое длинное, но не больше 2000 знаков
    descriptions = [l for l in listings if l.description]
    if descriptions:
        best = max(descriptions, key=lambda l: len(l.description))
        fields["description"] = best.description[:2000]
        field_sources["description"] = best.source

    titles = [l for l in listings if l.title]
    if titles:
        fields["title"] = max(titles, key=lambda l: len(l.title)).title
        field_sources["title"] = max(titles, key=lambda l: len(l.title)).source

    photos: list[str] = []
    seen: set[str] = set()
    for listing in sorted(listings, key=lambda l: -len(l.photos)):
        for url in listing.photos:
            key = url.split("?")[0]
            if key not in seen:
                seen.add(key)
                photos.append(url)
    fields["photos"] = photos[:10]

    # расхождения, которые надо показать пользователю
    conflicts: list[str] = []
    if len(set(prices)) > 1 and prices:
        conflicts.append(f"цена отличается: {sorted(set(prices))}")
    if len(set(areas)) > 1 and areas:
        conflicts.append(f"площадь отличается: {sorted(set(areas))}")
    fields["conflicts"] = conflicts

    return MergedProperty(
        fields=fields,
        sources=[{"source": l.source, "url": l.url, "source_id": l.source_id} for l in listings],
        field_sources=field_sources,
    )
