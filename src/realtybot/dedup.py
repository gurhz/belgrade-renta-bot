"""Дедупликация. Сердце проекта.

Порядок:
  1. блокинг — отсекаем заведомо разные объекты (комнаты, площадь, цена, район);
  2. фото — dHash, самый сильный сигнал: агенты меняют текст, но не фото;
  3. текст — триграммы по улице/заголовку;
  4. цена — близость как добивающий сигнал.

LLM здесь не участвует: N^2 сравнений, нестабильность, деньги.
"""
from __future__ import annotations

import re
from typing import Iterable

from . import normalize as nz
from .models import Listing, PairScore
from .photo import hamming

DUP_THRESHOLD = 0.82
REVIEW_THRESHOLD = 0.60
PHOTO_TOLERANCE = 6

WEIGHT_PHOTO = 0.55
WEIGHT_TEXT = 0.27
WEIGHT_PRICE = 0.18


def trigrams(text: str) -> set[str]:
    normalized = nz.norm(text)
    if not normalized:
        return set()
    s = f"  {normalized}  "
    return {s[i : i + 3] for i in range(len(s) - 2)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def text_similarity(a: str | None, b: str | None) -> float:
    ta, tb = trigrams(a or ""), trigrams(b or "")
    return jaccard(ta, tb)


def photo_similarity(a: list[int], b: list[int]) -> tuple[float, int]:
    """Доля совпавших фото + их число.

    Два и более совпадения — почти наверняка тот же объект: у разных квартир
    даже в одном доме фото не пересекаются.
    """
    if not a or not b:
        return 0.0, 0
    matched = 0
    used: set[int] = set()
    for ha in a:
        for idx, hb in enumerate(b):
            if idx in used:
                continue
            if hamming(ha, hb) <= PHOTO_TOLERANCE:
                matched += 1
                used.add(idx)
                break
    coverage = matched / min(len(a), len(b))
    if matched >= 2:
        return round(0.6 + 0.4 * coverage, 3), matched
    if matched == 1:
        return 0.32, 1
    return 0.0, 0


def price_similarity(a: float | None, b: float | None) -> float:
    if not a or not b:
        return 0.5  # неизвестно — нейтрально, не наказываем
    diff = abs(a - b) / max(a, b)
    return max(0.0, 1.0 - diff / 0.15)


def compatible(a: Listing, b: Listing) -> bool:
    """Блокинг: дешёвый фильтр перед сравнением хешей."""
    if a.source == b.source and a.source_id == b.source_id:
        return False

    # два общих фото важнее любых расхождений в цифрах: агенты двигают цену,
    # площадь считают по-разному (брутто/нетто), комнаты округляют
    _, photo_matched = photo_similarity(a.photo_hashes, b.photo_hashes)
    if photo_matched >= 2:
        return True

    if a.rooms is not None and b.rooms is not None and abs(a.rooms - b.rooms) > 0.51:
        return False
    if a.area_m2 and b.area_m2 and abs(a.area_m2 - b.area_m2) > 2.5:
        return False
    if a.price_eur and b.price_eur:
        if abs(a.price_eur - b.price_eur) / max(a.price_eur, b.price_eur) > 0.15:
            return False
    if a.opstina and b.opstina and a.opstina != b.opstina:
        # разные општины — только если улица совпадает почти дословно
        if not a.street or not b.street:
            return False
        return text_similarity(a.street, b.street) >= 0.75
    return True


def score_pair(a: Listing, b: Listing) -> PairScore:
    photo, matched = photo_similarity(a.photo_hashes, b.photo_hashes)
    text = max(
        text_similarity(a.street, b.street),
        text_similarity(a.title, b.title),
        text_similarity(f"{a.street or ''} {a.title}".strip(), f"{b.street or ''} {b.title}".strip()),
    )
    price = price_similarity(a.price_eur, b.price_eur)

    has_photos = bool(a.photo_hashes and b.photo_hashes)
    street_sim = text_similarity(a.street, b.street)
    if has_photos:
        score = WEIGHT_PHOTO * photo + WEIGHT_TEXT * text + WEIGHT_PRICE * price
        # два и более общих фото при хорошем покрытии — это тот же объект,
        # даже если агенты переписали весь текст и подвинули цену
        coverage = matched / min(len(a.photo_hashes), len(b.photo_hashes))
        if matched >= 2 and coverage >= 0.6:
            score = max(score, 0.93)
        elif matched == 0 and street_sim >= 0.8 and price >= 0.9:
            # фото перезалиты, но адрес и цена совпадают
            score = max(score, 0.86)
        elif matched == 1 and (street_sim >= 0.6 or text >= 0.75):
            score = max(score, 0.86)
    else:
        score = 0.6 * text + 0.4 * price

    reasons = [f"фото {photo:.2f} ({matched} шт.)", f"текст {text:.2f}", f"цена {price:.2f}"]
    return PairScore(round(score, 3), round(photo, 3), round(text, 3), round(price, 3), matched, reasons)


def find_match(
    listing: Listing,
    pool: Iterable[Listing],
    dup_threshold: float = DUP_THRESHOLD,
    review_threshold: float = REVIEW_THRESHOLD,
) -> tuple[Listing | None, PairScore | None, list[tuple[Listing, PairScore]]]:
    """Ищет лучший дубль.

    Возвращает (дубль, оценка, спорные кандидаты). Если дубль найден — оценка >= dup_threshold.
    """
    best: Listing | None = None
    best_score: PairScore | None = None
    borderline: list[tuple[Listing, PairScore]] = []

    for candidate in pool:
        if not compatible(listing, candidate):
            continue
        score = score_pair(listing, candidate)
        if score.score >= dup_threshold:
            if best_score is None or score.score > best_score.score:
                best, best_score = candidate, score
        elif score.score >= review_threshold:
            borderline.append((candidate, score))

    borderline.sort(key=lambda x: -x[1].score)
    return best, best_score, borderline


def is_text_duplicate(a: Listing, b: Listing) -> bool:
    """Строгая проверка без фото — для одного и того же адреса и цены."""
    if not compatible(a, b):
        return False
    same_price = a.price_eur and b.price_eur and abs(a.price_eur - b.price_eur) < 1
    same_area = a.area_m2 and b.area_m2 and abs(a.area_m2 - b.area_m2) < 0.5
    same_street = text_similarity(a.street, b.street) >= 0.8
    return bool(same_price and same_area and same_street)
