"""Расстояние до Трг Републике. Прямая — haversine, время в пути — OSRM (если доступен)."""
from __future__ import annotations

import json
import math
import sqlite3
import time
import urllib.parse
import urllib.request

CENTER_LAT = 44.8162
CENTER_LON = 20.4605


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def distance_to_center(lat: float | None, lon: float | None) -> float | None:
    if lat is None or lon is None:
        return None
    return round(haversine(lat, lon, CENTER_LAT, CENTER_LON), 1)


class Geocoder:
    """Nominatim с кэшем в SQLite. Публичный сервер: 1 запрос/сек, обязательный User-Agent."""

    def __init__(self, db: sqlite3.Connection | None = None, enabled: bool = True):
        self.db = db
        self.enabled = enabled
        self._last_call = 0.0

    def _cached(self, query: str) -> tuple[float, float] | None:
        if not self.db:
            return None
        row = self.db.execute("SELECT lat, lon FROM geocache WHERE query = ?", (query,)).fetchone()
        return (row[0], row[1]) if row else None

    def _store(self, query: str, lat: float, lon: float) -> None:
        if self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO geocache(query, lat, lon, ts) VALUES (?, ?, ?, ?)",
                (query, lat, lon, int(time.time())),
            )
            self.db.commit()

    def geocode(self, query: str) -> tuple[float, float] | None:
        if not query or not self.enabled:
            return None
        cached = self._cached(query)
        if cached:
            return cached

        wait = 1.1 - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

        params = urllib.parse.urlencode({"q": query, "format": "json", "limit": 1, "countrycodes": "rs"})
        url = f"https://nominatim.openstreetmap.org/search?{params}"
        request = urllib.request.Request(url, headers={"User-Agent": "realty-bot/0.1 (personal use)"})
        try:
            with urllib.request.urlopen(request, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None

        if not data:
            return None
        lat, lon = float(data[0]["lat"]), float(data[0]["lon"])
        self._store(query, lat, lon)
        return lat, lon


def route_km(lat: float, lon: float, timeout: float = 8.0) -> float | None:
    """Время/дистанция по дорогам через публичный OSRM. Не критично — молча возвращаем None."""
    url = (
        "https://router.project-osrm.org/route/v1/driving/"
        f"{lon},{lat};{CENTER_LON},{CENTER_LAT}?overview=false"
    )
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return round(data["routes"][0]["distance"] / 1000, 1)
    except Exception:  # noqa: BLE001
        return None
