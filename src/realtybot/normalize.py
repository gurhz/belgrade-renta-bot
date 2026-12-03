"""Нормализация сербских полей: цена, площадь, комнаты, этаж, район, улица.

Всё, что можно вытащить регэкспом, вытаскиваем регэкспом. LLM — только на свободный текст.
"""
from __future__ import annotations

import re
import unicodedata

RSD_PER_EUR = 117.0

# --- строки -------------------------------------------------------------

_DIACRITICS = str.maketrans({
    "đ": "dj", "Đ": "Dj", "č": "c", "ć": "c", "š": "s", "ž": "z",
})


def strip_diacritics(text: str) -> str:
    text = text.translate(_DIACRITICS)
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def norm(text: str | None) -> str:
    """Ключ для сравнения: нижний регистр, без диакритики, без пунктуации."""
    if not text:
        return ""
    text = strip_diacritics(text).lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# --- числа --------------------------------------------------------------

def to_number(raw: str) -> float:
    """'1.000' -> 1000, '400,00' -> 400.0, '2.5' -> 2.5."""
    s = raw.strip().replace(" ", "").replace("\xa0", "")
    s = re.sub(r"\.(?=\d{3}(\D|$))", "", s)  # точка как разделитель тысяч
    s = s.replace(",", ".")
    s = re.sub(r"[^0-9.]", "", s)
    if not s or s == ".":
        raise ValueError(raw)
    return float(s)


_PRICE_RE = re.compile(
    r"(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*(€|eur|evra|evro|\bRSD\b|\bdin\b|\bdinara\b)",
    re.IGNORECASE,
)


_PRICE_PREFIX_RE = re.compile(
    r"(?:€|eur)\s*(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)",
    re.IGNORECASE,
)


def find_price(text: str) -> tuple[float | None, str]:
    """Первая цена в тексте. Возвращает (евро, валюта_в_источнике)."""
    if not text:
        return None, ""
    for m in _PRICE_RE.finditer(text):
        try:
            value = to_number(m.group(1))
        except ValueError:
            continue
        cur = m.group(2).lower()
        if cur in ("rsd", "din", "dinara"):
            return round(value / RSD_PER_EUR, 2), "RSD"
        return value, "EUR"

    # «€ 3.600/mesec» — валюта перед числом, так пишет nekretnine
    for m in _PRICE_PREFIX_RE.finditer(text):
        try:
            return to_number(m.group(1)), "EUR"
        except ValueError:
            continue
    return None, ""


_AREA_RE = re.compile(r"(?<!\d)(\d{2,3}(?:[.,]\d{1,2})?)\s*m(?:2|²|\^2)(?!\d)", re.IGNORECASE)


def find_area(text: str) -> float | None:
    if not text:
        return None
    m = _AREA_RE.search(text)
    if not m:
        return None
    try:
        value = to_number(m.group(1))
    except ValueError:
        return None
    return value if 8 <= value <= 500 else None


_ROOMS_WORDS = {
    "garsonjera": 0.5,
    "jednosoban": 1.0,
    "jednoiposoban": 1.5,
    "dvosoban": 2.0,
    "dvoiposoban": 2.5,
    "trosoban": 3.0,
    "troiposoban": 3.5,
    "cetvorosoban": 4.0,
    "petosoban": 5.0,
}

_ROOMS_RE = re.compile(r"\b(\d(?:[.,]5)?)[\s-]*sob", re.IGNORECASE)


def find_rooms(text: str) -> float | None:
    if not text:
        return None
    n = norm(text)
    for word, value in _ROOMS_WORDS.items():
        if re.search(rf"\b{word}\b", n):
            return value
    m = _ROOMS_RE.search(text)
    if m:
        try:
            value = to_number(m.group(1))
        except ValueError:
            return None
        return value if 0 < value <= 6 else None
    return None


