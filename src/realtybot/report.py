"""Формат карточки. Шаблон согласуется с заказчиком — пока фиксируем рабочий вариант."""
from __future__ import annotations

import html as _html
import math

from .geo import distance_to_center

ROOMS_LABEL = {0.5: "Гарсоньера", 1.0: "1-комн.", 1.5: "1,5-комн.", 2.0: "2-комн.",
               2.5: "2,5-комн.", 3.0: "3-комн.", 3.5: "3,5-комн.", 4.0: "4-комн.", 5.0: "5-комн."}


def _esc(value) -> str:
    """Telegram с parse_mode=HTML падает на сырых &, < и > — экранируем всё динамическое."""
    return _html.escape(str(value), quote=False)


def _seller_label(seller) -> str:
    if seller == "agency_no_fee":
        return "🏢 Агентство (без комиссии для арендатора)"
    if seller == "agency":
        return "🏢 Агентство"
    if seller == "owner":
        return "👤 Собственник"
    return "👤 Не указано"


def _availability(value) -> str:
    if not value:
        return ""
    low = str(value).strip().lower()
    if low.startswith("odmah") or "useljiv" in low:
        return "Сразу"
    return _esc(str(value).strip())


def _date(value) -> str:
    if not value:
        return "—"
    text = str(value)[:10]
    parts = text.split("-")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        return f"{parts[2]}.{parts[1]}.{parts[0]}"
    return _esc(str(value)[:20])


def _money(value: float | None) -> str:
    if value is None:
        return "не указано"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "не указано"
    if not math.isfinite(number):
        return "не указано"
    return f"{number:.0f} €" if number.is_integer() else f"{number:.2f} €"


def format_card(fields: dict, sources: list[dict], max_description: int = 420) -> str:
    rooms = fields.get("rooms")
    rooms_label = ROOMS_LABEL.get(rooms, "комнатность не указана" if rooms is None else f"{rooms} комн.")

    lines = [
        f"🏠 <b>{_esc(fields.get('title_ru') or fields.get('title') or 'Квартира в Белграде')}</b>",
        "",
        f"💶 <b>{_money(fields.get('price_eur'))}/мес</b>",
    ]

    distance = fields.get("distance_km")
    if distance is None:
        distance = distance_to_center(fields.get("lat"), fields.get("lon"))
    try:
        distance_value = float(distance) if distance is not None else None
    except (TypeError, ValueError):
        distance_value = None
    if distance_value is not None:
        suffix = "" if fields.get("geo_precision") == "exact" else " (примерно)"
        lines.append(f"📍 До центра: ~{distance_value:.1f} км{suffix}")
    else:
        lines.append("📍 До центра: —")

    location = " · ".join(x for x in [fields.get("opstina"), fields.get("street")] if x)
    if location:
        lines.append(f"🗺 {_esc(location)}")

    details = [rooms_label]
    area = fields.get("area_m2")
    try:
        area_value = float(area) if area is not None else None
    except (TypeError, ValueError):
        area_value = None
    if area_value:
        details.append(f"{area_value:.0f} м²")
    if fields.get("floor") is not None:
        details.append(f"{fields['floor']} эт.")
    lines.append("📐 " + " · ".join(details))

    parking = fields.get("parking")
    parking_label = "—" if parking is None else ("да" if parking else "нет")
    lines.append(_seller_label(fields.get("seller")))
    lines.append(f"📅 Опубликовано: {_date(fields.get('published_at'))}")
    lines.append(f"🅿️ Парковка: {parking_label}")

    lines.append(f"🧾 Коммунальные платежи (Инфостан): {_money(fields.get('infostan_eur'))}")

    if fields.get("deposit_eur"):
        lines.append(f"🔐 Депозит: {_money(fields['deposit_eur'])}")
    if fields.get("min_term_months"):
        lines.append(f"📅 Срок: от {fields['min_term_months']} мес.")
    if fields.get("furnished") is not None:
        lines.append("🛋 " + ("С мебелью" if fields["furnished"] else "Без мебели"))

    pets = fields.get("pets")
    pets_label = "не указано" if pets is None else ("можно" if pets else "нельзя")
    lines.append(f"🐾 Животные: {pets_label}")

    if fields.get("available_from"):
        lines.append(f"🔑 Заселение: {_availability(fields['available_from'])}")

    description = str(fields.get("description_ru") or fields.get("description") or "").strip()
    if description:
        if len(description) > max_description:
            description = description[:max_description].rsplit(" ", 1)[0] + "…"
        lines += ["", _esc(description)]

    if fields.get("conflicts"):
        lines += ["", "⚠️ " + _esc("; ".join(fields["conflicts"]))]

    if sources:
        lines.append("")
        for src in sources[:4]:
            lines.append(f"🔗 {_esc(src['source'])}: {_esc(src['url'])}")

    return "\n".join(lines)


def format_digest(properties: list[dict], header: str = "Свежие варианты") -> str:
    if not properties:
        return "Новых подходящих объявлений нет."
    chunks = [f"<b>{header}</b> — {len(properties)} шт.", ""]
    for prop in properties:
        fields = prop.get("fields", prop)
        price = fields.get("price_eur")
        rooms = ROOMS_LABEL.get(fields.get("rooms"), "?")
        distance = fields.get("distance_km")
        dist = f" · ~{distance} км" if distance else " · — км"
        chunks.append(f"• {price:.0f} € · {rooms}{dist} — {_esc(fields.get('title', '')[:60])}")
    return "\n".join(chunks)


CAPTION_LIMIT = 1024


def format_caption(fields: dict, sources: list[dict], limit: int = CAPTION_LIMIT) -> str:
    """Подпись к альбому: Telegram режет caption на 1024 символах."""
    base = format_card({**fields, "description": "", "description_ru": ""}, sources)
    description = str(fields.get("description_ru") or fields.get("description") or "").strip()

    if not description:
        return base[:limit]

    room = limit - len(base) - 2
    if room <= 60:
        return base[:limit]

    trimmed = description if len(description) <= room else description[:room].rsplit(" ", 1)[0] + "…"
    return f"{base}\n\n{_esc(trimmed)}"[:limit]
