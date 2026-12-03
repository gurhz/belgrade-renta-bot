"""Пайплайн: фильтры -> парсинг -> дедуп -> склейка -> отчёт."""
from __future__ import annotations

import json
import logging
import os
import random
import sys
import time
from dataclasses import dataclass

from . import dedup, geo, parsers
from .config import DATA_DIR
from .fetch import FetchError, Fetcher, fetch_image
from .journal import PostedJournal
from .llm import BudgetExceeded, LLMClient
from .merge import merge
from .models import Listing
from .photo import dhash
from .report import format_card
from .storage import Store

log = logging.getLogger(__name__)

LOCK_FILE = DATA_DIR / "cycle.lock"
LOCK_TTL_MINUTES = 30


def llm_enabled(store: Store) -> bool:
    """Перевод можно выключить из бота: флаг в settings, а не в .env."""
    return store.get_flag("llm", "on") == "on"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cycle_running(max_age_minutes: int = LOCK_TTL_MINUTES) -> bool:
    """Идёт ли цикл. Замок от убитого процесса не должен блокировать следующие."""
    try:
        raw = LOCK_FILE.read_text(encoding="utf-8", errors="replace")
        age = time.time() - LOCK_FILE.stat().st_mtime
    except FileNotFoundError:
        return False

    if age >= max_age_minutes * 60:
        return False

    pid = 0
    for part in raw.split():
        if part.startswith("pid="):
            try:
                pid = int(part[4:])
            except ValueError:
                pid = 0
    return _pid_alive(pid) if pid else True


def acquire_lock() -> bool:
    if cycle_running():
        return False
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCK_FILE.write_text(f"pid={os.getpid()} ts={int(time.time())}", encoding="utf-8")
        return True
    except OSError as exc:
        log.warning("не удалось создать замок: %s", exc)
        return False


def release_lock() -> None:
    try:
        LOCK_FILE.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("не удалось снять замок: %s", exc)


@dataclass
class CycleStats:
    fetched: int = 0
    parsed: int = 0
    filtered: int = 0
    new_properties: int = 0
    merged_into_existing: int = 0
    borderline: int = 0
    skipped_known: int = 0
    posted: int = 0
    skipped_posted: int = 0
    queued: int = 0
    expired: int = 0
    errors: int = 0


def hash_photos(listing: Listing, limit: int = 5) -> None:
    hashes = []
    for url in listing.photos[:limit]:
        try:
            hashes.append(dhash(fetch_image(url)))
        except Exception as exc:  # noqa: BLE001
            log.debug("фото не скачалось %s: %s", url, exc)
    listing.photo_hashes = hashes


def enrich_with_llm(fields: dict, llm: LLMClient) -> dict:
    text = "\n".join(
        str(x) for x in [
            fields.get("title"), fields.get("description"),
            f"Цена: {fields.get('price_eur')} EUR",
            f"Площадь: {fields.get('area_m2')} m2",
            f"Комнаты: {fields.get('rooms')}",
        ] if x
    )
    try:
        data = llm.enrich(text)
    except BudgetExceeded as exc:
        log.warning("%s", exc)
        return fields
    except Exception as exc:  # noqa: BLE001
        log.warning("LLM упал: %s", exc)
        return fields

    if data.get("title_ru"):
        fields["title_ru"] = data["title_ru"]
    if data.get("description_ru"):
        fields["description_ru"] = data["description_ru"]
    for key in ("infostan_eur", "deposit_eur", "min_term_months", "furnished",
                "pets_allowed", "available_from", "seller"):
        if fields.get(key) is None and data.get(key) is not None:
            fields[key] = data[key]
    if fields.get("pets") is None and data.get("pets_allowed") is not None:
        fields["pets"] = data["pets_allowed"]
    return fields


def ensure_coords(fields: dict, geocoder: geo.Geocoder | None) -> dict:
    """Нет координат — геокодим по улице/району. Точность помечаем, чтобы не врать в отчёте."""
    if fields.get("lat") is not None or geocoder is None:
        return fields
    if not fields.get("street") and not fields.get("opstina"):
        # без адреса геокодер вернёт центр Белграда и «0 км до центра» — это ложь
        return fields
    parts = [fields.get("street"), fields.get("opstina"), "Beograd", "Srbija"]
    query = ", ".join(str(p) for p in parts if p)
    coords = geocoder.geocode(query)
    if coords:
        fields["lat"], fields["lon"] = coords
        fields["geo_precision"] = "street" if fields.get("street") else "district"
    return fields