def find_floor(text: str) -> str | None:
    if not text:
        return None
    n = norm(text)
    if "potkrovlje" in n:
        return "potkrovlje"
    if "prizemlje" in n:
        return "0"
    if "suteren" in n:
        return "-1"
    m = re.search(r"(\d{1,2})\s*\.?\s*sprat", n)
    if m:
        return m.group(1)
    m = re.search(r"\bsprat\s*(\d{1,2})\b", n)
    if m:
        return m.group(1)
    return None


# --- районы Белграда ----------------------------------------------------

BELGRADE_MUNICIPALITIES = {
    "vracar": "Врачар",
    "stari grad": "Стари Град",
    "savski venac": "Савски Венац",
    "zvezdara": "Звездара",
    "vozdovac": "Вождовац",
    "cukarica": "Чукарица",
    "novi beograd": "Нови Београд",
    "zemun": "Земун",
    "palilula": "Палилула",
    "rade": "Раковица",
    "rakovica": "Раковица",
    "obrenovac": "Обреновац",
    "surcin": "Сурчин",
    "mladenovac": "Младеновац",
    "sopot": "Сопот",
    "barajevo": "Бараево",
    "grocka": "Гроцка",
    "lazarevac": "Лазаревац",
}

# неофициальные, но частые в объявлениях
NEIGHBOURHOODS = {
    "lekino brdo": "Вождовац",
    "konjarnik": "Звездара",
    "mirijevo": "Звездара",
    "vukov spomenik": "Звездара",
    "bulbuder": "Звездара",
    "crveni krst": "Звездара",
    "ledine": "Нови Београд",
    "blok 45": "Нови Београд",
    "blok 61": "Нови Београд",
    "blok 62": "Нови Београд",
    "blok 63": "Нови Београд",
    "blok 70": "Нови Београд",
    "bezanijska kosa": "Нови Београд",
    "bele vode": "Чукарица",
    "banovo brdo": "Чукарица",
    "zeleznik": "Чукарица",
    "cerak": "Чукарица",
    "kumodraz": "Вождовац",
    "brace jerkovic": "Вождовац",
    "dusanovac": "Вождовац",
    "autokomanda": "Вождовац",
    "medakovic": "Вождовац",
    "jerkovic": "Вождовац",
    "dorcol": "Стари Град",
    "kalemegdan": "Стари Град",
    "senjak": "Савски Венац",
    "dedinje": "Савски Венац",
    "banjica": "Вождовац",
    "visnjica": "Палилула",
    "karaburma": "Палилула",
    "krnjaca": "Палилула",
    "borca": "Палилула",
    "padina": "Палилула",
    "zemun polje": "Земун",
    "altina": "Земун",
    "batajnica": "Земун",
    "kotez": "Земун",
    "makis": "Чукарица",
    "zarkovo": "Чукарица",
    "vidikovac": "Раковица",
    "kijevo": "Раковица",
    "petlovo brdo": "Раковица",
    "resnik": "Раковица",
}


def find_opstina(text: str) -> str | None:
    """Название општины по тексту. Приоритет — прямым совпадениям."""
    if not text:
        return None
    n = norm(text)
    for key, name in BELGRADE_MUNICIPALITIES.items():
        if re.search(rf"\b{re.escape(key)}\b", n):
            return name
    for key, name in NEIGHBOURHOODS.items():
        if re.search(rf"\b{re.escape(key)}\b", n):
            return name
    return None


def find_street(text: str) -> str | None:
    """Улица из заголовка вида 'Preševska, Zvezdara' или 'Dimitrija Tucovića, Beograd'."""
    if not text:
        return None
    m = re.search(
        r"([A-ZČĆŠŽĐ][a-zčćšžđ]+(?:\s+[A-ZČĆŠŽĐ][a-zčćšžđ]+)?)\s*[,–-]\s*[A-ZČĆŠŽĐ]",
        text,
    )
    if m:
        return m.group(1).strip()
    return None


# --- деньги -------------------------------------------------------------

