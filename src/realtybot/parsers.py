"""Парсеры площадок.

Стратегия: один generic-экстрактор по видимому тексту + точечные оверрайды там,
где сайт отдаёт поля структурой (oglasi.rs, cityexpert.rs).

Сайты делятся на два класса:
  http     — данные в HTML (oglasi.rs)
  browser  — только JS-рендер (4zida, halooglasi, cityexpert, nekretnine)
"""
from __future__ import annotations

import json
import base64
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import normalize as nz
from .config import NEKRETNINE_PROXY
from .models import Listing

log = logging.getLogger(__name__)


# --- общие помощники ----------------------------------------------------

def soup_of(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def visible_text(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))


def meta_content(soup: BeautifulSoup, prop: str) -> str:
    tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    return (tag.get("content") or "").strip() if tag else ""


def jsonld_blocks(soup: BeautifulSoup) -> list[dict]:
    out: list[dict] = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, list):
            out.extend(x for x in data if isinstance(x, dict))
        elif isinstance(data, dict):
            out.append(data)
    return out


COORD_PAIRS = [
    (re.compile(r"Latitude\s*[:=]\s*\"?(-?\d{2}\.\d{4,})", re.I), re.compile(r"Longitude\s*[:=]\s*\"?(-?\d{2}\.\d{4,})", re.I)),
    (re.compile(r"\"latitude\"\s*:\s*\"?(-?\d{2}\.\d{4,})", re.I), re.compile(r"\"longitude\"\s*:\s*\"?(-?\d{2}\.\d{4,})", re.I)),
    (re.compile(r"\"lat\"\s*:\s*\"?(-?\d{2}\.\d{4,})", re.I), re.compile(r"\"lng\"\s*:\s*\"?(-?\d{2}\.\d{4,})", re.I)),
    (re.compile(r"\"mapLat\"\s*:\s*\"?(-?\d{2}\.\d{4,})", re.I), re.compile(r"\"mapLng\"\s*:\s*\"?(-?\d{2}\.\d{4,})", re.I)),
]

# Белград: широта 44.6–45.2, долгота 20.1–20.7
FALLBACK_LAT = re.compile(r"\b(4[45]\.\d{4,})\b")
FALLBACK_LON = re.compile(r"\b(20\.\d{4,})\b")


def extract_coords(html: str) -> tuple[float | None, float | None, str]:
    for lat_re, lon_re in COORD_PAIRS:
        lat_m, lon_m = lat_re.search(html), lon_re.search(html)
        if lat_m and lon_m:
            lat, lon = float(lat_m.group(1)), float(lon_m.group(1))
            if 44.0 < lat < 46.0 and 19.0 < lon < 22.0:
                return lat, lon, "exact"

    # запасной путь: единственные похожие числа в диапазоне Белграда
    lat_m, lon_m = FALLBACK_LAT.search(html), FALLBACK_LON.search(html)
    if lat_m and lon_m:
        return float(lat_m.group(1)), float(lon_m.group(1)), "exact"

    # пары вида "44.813900,20.397600" (halooglasi GeoLocationRPT и подобные)
    pair = re.search(r"\b(44\.\d{4,})\s*,\s*(20\.\d{4,})\b", html)
    if pair:
        return float(pair.group(1)), float(pair.group(2)), "exact"
    return None, None, "none"


PHOTO_BLOCKLIST = (
    "adocean", "doubleclick", "googletagmanager", "google-analytics",
    "facebook", "favicon", "sprite", "banner", "placeholder",
    "logo", "logoi", "kategorije", "share-image",
    "/assets/", "/content/assets/", "icon", "avatar",
)


def _is_listing_photo(url: str, tag=None) -> bool:
    low = url.lower()
    if any(bad in low for bad in PHOTO_BLOCKLIST):
        return False
    if tag is not None:
        for attr in ("width", "height"):
            value = tag.get(attr)
            if isinstance(value, str) and value.isdigit() and int(value) < 300:
                return False
    return True


