"""SQLite. Схема намеренно гибкая: объявления и склейки лежат в JSON."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .config import DB_PATH, Filters
from .models import Listing

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    key         TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    url         TEXT NOT NULL,
    payload     TEXT NOT NULL,
    property_id INTEGER,
    first_seen  INTEGER NOT NULL,
    last_seen   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_listings_property ON listings(property_id);
CREATE INDEX IF NOT EXISTS idx_listings_seen ON listings(last_seen);

CREATE TABLE IF NOT EXISTS properties (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    payload     TEXT NOT NULL,
    price_eur   REAL,
    distance_km REAL,
    sent        INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS geocache (
    query TEXT PRIMARY KEY,
    lat   REAL NOT NULL,
    lon   REAL NOT NULL,
    ts    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_spend (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         INTEGER NOT NULL,
    model      TEXT NOT NULL,
    tokens_in  INTEGER NOT NULL,
    tokens_out INTEGER NOT NULL,
    cost_cny   REAL NOT NULL
);
"""


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(SCHEMA)
    return conn


class Store:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # --- listings -----------------------------------------------------

    def upsert_listing(self, listing: Listing) -> bool:
        """True, если объявление новое."""
        now = int(time.time())
        existing = self.conn.execute("SELECT key FROM listings WHERE key = ?", (listing.key,)).fetchone()
        payload = json.dumps(listing.to_dict(), ensure_ascii=False)
        if existing:
            self.conn.execute(
                "UPDATE listings SET payload = ?, last_seen = ? WHERE key = ?",
                (payload, now, listing.key),
            )
            self.conn.commit()
            return False
        self.conn.execute(
            "INSERT INTO listings(key, source, source_id, url, payload, first_seen, last_seen) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (listing.key, listing.source, listing.source_id, listing.url, payload, now, now),
        )
        self.conn.commit()
        return True

    def listing(self, key: str) -> Listing | None:
        row = self.conn.execute("SELECT payload FROM listings WHERE key = ?", (key,)).fetchone()
        return Listing.from_dict(json.loads(row["payload"])) if row else None

    def listing_property(self, key: str) -> int | None:
        row = self.conn.execute("SELECT property_id FROM listings WHERE key = ?", (key,)).fetchone()
        return row["property_id"] if row and row["property_id"] else None

    def was_seen(self, key: str, hours: int = 24) -> bool:
        """Недавно видели — карточку можно не скачивать. Главная экономия трафика в цикле."""
        row = self.conn.execute("SELECT last_seen FROM listings WHERE key = ?", (key,)).fetchone()
        return bool(row and row["last_seen"] >= int(time.time()) - hours * 3600)

    def unlinked_listings(self, limit: int = 100) -> list[Listing]:
        """Сохранённые объявления без карточки: после смены фильтра их надо пересмотреть."""
        rows = self.conn.execute(
            "SELECT payload FROM listings WHERE property_id IS NULL ORDER BY last_seen DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [Listing.from_dict(json.loads(r["payload"])) for r in rows]

    def recent_listings(self, days: int = 45) -> list[Listing]:
        cutoff = int(time.time()) - days * 86400
        rows = self.conn.execute(
            "SELECT payload FROM listings WHERE last_seen >= ?", (cutoff,)
        ).fetchall()
        return [Listing.from_dict(json.loads(r["payload"])) for r in rows]

    def link_listing(self, key: str, property_id: int) -> None:
        self.conn.execute("UPDATE listings SET property_id = ? WHERE key = ?", (property_id, key))
        self.conn.commit()

    def property_listings(self, property_id: int) -> list[Listing]:
        rows = self.conn.execute(
            "SELECT payload FROM listings WHERE property_id = ?", (property_id,)
        ).fetchall()
        return [Listing.from_dict(json.loads(r["payload"])) for r in rows]

    # --- properties ---------------------------------------------------

    def create_property(self, payload: dict, price: float | None, distance: float | None,
                        listing_key: str | None = None) -> int:
        now = int(time.time())
        with self.conn:  # карточка и привязка объявления — одной транзакцией
            cur = self.conn.execute(
                "INSERT INTO properties(payload, price_eur, distance_km, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (json.dumps(payload, ensure_ascii=False), price, distance, now, now),
            )
            property_id = int(cur.lastrowid)
            if listing_key:
                self.conn.execute(
                    "UPDATE listings SET property_id = ? WHERE key = ?", (property_id, listing_key)
                )
        return property_id

    def update_property(self, property_id: int, payload: dict, price: float | None, distance: float | None) -> None:
        self.conn.execute(
            "UPDATE properties SET payload = ?, price_eur = ?, distance_km = ?, updated_at = ? WHERE id = ?",
            (json.dumps(payload, ensure_ascii=False), price, distance, int(time.time()), property_id),
        )
        self.conn.commit()

    def property(self, property_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM properties WHERE id = ?", (property_id,)).fetchone()
        return dict(row) if row else None

    def pending_properties(self, limit: int = 20) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM properties WHERE sent = 0 ORDER BY created_at LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def all_properties(self, limit: int = 5000) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM properties ORDER BY id LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def queue_size(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS c FROM properties WHERE sent = 0").fetchone()
        return int(row["c"])

    def mark_sent(self, property_id: int) -> None:
        self.conn.execute("UPDATE properties SET sent = 1 WHERE id = ?", (property_id,))
        self.conn.commit()

    def mark_unsent(self, property_id: int) -> None:
        self.conn.execute("UPDATE properties SET sent = 0 WHERE id = ?", (property_id,))
        self.conn.commit()

    # --- settings -----------------------------------------------------

    def get_filters(self) -> Filters:
        row = self.conn.execute("SELECT value FROM settings WHERE key = 'filters'").fetchone()
        if not row:
            return Filters()
        data = json.loads(row["value"])
        return Filters(**data)

    def set_filters(self, filters: Filters) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('filters', ?)",
            (json.dumps(filters.__dict__, ensure_ascii=False),),
        )
        self.conn.commit()

    def get_flag(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_flag(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, value)
        )
        self.conn.commit()

    # --- бюджет -------------------------------------------------------

    def add_spend(self, model: str, tokens_in: int, tokens_out: int, cost_cny: float) -> int:
        cur = self.conn.execute(
            "INSERT INTO llm_spend(ts, model, tokens_in, tokens_out, cost_cny) VALUES (?, ?, ?, ?, ?)",
            (int(time.time()), model, tokens_in, tokens_out, cost_cny),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_spend(self, row_id: int, tokens_in: int, tokens_out: int, cost_cny: float) -> None:
        self.conn.execute(
            "UPDATE llm_spend SET tokens_in = ?, tokens_out = ?, cost_cny = ? WHERE id = ?",
            (tokens_in, tokens_out, cost_cny, row_id),
        )
        self.conn.commit()

    def total_spend(self) -> float:
        row = self.conn.execute("SELECT COALESCE(SUM(cost_cny), 0) AS s FROM llm_spend").fetchone()
        return float(row["s"])
