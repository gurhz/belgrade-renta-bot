"""Долговечный журнал публикаций.

SQLite можно пересоздать, журнал — нельзя: это защита от повторного поста
одного и того же объявления. Формат — JSONL, по строке на ключ:

    {"key": "oglasi:4003656", "ts": 1234567890}

Чтение ленивое, множество кешируется в памяти. Запись — append + flush.
Битые строки пропускаются: одна испорченная строка не должна обнулять журнал.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Iterable


class PostedJournal:
    """Множество опубликованных ключей, переживающее пересоздание БД."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._keys: set[str] | None = None

    def contains(self, keys: Iterable[str]) -> bool:
        """True, если хотя бы один ключ уже публиковался."""
        with self._lock:
            known = self._ensure_loaded()
            return any(key in known for key in keys)

    def add(self, keys: Iterable[str]) -> None:
        """Дописывает отсутствующие ключи одной пачкой."""
        with self._lock:
            known = self._ensure_loaded()
            fresh: list[str] = []
            for key in keys:
                if key not in known:
                    known.add(key)
                    fresh.append(key)
            if not fresh:
                return

            self.path.parent.mkdir(parents=True, exist_ok=True)
            ts = int(time.time())
            payload = "".join(
                json.dumps({"key": key, "ts": ts}, ensure_ascii=False) + "\n" for key in fresh
            )
            with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    # fsync не гарантирован на всех ФС; данные уже записаны
                    pass

    def all(self) -> set[str]:
        """Копия множества известных ключей."""
        with self._lock:
            return set(self._ensure_loaded())

    def _ensure_loaded(self) -> set[str]:
        """Читает файл один раз; вызывается только под локом."""
        if self._keys is None:
            self._keys = self._read()
        return self._keys

    def _read(self) -> set[str]:
        keys: set[str] = set()
        if not self.path.exists():
            return keys

        try:
            fh = self.path.open("r", encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return keys
        with fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                key = record.get("key")
                if isinstance(key, str):
                    keys.add(key)
        return keys