def extract_photos(soup: BeautifulSoup, html: str, limit: int = 12) -> list[str]:
    urls: list[str] = []
    for tag in soup.find_all("meta", attrs={"property": "og:image"}):
        content = tag.get("content") or ""
        if content and _is_listing_photo(content):
            urls.append(content)
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if not src.startswith("http"):
            continue
        if not re.search(r"\.(jpe?g|webp|png|avif)", src, re.I):
            continue
        if not _is_listing_photo(src, img):
            continue
        urls.append(src)
    seen, out = set(), []
    for url in urls:
        key = url.split("?")[0]
        if key in seen:
            continue
        seen.add(key)
        out.append(url)
        if len(out) >= limit:
            break
    return out


@dataclass
class SiteSpec:
    name: str
    base: str
    search_urls: list[str]
    link_re: re.Pattern[str]
    browser: bool
    enabled: bool = True
    link_contains: str = ""
    proxy: str = ""
    headless: bool = True
    profile: str = ""
    max_items: int = 0


SITES: dict[str, SiteSpec] = {
    "oglasi": SiteSpec(
        name="oglasi",
        base="https://www.oglasi.rs",
        # две выдачи: дешёвые (бэкфилл) и свежие (новинки), дубли отсеет дедуп
        search_urls=[
            "https://www.oglasi.rs/nekretnine/izdavanje-stanova/beograd?s=pa&i=96",
            "https://www.oglasi.rs/nekretnine/izdavanje-stanova/beograd?i=96",
        ],
        link_re=re.compile(r"^/oglas/[0-9\-]+/[a-z0-9\-]+/?$", re.I),
        browser=False,
    ),
    "cityexpert": SiteSpec(
        name="cityexpert",
        base="https://cityexpert.rs",
        search_urls=["https://cityexpert.rs/izdavanje-nekretnina/beograd"],
        link_re=re.compile(r"^/izdavanje-nekretnina/beograd/\d+/[a-z0-9\-]+$"),
        browser=False,  # httpx отдаёт полный SSR с ng-state
    ),
    "4zida": SiteSpec(
        name="4zida",
        base="https://www.4zida.rs",
        search_urls=["https://www.4zida.rs/izdavanje-stanova/beograd"],
        link_re=re.compile(r"^/izdavanje-stanova/.+/[0-9a-f]{24}$"),
        browser=False,  # SSR flight-данные в обычном HTML
    ),
    "halooglasi": SiteSpec(
        name="halooglasi",
        base="https://www.halooglasi.com",
        search_urls=["https://www.halooglasi.com/nekretnine/izdavanje-stanova/beograd"],
        link_re=re.compile(r"^/nekretnine/izdavanje-stanova/.+/\d{8,}$"),
        browser=False,  # но обязателен curl_cffi: httpx режет Cloudflare
    ),
    "nekretnine": SiteSpec(
        name="nekretnine",
        base="https://www.nekretnine.rs",
        search_urls=["https://www.nekretnine.rs/izdavanje-stanova/beograd"],
        link_re=re.compile(r"^/oglasi/\d+/?$"),
        browser=True,
        # DataDome пускает только реальный Chrome с окном и живым профилем
        headless=False,
        profile="data/chrome-nekretnine",
        proxy=NEKRETNINE_PROXY,
        max_items=5,  # каждое объявление — отдельное окно Chrome
    ),
    "kupujemprodajem": SiteSpec(
        name="kupujemprodajem",
        base="https://www.kupujemprodajem.com",
        # общая категория аренды; Белград фильтруем по слагу ссылки
        search_urls=["https://www.kupujemprodajem.com/nekretnine-izdavanje/kategorija/2850"],
        link_re=re.compile(r"^/nekretnine-izdavanje/.+/oglas/\d+$"),
        browser=True,  # API требует подпись x-kp-signature, без браузера не выходит
        link_contains="beograd",
        max_items=10,
    ),
}


# --- generic ------------------------------------------------------------

def _source_id(url: str) -> str:
    path = urlparse(url).path.rstrip("/")
    tail = path.rsplit("/", 1)[-1]
    if re.fullmatch(r"[0-9a-f]{24}", tail):        # 4zida
        return tail
    digits = re.findall(r"\d{5,}", path)
    return digits[-1] if digits else tail