def _preserve_llm_fields(fields: dict, old: dict) -> dict:
    """Поля, которые собрал LLM, в Listing не лежат — при пересборке карточки их нельзя терять."""
    for key in ("title_ru", "description_ru"):
        if not fields.get(key) and old.get(key):
            fields[key] = old[key]
    return fields


def _old_fields(store: Store, property_id: int) -> dict:
    record = store.property(property_id)
    return json.loads(record["payload"]).get("fields", {}) if record else {}


def refresh_property(property_id: int, store: Store, geocoder: geo.Geocoder | None) -> None:
    """Пересобирает карточку из всех её объявлений: цена и фото могли измениться."""
    siblings = store.property_listings(property_id)
    if not siblings:
        return
    old = _old_fields(store, property_id)
    merged = merge(siblings)
    fields = ensure_coords(merged.fields, geocoder)
    fields["distance_km"] = geo.distance_to_center(fields.get("lat"), fields.get("lon"))
    fields = _preserve_llm_fields(fields, old)
    store.update_property(property_id, merged.to_dict() | {"fields": fields},
                          fields.get("price_eur"), fields.get("distance_km"))
    if old.get("price_eur") != fields.get("price_eur"):
        store.mark_unsent(property_id)
        log.info("цена изменилась: %s -> %s, карточка снова в очереди",
                 old.get("price_eur"), fields.get("price_eur"))


def process_listing(
    listing: Listing,
    store: Store,
    pool: list[Listing],
    filters,
    llm: LLMClient | None = None,
    geocoder: geo.Geocoder | None = None,
) -> tuple[str, int | None]:
    """Возвращает ('new'|'merged'|'skipped'|'borderline', property_id)."""
    # сохраняем всё: пул для дедупа должен быть шире фильтра отчёта
    already_linked = store.listing_property(listing.key)
    is_new_row = store.upsert_listing(listing)

    if already_linked:
        # видели раньше: объявление могло измениться (цена, фото, статус)
        if not is_new_row:
            refresh_property(already_linked, store, geocoder)
        return "skipped", already_linked

    if not filters.matches(listing.price_eur, listing.area_m2, listing.rooms, listing.opstina):
        log.info("не прошло фильтр: %s EUR, %s m2, %s комн.", listing.price_eur, listing.area_m2, listing.rooms)
        return "skipped", None

    if not is_new_row:
        log.info("объявление уже в базе без карточки, догоняем: %s", listing.key)

    existing_pid = store.listing_property(listing.key)
    if existing_pid:
        return "skipped", existing_pid

    match, score, borderline = dedup.find_match(listing, pool)
    if match:
        pid = store.listing_property(match.key)
        if pid:
            old = _old_fields(store, pid)
            siblings = store.property_listings(pid)
            merged = merge(siblings + [listing])
            fields = ensure_coords(merged.fields, geocoder)
            distance = geo.distance_to_center(fields.get("lat"), fields.get("lon"))
            fields["distance_km"] = distance
            fields = _preserve_llm_fields(fields, old)
            if llm:
                fields = enrich_with_llm(fields, llm)
            store.update_property(pid, merged.to_dict() | {"fields": fields}, fields.get("price_eur"), distance)
            store.link_listing(listing.key, pid)
            pool.append(listing)
            log.info("дубль: %s -> property %s (%s)", listing.key, pid, score.reasons if score else "")
            return "merged", pid

    merged = merge([listing])
    fields = ensure_coords(merged.fields, geocoder)
    fields["distance_km"] = geo.distance_to_center(fields.get("lat"), fields.get("lon"))
    if llm:
        fields = enrich_with_llm(fields, llm)
    pid = store.create_property(
        merged.to_dict() | {"fields": fields},
        fields.get("price_eur"),
        fields.get("distance_km"),
        listing_key=listing.key,  # карточка и привязка — одной транзакцией
    )
    pool.append(listing)
    if borderline:
        log.info("спорных пар: %s (лучшая %.2f)", len(borderline), borderline[0][1].score)
        return "borderline", pid
    return "new", pid


def publish(store: Store, property_id: int | None, poster, journal=None, force: bool = False) -> str:
    """Отправляет карточку в канал. 'posted' | 'skipped' (уже было) | 'failed'."""
    if not poster or not property_id:
        return "failed"
    record = store.property(property_id)
    if not record:
        return "failed"
    payload = json.loads(record["payload"])
    sources = payload.get("sources", [])
    keys = [f"{s.get('source')}:{s.get('source_id')}" for s in sources if s.get("source_id")]

    if journal is not None and keys and not force and journal.contains(keys):
        store.mark_sent(property_id)
        log.info("уже публиковалось, пропуск: %s", ", ".join(keys))
        return "skipped"

    if poster.post(payload.get("fields", {}), sources):
        store.mark_sent(property_id)
        if journal is not None and keys:
            journal.add(keys)
        return "posted"
    return "failed"


