"""Конфигурация. Источник истины — .env + этот файл; YAML не тащим."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "realty.sqlite3"
CACHE_DIR = DATA_DIR / "cache"

PROXY_URL = os.getenv("PROXY_URL", "").strip()
NEKRETNINE_PROXY = os.getenv("NEKRETNINE_PROXY", "").strip()

# Жёсткий лимит на тестовый ключ. Меняется только правкой кода — так задумано.
LLM_HARD_CAP_CNY = 1.0
LLM_PRICE_IN_CNY_PER_M = 2.2
LLM_PRICE_OUT_CNY_PER_M = 8.6


@dataclass
class Filters:
    price_min: float = 0.0
    price_max: float = 500.0
    rooms: list[float] = field(default_factory=list)
    area_min: float = 0.0
    districts: list[str] = field(default_factory=list)

    def matches(self, price: float | None, area: float | None, rooms: float | None, opstina: str | None) -> bool:
        if price and price > self.price_max:
            return False
        if price and price < self.price_min:
            return False
        if area and area < self.area_min:
            return False
        if self.rooms and rooms not in self.rooms:
            return False
        if self.districts and opstina not in self.districts:
            return False
        return True


@dataclass
class Settings:
    deepseek_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_base: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    telegram_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_admin: int = int(os.getenv("TELEGRAM_ADMIN_ID", "0") or 0)
    telegram_channel: str = os.getenv("TELEGRAM_CHANNEL_ID", "")
    mock_llm: bool = os.getenv("MOCK_LLM", "0") == "1"
    cycle_interval_minutes: int = 30
    auto_cycle_minutes: float = float(os.getenv("AUTO_CYCLE_MINUTES", "30"))
    max_scan_per_site: int = int(os.getenv("MAX_SCAN", "10"))
    max_listings_per_site: int = 10


settings = Settings()