def _ld_nodes(blocks: list[dict]) -> list[dict]:
    out: list[dict] = []
    for block in blocks:
        if isinstance(block.get("@graph"), list):
            out.extend(x for x in block["@graph"] if isinstance(x, dict))
        else:
            out.append(block)
    return out


PRODUCT_TYPES = {"Product", "RealEstateListing", "Apartment", "House", "Residence", "Offer"}
COLLECTION_TYPES = {"CollectionPage", "SearchResultsPage", "ItemList"}


def _ld_price(product: dict) -> float | None:
    offers = product.get("offers") or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    if not isinstance(offers, dict):
        return None
    value = offers.get("price") or offers.get("lowPrice")
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ld_photos(product: dict) -> list[str]:
    image = product.get("image")
    if isinstance(image, str):
        return [image]
    if isinstance(image, list):
        return [x for x in image if isinstance(x, str)]
    return []


def parse_generic(html: str, url: str, source: str) -> Listing:
    soup = soup_of(html)
    blocks = jsonld_blocks(soup)
    nodes = _ld_nodes(blocks)
    product = next((n for n in nodes if n.get("@type") in PRODUCT_TYPES), None)
    page_type = "listing"
    if product is None and any(n.get("@type") in COLLECTION_TYPES for n in nodes):
        page_type = "collection"

    text = visible_text(soup)

    title = (
        (product or {}).get("name")
        or meta_content(soup, "og:title")
        or (soup.h1.get_text(" ", strip=True) if soup.h1 else "")
    )
    description = (
        (product or {}).get("description")
        or meta_content(soup, "og:description")
        or meta_content(soup, "description")
    )
    body = soup.find("article") or soup.find("main") or soup
    body_text = visible_text(body)
    if len(body_text) > len(description):
        description = body_text[:4000]

    search_blob = "\n".join([title, description, text[:20000]])

    price = _ld_price(product) if product else None
    if price is None:
        price, _ = nz.find_price(search_blob)

    lat, lon, precision = extract_coords(html)
    geo = (product or {}).get("geo") or {}
    if isinstance(geo, dict) and geo.get("latitude") and geo.get("longitude"):
        try:
            lat, lon, precision = float(geo["latitude"]), float(geo["longitude"]), "exact"
        except (TypeError, ValueError):
            pass

    costs = nz.extract_costs(search_blob)

    street = nz.find_street(title)
    opstina = nz.find_opstina(" ".join([title, description, text[:6000]]))
    ad_text = f"{title} {description}"

    phone = None
    tel_link = soup.find("a", href=re.compile(r"^tel:", re.I))
    if tel_link:
        phone = tel_link["href"][4:].strip() or None

    photos = _ld_photos(product) if product else []
    for url_photo in extract_photos(soup, html):
        if url_photo not in photos:
            photos.append(url_photo)

    return Listing(
        source=source,
        source_id=_source_id(url),
        url=url,
        title=title.strip(),
        price_eur=price,
        area_m2=nz.find_area(search_blob),
        rooms=nz.find_rooms(title) or nz.find_rooms(search_blob),
        floor=nz.find_floor(search_blob),
        street=street,
        opstina=opstina,
        lat=lat,
        lon=lon,
        geo_precision=precision,
        description=description.strip()[:4000],
        photos=photos[:12],
        infostan_eur=costs["infostan_eur"],
        deposit_eur=costs["deposit_eur"],
        min_term_months=costs["min_term_months"],
        furnished=nz.looks_furnished(search_blob),
        pets=nz.allows_pets(search_blob),
        phone=phone,
        parking=nz.find_parking(ad_text),
        seller=nz.detect_seller(ad_text),
        raw={"page_type": page_type, "daily": nz.is_daily_rental(ad_text)},
    )


# --- oglasi.rs (проверено на живом HTML) --------------------------------