def publish_queue(
    store: Store,
    poster,
    journal=None,
    limit: int = 5,
    ttl_hours: float = 72,
    gap_seconds: float = 20,
) -> tuple[int, int, int]:
    """Публикует из очереди не больше limit штук. Возвращает (опубликовано, просрочено, осталось)."""
    now = time.time()
    pending = store.pending_properties(limit=1000)
    fresh: list[tuple[str, dict]] = []
    expired = 0

    for prop in pending:
        if ttl_hours and (now - prop["created_at"]) / 3600 > ttl_hours:
            store.mark_sent(prop["id"])
            expired += 1
            continue
        payload = json.loads(prop["payload"])
        published = str(payload.get("fields", {}).get("published_at") or "")
        fresh.append((published, prop))

    # свежие сверху; пустая дата уходит в конец
    fresh.sort(key=lambda item: item[0], reverse=True)

    posted = 0
    for _, prop in fresh:
        if posted >= limit:
            break
        result = publish(store, prop["id"], poster, journal)
        if result == "posted":
            posted += 1
            if posted < limit and gap_seconds:
                time.sleep(gap_seconds)

    return posted, expired, store.queue_size()


def run_cycle(
    store: Store,
    sources: list[str] | None = None,
    limit_per_site: int = 10,
    use_browser: bool = False,
    use_llm: bool = False,
    use_photos: bool = False,
    dry_run: bool = False,
    poster=None,
    journal=None,
    max_posts: int | None = None,
) -> tuple[CycleStats, list[dict]]:
    """Внешняя обёртка: не даёт двум циклам (таймер и /run) работать одновременно."""
    if not acquire_lock():
        log.warning("цикл уже выполняется, пропуск")
        return CycleStats(), []
    if journal is None:
        journal = PostedJournal(DATA_DIR / "posted.jsonl")
    try:
        return _run_cycle(
            store,
            sources=sources,
            limit_per_site=limit_per_site,
            use_browser=use_browser,
            use_llm=use_llm,
            use_photos=use_photos,
            dry_run=dry_run,
            poster=poster,
            journal=journal,
            max_posts=max_posts,
        )
    finally:
        release_lock()


