"""CLI. Всё, что нужно для отладки и запуска по cron."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from realtybot import dedup, parsers  # noqa: E402
from realtybot.config import DB_PATH, LLM_HARD_CAP_CNY  # noqa: E402
from realtybot.fetch import Fetcher  # noqa: E402
from realtybot.llm import BudgetExceeded, LLMClient  # noqa: E402
from realtybot.models import Listing  # noqa: E402
from realtybot.pipeline import run_cycle  # noqa: E402
from realtybot.report import format_card  # noqa: E402
from realtybot.storage import Store, connect  # noqa: E402


def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )


def cmd_init(_args) -> None:
    store = Store(connect())
    store.set_flag("parsing", "on")
    print(f"БД готова: {DB_PATH}")


def cmd_parse(args) -> None:
    source = args.source
    path = Path(args.target)
    if path.exists():
        html = path.read_text(encoding="utf-8", errors="ignore")
        url = f"file:///{path.as_posix()}"
    else:
        html = Fetcher().get(args.target, force_browser=args.browser)
        url = args.target

    if not source:
        host = args.target if not path.exists() else ""
        source = next((name for name in parsers.SITES if name in host), "generic")

    listing = parsers.parse(html, url, source)
    print(json.dumps(listing.to_dict(), ensure_ascii=False, indent=2))

    if listing.price_eur:
        print("\n--- карточка ---\n")
        print(format_card(listing.to_dict() | {"conflicts": []}, [{"source": listing.source, "url": listing.url}]))


def cmd_cycle(args) -> None:
    store = Store(connect())
    sources = [s.strip() for s in args.sources.split(",")] if args.sources else None

    poster = None
    if not args.no_post:
        from realtybot.notify import ChannelPoster

        poster = ChannelPoster()

    stats, new = run_cycle(
        store,
        sources=sources,
        limit_per_site=args.limit,
        use_browser=args.browser,
        use_llm=not args.no_llm,
        use_photos=args.photos,
        dry_run=args.dry_run,
        poster=poster,
        max_posts=args.max_posts,
    )
    print(json.dumps(stats.__dict__, ensure_ascii=False, indent=2))
    if new:
        print(f"новых объектов: {len(new)}")


def cmd_post_check(_args) -> None:
    from realtybot.notify import ChannelPoster

    poster = ChannelPoster()
    chat_id = poster.check_rights()
    print(f"канал доступен: {chat_id}")
    print(f"бот админ и может публиковать")


def cmd_report(args) -> None:
    store = Store(connect())
    pending = store.pending_properties(limit=args.limit)
    if not pending:
        print("Новых объектов нет.")
        return
    for prop in pending:
        payload = json.loads(prop["payload"])
        print(format_card(payload.get("fields", {}), payload.get("sources", [])))
        print("\n" + "-" * 50 + "\n")
        if args.mark_sent:
            store.mark_sent(prop["id"])


def cmd_budget(_args) -> None:
    store = Store(connect())
    spent = store.total_spend()
    print(f"Лимит: {LLM_HARD_CAP_CNY:.2f} CNY")
    print(f"Потрачено: {spent:.4f} CNY")
    print(f"Остаток: {LLM_HARD_CAP_CNY - spent:.4f} CNY")


def cmd_llm_check(_args) -> None:
    store = Store(connect())
    client = LLMClient(store, mock=False)
    text = (
        "Izdaje se dvosoban stan, 45 m2, Bele vode, 400 EUR mesečno. "
        "Depozit 400 EUR, infostan oko 60 EUR, minimalni zakup 12 meseci. Namešten."
    )
    data = client.enrich(text, force=True)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"\nпотрачено: {store.total_spend():.4f} CNY")


def cmd_dedup_demo(_args) -> None:
    base = dict(price_eur=450, area_m2=45, rooms=2, opstina="Чукарица", street="Zdravka Jovanovića")
    a = Listing(source="oglasi", source_id="1", url="https://a/1", photo_hashes=[0b1010 << 60, 0b1100 << 50], **base)
    b = Listing(source="4zida", source_id="2", url="https://b/2",
                photo_hashes=[(0b1010 << 60) | 0b1, (0b1100 << 50) | 0b11],
                **{**base, "price_eur": 460, "title": "Dvosoban stan Bele vode"})
    c = Listing(source="halooglasi", source_id="3", url="https://c/3",
                price_eur=900, area_m2=70, rooms=3, opstina="Звездара",
                photo_hashes=[0xFFFF, 0xAAAA])

    for other in (b, c):
        score = dedup.score_pair(a, other)
        print(f"{a.source} vs {other.source}: {score.score:.3f}  {score.reasons}")

    match, score, borderline = dedup.find_match(a, [b, c])
    print("\nлучший дубль:", match.source if match else None, "оценка:", score.score if score else None)
    print("спорных:", len(borderline))


def cmd_serve(args) -> None:
    from realtybot.bot import Bot

    Bot(Store(connect()), schedule=not getattr(args, "no_scheduler", False)).run_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="realty-bot")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init").set_defaults(func=cmd_init)

    p = sub.add_parser("parse", help="разобрать локальный файл или URL")
    p.add_argument("target")
    p.add_argument("--source", default=None)
    p.add_argument("--browser", action="store_true")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("cycle", help="один проход по площадкам")
    p.add_argument("--sources", default=None, help="oglasi,4zida,...")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--browser", action="store_true")
    p.add_argument("--photos", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-post", action="store_true", help="не публиковать в канал")
    p.add_argument("--no-llm", action="store_true", help="без перевода и извлечения полей")
    p.add_argument("--max-posts", type=int, default=None, help="сколько опубликовать за этот прогон")
    p.set_defaults(func=cmd_cycle)

    p = sub.add_parser("post-check", help="проверить канал и права бота")
    p.set_defaults(func=cmd_post_check)

    p = sub.add_parser("report")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--mark-sent", action="store_true")
    p.set_defaults(func=cmd_report)

    sub.add_parser("budget").set_defaults(func=cmd_budget)
    sub.add_parser("llm-check").set_defaults(func=cmd_llm_check)
    sub.add_parser("dedup-demo").set_defaults(func=cmd_dedup_demo)

    p = sub.add_parser("serve", help="Telegram-бот и планировщик")
    p.add_argument("--no-scheduler", action="store_true", help="без автозапуска цикла")
    p.set_defaults(func=cmd_serve)

    args = parser.parse_args()
    setup_logging(args.verbose)
    args.func(args)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    main()