def parse_oglasi(html: str, url: str) -> Listing:
    listing = parse_generic(html, url, "oglasi")
    soup = soup_of(html)

    def table_value(label: str) -> str | None:
        for row in soup.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) >= 2 and label.lower() in cells[0].get_text(" ", strip=True).lower():
                return cells[1].get_text(" ", strip=True)
        return None

    location = table_value("Lokacija")
    if location:
        listing.opstina = nz.find_opstina(location) or listing.opstina

    street = table_value("Ulica i broj")
    if street:
        listing.street = street.strip()

    area = table_value("Kvadratura")
    if area:
        listing.area_m2 = nz.find_area(area) or listing.area_m2

    rooms = table_value("Sobnost")
    if rooms:
        listing.rooms = nz.find_rooms(rooms) or listing.rooms

    floor = table_value("Nivo u zgradi")
    if floor:
        listing.floor = nz.find_floor(floor) or listing.floor

    furniture = table_value("Opremljenost")
    if furniture:
        listing.furnished = nz.looks_furnished(furniture)

    extra = ""
    h4 = soup.find("h4", string=re.compile("Dodatne informacije", re.I))
    if h4 and h4.find_next("p"):
        extra = h4.find_next("p").get_text(" ", strip=True)
    if "depozit" in nz.norm(extra) and listing.deposit_eur is None:
        # сумма не указана — фиксируем сам факт
        listing.raw["deposit_required"] = True

    mask = soup.find(attrs={"data-mask-number": True})
    if mask:
        try:
            listing.phone = base64.b64decode(mask["data-mask-number"]).decode("utf-8").strip() or None
        except Exception:  # noqa: BLE001
            pass

    published = soup.find("time")
    if published and published.get("datetime"):
        listing.published_at = published["datetime"]

    body = soup.find(attrs={"itemprop": "description"})
    if body:
        listing.description = re.sub(r"\s+", " ", body.get_text(" ", strip=True))[:2000]

    if soup.h1:
        listing.title = soup.h1.get_text(" ", strip=True)
    return listing


# --- cityexpert.rs (поля структурированы, нужен браузер) ----------------

LABEL_PAIRS = {
    "Infostan": "infostan_eur",
    "Depozit": "deposit_eur",
    "Minimalni zakup": "min_term_months",
}


def parse_cityexpert(html: str, url: str) -> Listing:
    listing = parse_generic(html, url, "cityexpert")
    text = visible_text(soup_of(html))

    street = _json_string(html, "street")
    if street:
        listing.street = street
    municipality = _json_string(html, "municipality")
    if municipality:
        listing.opstina = nz.find_opstina(municipality) or listing.opstina

    published = _json_string(html, "firstPublished")
    if published:
        listing.published_at = published

    parking = _json_string(html, "parking")
    if parking:
        listing.parking = nz.norm(parking) not in ("nema", "ne", "bez", "nije")

    # CityExpert — собственное агентство, для арендатора без комиссии
    listing.seller = "agency_no_fee"

    for label, field in LABEL_PAIRS.items():
        m = re.search(rf"{label}\s*([0-9][0-9.,]*)\s*(€|EUR|RSD|din|meseci|mesec)?", text, re.I)
        if not m:
            continue
        try:
            value = nz.to_number(m.group(1))
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        if field == "min_term_months":
            listing.min_term_months = int(value)
        elif unit in ("rsd", "din"):
            setattr(listing, field, round(value / nz.RSD_PER_EUR, 2))
        else:
            setattr(listing, field, value)

    m = re.search(r"Useljivo\s*(Odmah|[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4})", text, re.I)
    if m:
        listing.available_from = m.group(1)

    m = re.search(r"Dozvoljeni ljubimci\s*(Ne|Da)", text, re.I)
    if m:
        listing.pets = m.group(1).lower() == "da"

    if listing.area_m2 is None:
        m = re.search(r"Povr[sš]ina\s*([0-9]+)\s*m", text, re.I)
        if m:
            listing.area_m2 = float(m.group(1))

    return listing


def _attr_number(html: str, key: str) -> float | None:
    match = re.search(rf'"{key}"\s*:\s*(-?\d+(?:\.\d+)?)', html)
    return float(match.group(1)) if match else None


