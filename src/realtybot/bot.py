"""Минимальный Telegram-бот на httpx: long polling, без фреймворков."""
from __future__ import annotations

import logging
import math
import time

import httpx

from .config import settings
from .storage import Store

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"


class Bot:
    def __init__(self, store: Store):
        self.store = store
        self.token = settings.telegram_token
        self.admin = settings.telegram_admin
        self.offset = 0

    def _call(self, method: str, **params):
        url = API.format(token=self.token, method=method)
        with httpx.Client(timeout=40) as client:
            resp = client.post(url, json=params)
            resp.raise_for_status()
            data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"telegram {method}: {data.get('description', data)}")
        return data

    def send(self, text: str, chat_id: int | None = None) -> bool:
        if not self.token:
            print(text)
            return True
        try:
            self._call("sendMessage", chat_id=chat_id or self.admin, text=text,
                       parse_mode="HTML", disable_web_page_preview=True)
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("сообщение не отправлено: %s", exc)
            return False

    def _allowed(self, user_id: int) -> bool:
        return not self.admin or user_id == self.admin

    def handle(self, update: dict) -> None:
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        chat_id = (message.get("chat") or {}).get("id")
        user_id = (message.get("from") or {}).get("id", 0)
        if not text or not chat_id:
            return
        if not self._allowed(user_id):
            self.send("Бот приватный.", chat_id)
            return

        parts = text.split(maxsplit=1)
        command = parts[0].split("@")[0].lower()
        argument = parts[1].strip() if len(parts) > 1 else ""
        filters = self.store.get_filters()

        if command == "/start":
            self.store.set_flag("parsing", "on")
            self.send(
                "Бот запущен.\n"
                f"Фильтр: до {filters.price_max:.0f} €, районы: {', '.join(filters.districts) or 'все'}.\n"
                "Команды: /status /stop /set_price 450 /set_district Врачар,Звездара /report",
                chat_id,
            )
        elif command == "/stop":
            self.store.set_flag("parsing", "off")
            self.send("Парсинг остановлен.", chat_id)
        elif command == "/status":
            state = self.store.get_flag("parsing", "on")
            spent = self.store.total_spend()
            self.send(
                f"Парсинг: {state}\nЦена до: {filters.price_max:.0f} €\n"
                f"Районы: {', '.join(filters.districts) or 'все'}\n"
                f"Расход LLM: {spent:.4f} CNY",
                chat_id,
            )
        elif command == "/set_price":
            try:
                value = float(argument.replace(",", "."))
                if not math.isfinite(value) or value <= 0:
                    raise ValueError
                filters.price_max = value
                self.store.set_filters(filters)
                self.send(f"Цена до {filters.price_max:.0f} €.", chat_id)
            except ValueError:
                self.send("Формат: /set_price 450 (положительное число)", chat_id)
        elif command == "/set_district":
            districts = [d.strip() for d in argument.split(",") if d.strip()]
            if not districts:
                self.send("Формат: /set_district Врачар,Звездара. Пустой список не сбрасывает районы.", chat_id)
                return
            filters.districts = districts
            self.store.set_filters(filters)
            self.send("Районы: " + ", ".join(filters.districts), chat_id)
        elif command == "/report":
            from .report import format_card
            import json

            pending = self.store.pending_properties(limit=5)
            if not pending:
                self.send("Новых объектов нет.", chat_id)
                return
            for prop in pending:
                payload = json.loads(prop["payload"])
                if self.send(format_card(payload.get("fields", {}), payload.get("sources", [])), chat_id):
                    self.store.mark_sent(prop["id"])
        else:
            self.send("Неизвестная команда. /start /stop /status /report", chat_id)

    def run_forever(self, poll_timeout: int = 30) -> None:
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN не задан в .env")
        log.info("бот запущен")
        while True:
            try:
                data = self._call("getUpdates", offset=self.offset, timeout=poll_timeout)
                for update in data.get("result", []):
                    self.offset = update["update_id"] + 1
                    try:
                        self.handle(update)
                    except Exception as exc:  # noqa: BLE001
                        log.exception("ошибка обработки апдейта: %s", exc)
            except Exception as exc:  # noqa: BLE001
                log.warning("polling упал: %s", exc)
                time.sleep(5)