def extract_costs(text: str) -> dict[str, float | int | None]:
    """Infostan / depozit / срок аренды из свободного текста."""
    result: dict[str, float | int | None] = {
        "infostan_eur": None,
        "deposit_eur": None,
        "min_term_months": None,
    }
    if not text:
        return result

    money = r"(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*(€|eur|evra|RSD|din|dinara)"

    m = re.search(rf"(?:infostan|rezije|troskovi|komunalije)[^0-9]{{0,50}}{money}", text, re.IGNORECASE)
    if m:
        try:
            value = to_number(m.group(1))
            if m.group(2).lower() in ("rsd", "din", "dinara"):
                value = round(value / RSD_PER_EUR, 2)
            result["infostan_eur"] = value
        except ValueError:
            pass

    m = re.search(rf"depozit[^0-9]{{0,40}}{money}", text, re.IGNORECASE)
    if m:
        try:
            value = to_number(m.group(1))
            if m.group(2).lower() in ("rsd", "din", "dinara"):
                value = round(value / RSD_PER_EUR, 2)
            result["deposit_eur"] = value
        except ValueError:
            pass

    m = re.search(r"(?:minimalni zakup|minimum|na)\s*(\d{1,2})\s*mesec", text, re.IGNORECASE)
    if m:
        result["min_term_months"] = int(m.group(1))

    return result


def looks_furnished(text: str) -> bool | None:
    n = norm(text)
    if "nenamesten" in n or "bez namestaja" in n:
        return False
    if "namesten" in n or "opremljen" in n:
        return True
    return None


def allows_pets(text: str) -> bool | None:
    n = norm(text)
    if not n:
        return None
    if re.search(r"ljubim\w*[^.]{0,30}\b(ne|nisu|nije|zabranjen)", n):
        return False
    if re.search(r"\b(ne|nisu|nije|bez)\b[^.]{0,20}ljubim", n):
        return False
    if re.search(r"dozvoljen\w*\s*(su\s*)?ljubim", n):
        return True
    if re.search(r"ljubim\w*\s*(su\s*)?(dozvoljen|moguc)", n):
        return True
    return None


_DAILY_RES = [
    re.compile(r"\bdnevni najam\b"),
    re.compile(r"\bdnevna najamnina\b"),
    re.compile(r"\bpo danu\b"),
    re.compile(r"\bper day\b"),
    re.compile(r"\bdaily rent\b"),
    re.compile(r"\bdnevno izdavanje\b"),
    # «stan na dan» без цифры рядом — это SEO-ссылка в футере, а не объявление
    re.compile(r"\b(?:stan|apartman|soba|smestaj|smještaj)\s+na\s+dan\b[^.]{0,60}\d"),
    re.compile(r"\d+\s*(?:eur|€|rsd|din)[^.]{0,30}\bna\s+dan\b"),
    re.compile(r"\bizdavanje\s+na\s+dan\b[^.]{0,40}\d"),
    re.compile(r"\b(?:eur|rsd|din)\s*(?:/|po|na)\s*dan\b"),
    re.compile(r"\bcena\s*(?:je\s*)?(?:po|na)\s*dan\b"),
]


def is_daily_rental(text: str) -> bool:
    """Посуточная аренда. В отчёте по месячной она мусор: 40 € за ночь — не 40 €/мес.

    Важно не поймать «dnevni boravak» (гостиная), «useljivo na dan potpisivanja»
    и SEO-ссылки вида «stan na dan na zlatiboru» в футере.
    """
    if not text:
        return False
    n = norm(text)
    return any(pattern.search(n) for pattern in _DAILY_RES)


def find_parking(text: str) -> bool | None:
    if not text:
        return None
    n = norm(text)
    if re.search(r"\bbez park(ing)?a\b", n):
        return False
    if re.search(r"\b(parking|garaza|garazno mesto|parking mesto|parking prostor)\b", n):
        return True
    return None


def detect_seller(text: str) -> str | None:
    """Кто сдаёт: собственник или агентство. По маркерам в тексте объявления."""
    if not text:
        return None
    n = norm(text)
    if re.search(r"\bdirektno od vlasnika\b|\bbez posrednika\b|\bvlasnik\b|\bvlasnica\b", n):
        return "owner"
    if re.search(r"\bagenc\w*\b|\bprovizij\w*\b|\breg br\b", n):
        return "agency"
    return None