def _json_string(html: str, key: str) -> str | None:
    """Достаёт строковое значение по ключу из вложенного JSON, разэкранируя."""
    match = re.search(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
    if not match:
        return None
    try:
        return json.loads(f'"{match.group(1)}"')
    except json.JSONDecodeError:
        return match.group(1)


def _json_string_longest(html: str, key: str) -> str | None:
    """Самое длинное значение ключа: в HTML несколько JSON-блоков, короткий — из JSON-LD."""
    values = []
    for match in re.finditer(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"', html):
        try:
            values.append(json.loads(f'"{match.group(1)}"'))
        except json.JSONDecodeError:
            values.append(match.group(1))
    return max(values, key=len) if values else None


def parse_halooglasi(html: str, url: str) -> Listing:
    """Данные лежат в QuidditaEnvironment.CurrentClassified — тянем поля регэкспом по ключам."""
    listing = parse_generic(html, url, "halooglasi")

    description = _json_string_longest(html, "description")
    if description and len(description) > 60:
        listing.description = description[:4000]

    valid_to = _json_string(html, "ValidTo")
    if valid_to:
        listing.raw["valid_to"] = valid_to
        try:
            expires = datetime.fromisoformat(valid_to.replace("Z", "+00:00"))
            if expires < datetime.now(timezone.utc):
                listing.raw["page_type"] = "removed"
        except ValueError:
            pass

    published = _json_string(html, "ValidFrom")
    if published:
        listing.published_at = published

    extra = re.search(r'"dodatno_ss"\s*:\s*\[(.*?)\]', html, re.S)
    if extra and listing.parking is None:
        listing.parking = nz.find_parking(extra.group(1))

    advertiser = _json_string(html, "oglasivac_nekretnine_s")
    if advertiser:
        if "agencij" in nz.norm(advertiser):
            listing.seller = "agency"
        elif "vlasnik" in nz.norm(advertiser):
            listing.seller = "owner"

    price = _attr_number(html, "cena_d")
    if price:
        listing.price_eur = price
    area = _attr_number(html, "kvadratura_d")
    if area and 8 <= area <= 500:
        listing.area_m2 = area

    rooms = re.search(r'"broj_soba_s"\s*:\s*"([^"]+)"', html)
    if rooms:
        try:
            listing.rooms = float(rooms.group(1).replace(",", "."))
        except ValueError:
            listing.rooms = nz.find_rooms(rooms.group(1))

    floor = re.search(r'"sprat_s"\s*:\s*"?([^",]+)', html)
    total = re.search(r'"sprat_od_s"\s*:\s*"?([^",]+)', html)
    if floor:
        listing.floor = f"{floor.group(1)}/{total.group(1)}" if total else floor.group(1)

    geo = re.search(r'"GeoLocationRPT"\s*:\s*"(-?\d+\.\d+),\s*(-?\d+\.\d+)"', html)
    if geo:
        listing.lat, listing.lon = float(geo.group(1)), float(geo.group(2))
        listing.geo_precision = "exact"

    if re.search(r'"dodatno_ss"\s*:\s*\[[^\]]*Depozit', html):
        listing.raw["deposit_required"] = True

    location = re.search(r'"lokacija_s"\s*:\s*"([^"]+)"', html)
    if location:
        listing.opstina = nz.find_opstina(location.group(1)) or listing.opstina

    # в HTML лежат баннеры, логотипы и share-картинки; честная галерея — только в ImageURLs
    images = re.search(r'"ImageURLs"\s*:\s*\[(.*?)\]', html, re.S)
    if images:
        paths = re.findall(r'"([^"]+\.(?:jpe?g|png|webp|avif))"', images.group(1), re.I)
        listing.photos = [
            "https://img.halooglasi.com/" + path.lstrip("/") for path in paths
        ][:10]

    return listing


def _kp_published(text: str) -> str | None:
    """KP показывает свежесть словами: «danas», «juče», «pre N dana»."""
    low = text[:3000].lower()
    today = datetime.now(timezone.utc).date()
    if re.search(r"\bdanas\b", low):
        return today.isoformat()
    if re.search(r"\bju[cč]e\b", low):
        return (today - timedelta(days=1)).isoformat()
    match = re.search(r"pre\s+(\d+)\s+dan", low)
    if match:
        return (today - timedelta(days=int(match.group(1)))).isoformat()
    return None


def parse_kp(html: str, url: str) -> Listing:
    listing = parse_generic(html, url, "kupujemprodajem")
    text = visible_text(soup_of(html))

    rooms = re.search(r"Broj soba\s*(\d+)", text)
    if rooms:
        listing.rooms = float(rooms.group(1))

    published = _kp_published(text)
    if published:
        listing.published_at = published

    start = text.find("Osnovne informacije")
    if start == -1:
        start = text.find("ID Oglasa")
    if start > 0:
        listing.description = text[start:start + 2500]
        if listing.parking is None:
            listing.parking = nz.find_parking(listing.description)

    listing.title = re.sub(r"\s*-\s*KupujemProdajem\s*$", "", listing.title).strip()
    return listing


def parse_nekretnine(html: str, url: str) -> Listing:
    listing = parse_generic(html, url, "nekretnine")
    soup = soup_of(html)

    price_node = soup.find(class_=re.compile("Price_price"))
    if price_node:
        price, _ = nz.find_price(price_node.get_text(" ", strip=True))
        if price:
            listing.price_eur = price

    text = visible_text(soup)
    published = re.search(r"Objavljeno[^0-9]{0,12}(\d{2}\.\d{2}\.\d{4})", text)
    if published:
        day, month, year = published.group(1).split(".")
        listing.published_at = f"{year}-{month}-{day}"

    if listing.parking is None:
        listing.parking = nz.find_parking(text[:4000])

    return listing


def parse_4zida(html: str, url: str) -> Listing:
    listing = parse_generic(html, url, "4zida")

    # тело объявления лежит в div с tailwind-классом whitespace-normal; generic
    # цепляет навигацию, из-за чего теряются «parking», «lift» и прочие детали
    soup = soup_of(html)
    blocks = soup.find_all("div", class_=re.compile("whitespace-normal"))
    if blocks:
        body = max(blocks, key=lambda node: len(node.get_text(" ", strip=True)))
        text = re.sub(r"\s+", " ", body.get_text(" ", strip=True)).strip()
        if len(text) > 80:
            listing.description = text[:4000]
            if listing.parking is None:
                listing.parking = nz.find_parking(text)

    created = _json_string(html, "createdAt")
    if created:
        listing.published_at = created

    parking = _attr_number(html, "parkingSpace")
    if parking is None:
        parking = _attr_number(html, "garage")
    if parking is not None:
        listing.parking = bool(parking)

    phone = _json_string(html, "phone") or _json_string(html, "telefon")
    if phone:
        listing.phone = phone

    return listing


PARSERS = {
    "oglasi": parse_oglasi,
    "cityexpert": parse_cityexpert,
    "halooglasi": parse_halooglasi,
    "4zida": parse_4zida,
    "kupujemprodajem": parse_kp,
    "nekretnine": parse_nekretnine,
}


def parse(html: str, url: str, source: str) -> Listing:
    parser = PARSERS.get(source, lambda h, u: parse_generic(h, u, source))
    listing = parser(html, url)
    if not listing.title:
        listing.title = url
    return listing


# --- выдача -------------------------------------------------------------

def extract_links(
    html: str,
    base: str,
    link_re: re.Pattern[str],
    limit: int = 40,
    must_contain: str = "",
) -> list[str]:
    soup = soup_of(html)
    out: list[str] = []
    seen: set[str] = set()
    needle = must_contain.lower()
    for a in soup.find_all("a", href=True):
        href = a["href"].split("?")[0]
        if not href.startswith("/"):
            href = urljoin(base, href)
            href = urlparse(href).path
        if not link_re.match(href):
            continue
        if needle and needle not in href.lower():
            continue
        full = base + href
        if full in seen:
            continue
        seen.add(full)
        out.append(full)
        if len(out) >= limit:
            break
    return out
