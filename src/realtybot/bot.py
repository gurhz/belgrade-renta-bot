"""Минимальный Telegram-бот на httpx: long polling, без фреймворков."""
from __future__ import annotations

import html
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
import httpx

from .config import DATA_DIR, PROXY_URL, ROOT, settings
from .journal import PostedJournal
from .notify import ChannelPoster
from .pipeline import cycle_running, publish
from .storage import Store, connect

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"


class Bot:
    def __init__(self, store: Store, schedule: bool = True):
        self.store = store
        self.token = settings.telegram_token
        self.admin = settings.telegram_admin or int(store.get_flag("admin_id", "0") or 0)
        self.offset = 0
        self.poster = ChannelPoster()
        self.journal = PostedJournal(DATA_DIR / "posted.jsonl")
        self.schedule = schedule

    def _call(self, method: str, **params):
        url = API.format(token=self.token, method=method)
        with httpx.Client(timeout=40, proxy=PROXY_URL or None) as client:
            resp = client.post(url, json=params)
            resp.raise_for_status()
            data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"telegram {method}: {data.get('description', data)}")
        return data

    def send(self, text: str, chat_id: int | None = None, parse_mode: str | None = "HTML") -> bool:
        if not self.token:
            print(text)
            return True
        params = {
            "chat_id": chat_id or self.admin,
            "text": text,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            params["parse_mode"] = parse_mode
        try:
            self._call("sendMessage", **params)
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("сообщение не отправлено: %s", exc)
            return False

    def _allowed(self, user_id: int) -> bool:
        return not self.admin or user_id == self.admin

    def _docs_text(self) -> str:
        path = ROOT / "docs" / "КАК-РАБОТАЕТ.md"
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return "Документация недоступна."

        lines: list[str] = []
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped:
                lines.append("")
                continue
            if stripped.startswith("|"):
                if set(stripped) <= set("|-: "):
                    continue
                cells = [c.strip().strip("`").replace("**", "") for c in stripped.strip("|").split("|")]
                cells = [c for c in cells if c]
                if cells:
                    lines.append("• " + " — ".join(cells))
                continue
            if stripped.startswith("#"):
                title = stripped.lstrip("#").strip().replace("**", "")
                lines.append(("" if not lines else "\n") + title.upper())
                continue
            line = stripped.replace("**", "").replace("`", "")
            line = re.sub(r"^[-*]\s+", "• ", line)
            lines.append(line)

        text = "\n".join(lines)
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    @staticmethod
    def _chunks(text: str, limit: int = 3500) -> list[str]:
        parts: list[str] = []
        current = ""
        for block in text.split("\n\n"):
            if current and len(current) + len(block) + 2 > limit:
                parts.append(current)
                current = block
            else:
                current = f"{current}\n\n{block}" if current else block
        if current:
            parts.append(current)
        return parts

    def _price_label(self, filters) -> str:
        if filters.price_min:
            return f"Цена: {filters.price_min:.0f}–{filters.price_max:.0f} €."
        return f"Цена до {filters.price_max:.0f} €."

    def _help_text(self) -> str:
        return (
            "🤖 <b>BelgradRentaBot</b>\n\n"
            "/docs — как работает бот, простыми словами\n\n"
            "<b>Парсинг</b>\n"
            "/run — проверить сайты и опубликовать из очереди\n"
            "/run 1 — то же, но не больше 1 поста\n"
            "/status — состояние, фильтры, расход LLM\n"
            "/stop — пауза парсинга\n"
            "/start — возобновить\n\n"
            "<b>Фильтры</b>\n"
            "/set_price 1200 — цена до, €\n"
            "/set_price 300 1200 — цена от и до\n"
            "/set_district Врачар,Звездара — районы\n"
            "/set_rooms 1,2 — комнаты, /set_rooms 0 — сброс\n"
            "/set_area 30 — площадь от, м²\n\n"
            "<b>Ритм</b>\n"
            "/set_interval 30 — период автозапуска, мин\n"
            "/set_posts 5 — сколько постов в канал за цикл\n"
            "/set_ttl 72 — сколько часов карточка ждёт в очереди\n\n"
            "<b>Публикация</b>\n"
            "/post_on и /post_off — включить и выключить постинг в канал\n"
            "/llm_on и /llm_off — перевод и извлечение полей через LLM\n"
            "/stats_on и /stats_off — отчёт о цикле в канал\n"
            "/report — до 5 неотправленных карточек в личку\n"
            "/rep 12 — перепостить карточку с id 12\n\n"
            "Новые подходящие объявления бот сам публикует в канал."
        )

    def _run_cycle_job(self, scan_limit: int, posts_limit: int | None, chat_id: int,
                       quiet: bool = False, stats_to_channel: bool = False) -> None:
        """Цикл запускаем отдельным процессом: sqlite-соединение не потокобезопасно."""
        command = [sys.executable, str(ROOT / "cli.py"), "cycle", "--limit", str(scan_limit)]
        if posts_limit:
            command += ["--max-posts", str(posts_limit)]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        try:
            proc = subprocess.run(
                command, cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800, env=env,
            )
        except subprocess.TimeoutExpired:
            self.send("Парсинг не уложился в 30 минут — смотри лог.", chat_id)
            return

        stats = self._extract_stats(proc.stdout)
        if stats:
            posted = stats.get("posted", 0)
            errors = stats.get("errors", 0)
            report = (
                "Парсинг прошёл:\n"
                f"Новых: {stats.get('new_properties', 0)} · "
                f"опубликовано: {posted} · "
                f"в очереди: {stats.get('queued', 0)} · "
                f"дублей: {stats.get('merged_into_existing', 0)} · "
                f"ошибок: {errors}"
            )
            if stats_to_channel:
                self.poster.send_text(report)
            if quiet and not posted and not errors:
                return
            self.send(report, chat_id)
            return

        tail = (proc.stdout or proc.stderr or "").strip()[-600:]
        self.send(f"Парсинг завершился без статистики:\n<pre>{html.escape(tail)}</pre>", chat_id)

    def _scheduler_loop(self) -> None:
        # SQLite-соединение нельзя использовать из чужого потока — открываем своё
        store = Store(connect())
        last_run = time.time()
        log.info("планировщик запущен")
        while True:
            time.sleep(30)
            try:
                interval_min = settings.auto_cycle_minutes
                raw = store.get_flag("interval_min", "")
                if raw:
                    try:
                        interval_min = float(raw)
                    except ValueError:
                        pass
                interval = max(60.0, interval_min * 60)
                if time.time() - last_run < interval:
                    continue

                if store.get_flag("parsing", "on") == "off":
                    last_run = time.time()
                    log.info("планировщик: парсинг выключен через /stop")
                    continue
                if cycle_running():
                    log.info("планировщик: предыдущий цикл ещё идёт")
                    continue

                last_run = time.time()
                log.info("планировщик: внеплановый цикл")
                self._run_cycle_job(
                    settings.max_scan_per_site, None, self.admin, quiet=True,
                    stats_to_channel=store.get_flag("stats", "on") == "on",
                )
            except Exception:  # noqa: BLE001
                log.exception("планировщик: ошибка цикла")

    @staticmethod
    def _extract_stats(output: str) -> dict | None:
        start = output.find("{")
        if start == -1:
            return None
        try:
            return json.loads(output[start : output.rfind("}") + 1])
        except (json.JSONDecodeError, ValueError):
            return None

    def handle(self, update: dict) -> None:
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        chat_id = (message.get("chat") or {}).get("id")
        user_id = (message.get("from") or {}).get("id", 0)
        if not text or not chat_id:
            return

        if not self.admin and user_id:
            # первый /start привязывает владельца: username для этого не годится
            self.admin = user_id
            self.store.set_flag("admin_id", str(user_id))
            self.send(f"Вы назначены админом (id {user_id}).", chat_id)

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
                "Все команды: /help",
                chat_id,
            )
        elif command in ("/docs", "/doc"):
            for chunk in self._chunks(self._docs_text()):
                self.send(chunk, chat_id, parse_mode=None)
        elif command == "/help":
            self.send(self._help_text(), chat_id)
        elif command == "/stop":
            self.store.set_flag("parsing", "off")
            self.send("Парсинг остановлен.", chat_id)
        elif command == "/status":
            state = self.store.get_flag("parsing", "on")
            posting = self.store.get_flag("posting", "on")
            spent = self.store.total_spend()
            rooms = ", ".join(str(r) for r in filters.rooms) or "любые"
            price_label = (
                f"{filters.price_min:.0f}–{filters.price_max:.0f} €"
                if filters.price_min else f"до {filters.price_max:.0f} €"
            )
            llm_state = "вкл" if self.store.get_flag("llm", "on") == "on" else "выкл"
            stats_state = "вкл" if self.store.get_flag("stats", "on") == "on" else "выкл"
            interval_label = self.store.get_flag("interval_min", "") or f"{settings.auto_cycle_minutes:g}"
            posts_label = self.store.get_flag("max_posts", "5")
            ttl_label = self.store.get_flag("queue_ttl_h", "72")
            self.send(
                f"Парсинг: {state}\nПостинг в канал: {posting}\n"
                f"Перевод: {llm_state}\nОтчёт в канал: {stats_state}\n"
                f"Автоцикл: каждые {interval_label} мин\n"
                f"Постов за цикл: {posts_label}\n"
                f"Очередь: {self.store.queue_size()} (старше {ttl_label} ч не публикуется)\n"
                f"Цикл: {'идёт' if cycle_running() else 'нет'}\n"
                f"Канал: {settings.telegram_channel or 'не задан'}\n"
                f"Цена: {price_label}\n"
                f"Районы: {', '.join(filters.districts) or 'все'}\n"
                f"Комнаты: {rooms}\nПлощадь от: {filters.area_min:.0f} м²\n"
                f"Расход LLM: {spent:.4f} CNY",
                chat_id,
            )
        elif command == "/post_on":
            self.store.set_flag("posting", "on")
            self.send("Постинг в канал включён.", chat_id)
        elif command == "/post_off":
            self.store.set_flag("posting", "off")
            self.send("Постинг в канал выключен.", chat_id)
        elif command == "/llm_on":
            self.store.set_flag("llm", "on")
            self.send("Перевод и извлечение полей включены.", chat_id)
        elif command == "/llm_off":
            self.store.set_flag("llm", "off")
            self.send("Перевод выключен: описания будут на сербском, поля из текста не извлекаются.", chat_id)
        elif command == "/stats_on":
            self.store.set_flag("stats", "on")
            self.send("Отчёт о каждом цикле будет уходить в канал.", chat_id)
        elif command == "/stats_off":
            self.store.set_flag("stats", "off")
            self.send("Отчёт о циклах в канал больше не отправляется.", chat_id)
        elif command in ("/run", "/parse", "/now"):
            if cycle_running():
                self.send("Цикл уже идёт — дождись окончания.", chat_id)
                return
            posts_limit = None
            if argument.strip().isdigit():
                posts_limit = max(1, min(50, int(argument)))
            label = posts_limit if posts_limit is not None else self.store.get_flag("max_posts", "5")
            self.send(
                f"Запускаю проверку. Опубликую до {label} из очереди. Пришлю итог.",
                chat_id,
            )
            threading.Thread(
                target=self._run_cycle_job,
                args=(settings.max_scan_per_site, posts_limit, chat_id, False,
                      self.store.get_flag("stats", "on") == "on"),
                daemon=True,
            ).start()
        elif command == "/set_rooms":
            try:
                values = [float(x.replace(",", ".")) for x in argument.split(",") if x.strip()]
                if values == [0.0]:
                    filters.rooms = []
                elif not values or any(v <= 0 or v > 10 for v in values):
                    raise ValueError
                else:
                    filters.rooms = values
                self.store.set_filters(filters)
                label = ", ".join(str(v) for v in filters.rooms) or "любые"
                self.send("Комнаты: " + label, chat_id)
            except ValueError:
                self.send("Формат: /set_rooms 1,2 или /set_rooms 0 для сброса", chat_id)
        elif command == "/set_area":
            try:
                value = float(argument.replace(",", "."))
                if not math.isfinite(value) or value < 0:
                    raise ValueError
                filters.area_min = value
                self.store.set_filters(filters)
                self.send(f"Площадь от {value:.0f} м².", chat_id)
            except ValueError:
                self.send("Формат: /set_area 30", chat_id)
        elif command == "/set_interval":
            try:
                value = float(argument.replace(",", "."))
                if not math.isfinite(value) or not (1 <= value <= 1440):
                    raise ValueError
                self.store.set_flag("interval_min", f"{value:g}")
                self.send(f"Интервал: каждые {value:g} мин.", chat_id)
            except ValueError:
                self.send("Формат: /set_interval 30 (от 1 до 1440 минут)", chat_id)
        elif command == "/set_posts":
            try:
                value = int(argument)
                if not (1 <= value <= 50):
                    raise ValueError
                self.store.set_flag("max_posts", str(value))
                self.send(f"В канал за цикл: до {value} объявлений.", chat_id)
            except ValueError:
                self.send("Формат: /set_posts 5 (от 1 до 50)", chat_id)
        elif command == "/set_ttl":
            try:
                value = float(argument.replace(",", "."))
                if not math.isfinite(value) or not (1 <= value <= 720):
                    raise ValueError
                self.store.set_flag("queue_ttl_h", f"{value:g}")
                self.send(f"Очередь: не публиковать старше {value:g} ч.", chat_id)
            except ValueError:
                self.send("Формат: /set_ttl 72 (от 1 до 720 часов)", chat_id)
        elif command == "/set_price":
            try:
                values = [float(part.replace(",", ".")) for part in re.split(r"[\s,\-–]+", argument.strip()) if part]
                if not values or any(not math.isfinite(v) or v <= 0 for v in values):
                    raise ValueError
                if len(values) == 1:
                    filters.price_max = values[0]
                else:
                    filters.price_min, filters.price_max = sorted(values[:2])
                self.store.set_filters(filters)
                self.send(self._price_label(filters), chat_id)
            except ValueError:
                self.send("Формат: /set_price 1200 или /set_price 300 1200", chat_id)
        elif command == "/set_district":
            districts = [d.strip() for d in argument.split(",") if d.strip()]
            if not districts:
                self.send("Формат: /set_district Врачар,Звездара. Пустой список не сбрасывает районы.", chat_id)
                return
            filters.districts = districts
            self.store.set_filters(filters)
            self.send("Районы: " + ", ".join(filters.districts), chat_id)
        elif command == "/rep":
            try:
                property_id = int(argument)
            except ValueError:
                self.send("Формат: /rep 12 — id карточки из /report", chat_id)
                return
            result = publish(self.store, property_id, self.poster, self.journal, force=True)
            if result == "posted":
                self.send(f"Карточка {property_id} отправлена в канал.", chat_id)
            elif result == "skipped":
                self.send(f"Карточка {property_id} уже публиковалась.", chat_id)
            else:
                self.send(f"Не получилось отправить {property_id}. Смотри лог.", chat_id)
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
            self.send("Неизвестная команда. /help — список команд.", chat_id)

    def run_forever(self, poll_timeout: int = 30) -> None:
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN не задан в .env")
        try:
            chat_id = self.poster.check_rights()
            log.info("канал доступен: %s", chat_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("канал недоступен: %s", exc)
            self.send(f"⚠️ Канал недоступен: {exc}")
        log.info("бот запущен")
        if self.schedule:
            threading.Thread(target=self._scheduler_loop, daemon=True).start()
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