def _run_cycle(
    store: Store,
    sources: list[str] | None = None,
    limit_per_site: int = 10,
    use_browser: bool = False,
    use_llm: bool = False,
    use_photos: bool = False,
    dry_run: bool = False,
    poster=None,
    journal=None,
    max_posts: int | None = None,
) -> tuple[CycleStats, list[dict]]:
    stats = CycleStats()
    if store.get_flag("parsing", "on") == "off":
        log.info("парсинг выключен командой /stop")
        return stats, []

    filters = store.get_filters()
    bootstrap = store.get_flag("bootstrap_done", "0") == "0"
    # публикация капается глобально, а не по площадкам
    if max_posts is None:
        try:
            max_posts = max(1, min(50, int(store.get_flag("max_posts", "5") or 5)))
        except ValueError:
            max_posts = 5
    else:
        max_posts = max(1, min(50, int(max_posts)))
    try:
        queue_ttl = max(1.0, float(store.get_flag("queue_ttl_h", "72") or 72))
    except ValueError:
        queue_ttl = 72.0
    # на первом прогоне переводить нечего: эти карточки не пойдут в канал
    llm = LLMClient(store) if use_llm and llm_enabled(store) and not bootstrap else None  # MOCK_LLM=1 — выключатель
    fetcher = Fetcher()
    geocoder = geo.Geocoder(store.conn)
    pool = store.recent_listings(days=45)
    new_properties: list[dict] = []
    posting = store.get_flag("posting", "on") == "on" and not bootstrap
    if bootstrap:
        log.info("первый цикл: наполняем базу без публикации в канал")

    # после /set_price уже сохранённые объявления должны попасть в отчёт без ожидания суток
    for listing in store.unlinked_listings(limit=100):
        if not listing.price_eur:
            continue
        if filters.matches(listing.price_eur, listing.area_m2, listing.rooms, listing.opstina):
            status, pid = process_listing(listing, store, pool, filters, llm, geocoder)
            if status == "new" and pid:
                record = store.property(pid)
                if record:
                    new_properties.append(json.loads(record["payload"]))
                stats.new_properties += 1

    selected = sources or [name for name, spec in parsers.SITES.items() if spec.enabled]

    for name in selected:
        spec = parsers.SITES.get(name)
        if not spec:
            log.warning("неизвестная площадка: %s", name)
            continue

        links: list[str] = []
        site_limit = min(limit_per_site, spec.max_items) if spec.max_items else limit_per_site
        # запас на уже виденное: на странице выдачи до 96 карточек
        candidate_limit = min(96, max(30, site_limit * 10))
        feeds: list[list[str]] = []
        for search_url in spec.search_urls:
            try:
                search_html = fetcher.get(
                    search_url, force_browser=use_browser or spec.browser,
                    proxy=spec.proxy, headless=spec.headless, profile=spec.profile,
                )
                # берём с запасом: часть ссылок уже видела, нужны следующие
                found = parsers.extract_links(
                    search_html, spec.base, spec.link_re,
                    limit=candidate_limit, must_contain=spec.link_contains,
                )
                feeds.append(found)
                log.info("%s: %s ссылок с %s", name, len(found), search_url)
            except Exception as exc:  # noqa: BLE001
                log.error("%s: выдача не получена (%s): %s", name, search_url, exc)
                stats.errors += 1

        # чередуем выдачи (дешёвые/свежие), затем отбрасываем уже виденное
        interleaved: list[str] = []
        for index in range(max((len(feed) for feed in feeds), default=0)):
            for feed in feeds:
                if index < len(feed):
                    interleaved.append(feed[index])

        interleaved = list(dict.fromkeys(interleaved))
        links = [
            url for url in interleaved
            if not store.was_seen(f"{name}:{parsers._source_id(url)}", hours=24)
        ][:site_limit]

        log.info("%s: %s новых ссылок из %s кандидатов (лимит %s)",
                 name, len(links), len(interleaved), site_limit)
        if not links:
            continue

        for url in links:
            key = f"{name}:{parsers._source_id(url)}"
            if store.was_seen(key, hours=24):
                stats.skipped_known += 1
                continue
            try:
                html = fetcher.get(
                    url, force_browser=use_browser or spec.browser,
                    proxy=spec.proxy, headless=spec.headless, profile=spec.profile,
                )
                listing = parsers.parse(html, url, name)
                stats.fetched += 1
                if listing.raw.get("page_type") in ("collection", "removed"):
                    log.info("%s: объявление снято (%s): %s", name, listing.raw.get("page_type"), url)
                    continue
                if listing.raw.get("daily"):
                    log.info("%s: посуточная аренда, пропуск: %s", name, url)
                    continue
                if not listing.price_eur:
                    log.debug("%s: нет цены, пропуск %s", name, url)
                    store.upsert_listing(listing)  # чтобы не дёргать карточку каждый цикл
                    continue
                stats.parsed += 1
                if use_photos:
                    hash_photos(listing)
                status, pid = process_listing(listing, store, pool, filters, llm, geocoder)
                if status == "new":
                    stats.new_properties += 1
                    record = store.property(pid) if pid else None
                    if record:
                        new_properties.append(json.loads(record["payload"]))
                elif status == "borderline":
                    stats.borderline += 1
                elif status == "merged":
                    stats.merged_into_existing += 1
                else:
                    stats.filtered += 1
            except (FetchError, Exception) as exc:  # noqa: BLE001
                log.error("%s: карточка не разобрана %s: %s", name, url, exc)
                stats.errors += 1
            time.sleep(random.uniform(0.6, 1.8))

    if not dry_run:
        for prop in new_properties:
            fields = prop.get("fields", {})
            log.info("\n%s", format_card(fields, prop.get("sources", [])))

    if bootstrap:
        # весь накопленный сток считаем известным: он уже не «новый»
        for prop in store.all_properties(limit=5000):
            payload = json.loads(prop["payload"])
            keys = [
                f"{s.get('source')}:{s.get('source_id')}"
                for s in payload.get("sources", []) if s.get("source_id")
            ]
            if journal is not None and keys:
                journal.add(keys)
            if not prop["sent"]:
                store.mark_sent(prop["id"])
        store.set_flag("bootstrap_done", "1")
        log.info("первый цикл завершён: карточек в базе %s, публикация начнётся со следующего", len(new_properties))
    elif posting:
        posted, expired, queued = publish_queue(
            store, poster, journal, limit=max_posts, ttl_hours=queue_ttl
        )
        stats.posted = posted
        stats.expired = expired
        stats.queued = queued
        log.info("публикация: %s шт., просрочено %s, в очереди %s", posted, expired, queued)
    else:
        stats.queued = store.queue_size()

    return stats, new_properties
