"""Интеграционный тест сквозного потока: два источника -> одна карточка."""
import json

from realtybot.config import Filters
from realtybot.models import Listing
from realtybot.pipeline import llm_enabled, process_listing, publish_queue
from realtybot.storage import Store, connect


def make_store(tmp_path) -> Store:
    store = Store(connect(tmp_path / "test.sqlite3"))
    store.set_filters(Filters(price_max=4000))
    return store


def oglasi_listing() -> Listing:
    return Listing(
        source="oglasi", source_id="4014974", url="https://oglasi/4014974",
        title="IZDAJEM STAN NA BELIM VODAMA",
        price_eur=400, area_m2=45, rooms=2, floor="2",
        street="Zdravka Jovanovića", opstina="Чукарица",
        lat=44.7502, lon=20.4105, geo_precision="exact",
        description="Izdaje se svetao dvosoban stan, 45 m2, Bele vode.",
        photos=["a.jpg", "b.jpg", "c.jpg"],
    )


def cityexpert_duplicate() -> Listing:
    """Тот же объект, переписанный агентством: другая цена, есть Infostan, нет координат."""
    return Listing(
        source="cityexpert", source_id="45837", url="https://cityexpert/45837",
        title="Dvosoban stan Bele vode, 45m2",
        price_eur=420, area_m2=45, rooms=2, floor="2",
        street="Zdravka Jovanovića", opstina="Чукарица",
        description="Namešten dvosoban stan u Bele vodama, blizu autobusa. " * 2,
        photos=["c.jpg", "d.jpg"],
        infostan_eur=8.55, deposit_eur=400, min_term_months=12,
    )


def test_two_sources_become_one_property(tmp_path):
    store = make_store(tmp_path)
    pool: list[Listing] = []

    status, pid1 = process_listing(oglasi_listing(), store, pool, store.get_filters(), geocoder=None)
    assert status == "new"
    assert pid1

    status, pid2 = process_listing(cityexpert_duplicate(), store, pool, store.get_filters(), geocoder=None)
    assert status == "merged"
    assert pid2 == pid1

    record = store.property(pid1)
    payload = json.loads(record["payload"])
    fields = payload["fields"]

    assert fields["price_eur"] == 400                 # минимальная цена
    assert fields["infostan_eur"] == 8.55             # с cityexpert
    assert payload["field_sources"]["infostan_eur"] == "cityexpert"
    assert fields["lat"] == 44.7502                   # координаты с oglasi
    assert len(payload["sources"]) == 2
    assert store.total_spend() == 0


def test_second_run_does_not_duplicate(tmp_path):
    store = make_store(tmp_path)
    pool: list[Listing] = []

    process_listing(oglasi_listing(), store, pool, store.get_filters(), geocoder=None)
    status, _ = process_listing(oglasi_listing(), store, pool, store.get_filters(), geocoder=None)

    assert status == "skipped"
    assert store.conn.execute("SELECT COUNT(*) c FROM properties").fetchone()["c"] == 1


def test_filter_still_saves_listing(tmp_path):
    store = make_store(tmp_path)
    store.set_filters(Filters(price_max=300))
    expensive = oglasi_listing()

    status, _ = process_listing(expensive, store, pool=[], filters=store.get_filters(), geocoder=None)

    assert status == "skipped"
    assert store.conn.execute("SELECT COUNT(*) c FROM listings").fetchone()["c"] == 1
    assert store.conn.execute("SELECT COUNT(*) c FROM properties").fetchone()["c"] == 0


def test_llm_switch_is_stored_in_settings(tmp_path):
    """Перевод выключается из бота: флаг в settings, а не в .env."""
    store = make_store(tmp_path)

    assert llm_enabled(store) is True
    store.set_flag("llm", "off")
    assert llm_enabled(store) is False
    store.set_flag("llm", "on")
    assert llm_enabled(store) is True


def test_price_range_filter():
    filters = Filters(price_min=300, price_max=1200)

    assert filters.matches(500, 40, 2, None) is True
    assert filters.matches(200, 40, 2, None) is False
    assert filters.matches(1500, 40, 2, None) is False
    assert filters.matches(None, 40, 2, None) is True


class FakePoster:
    def __init__(self, ok: bool = True):
        self.ok = ok
        self.calls = 0

    def post(self, fields, sources) -> bool:
        self.calls += 1
        return self.ok


def make_property(store, title: str, published: str = "") -> int:
    return store.create_property(
        {
            "fields": {"title": title, "published_at": published},
            "sources": [{"source": "oglasi", "source_id": title, "url": "u"}],
        },
        400, 1.0,
    )


def test_publish_queue_caps_and_orders(tmp_path):
    store = make_store(tmp_path)
    old = make_property(store, "old", "2026-11-01")
    newest = make_property(store, "newest", "2026-12-01")
    middle = make_property(store, "middle", "2026-11-15")

    posted, expired, queued = publish_queue(
        store, FakePoster(True), journal=None, limit=2, ttl_hours=0, gap_seconds=0
    )

    assert (posted, expired, queued) == (2, 0, 1)
    assert store.property(newest)["sent"] == 1
    assert store.property(middle)["sent"] == 1
    assert store.property(old)["sent"] == 0


def test_publish_queue_expires_old_cards(tmp_path):
    store = make_store(tmp_path)
    pid = make_property(store, "stale", "2026-11-01")
    store.conn.execute(
        "UPDATE properties SET created_at = created_at - 80*3600 WHERE id = ?", (pid,)
    )
    store.conn.commit()
    poster = FakePoster(True)

    posted, expired, queued = publish_queue(
        store, poster, journal=None, limit=5, ttl_hours=72, gap_seconds=0
    )

    assert (posted, expired, queued) == (0, 1, 0)
    assert poster.calls == 0
    assert store.property(pid)["sent"] == 1


def test_publish_queue_respects_limit_zero_pending(tmp_path):
    store = make_store(tmp_path)
    posted, expired, queued = publish_queue(store, FakePoster(True), None, limit=5, gap_seconds=0)

    assert (posted, expired, queued) == (0, 0, 0)


class FakeGeocoder:
    def __init__(self):
        self.calls = 0

    def geocode(self, query: str):
        self.calls += 1
        return (44.8, 20.46)


def test_no_address_is_not_geocoded():
    """Без улицы и општины геокодер вернёт центр Белграда — это ложные «0 км»."""
    from realtybot.pipeline import ensure_coords

    geocoder = FakeGeocoder()
    fields = ensure_coords({"lat": None, "lon": None}, geocoder)

    assert geocoder.calls == 0
    assert fields.get("lat") is None


def test_price_change_refreshes_property(tmp_path):
    store = make_store(tmp_path)
    pool: list[Listing] = []
    _, pid = process_listing(oglasi_listing(), store, pool, store.get_filters(), geocoder=None)
    store.mark_sent(pid)

    changed = oglasi_listing()
    changed.price_eur = 350
    process_listing(changed, store, pool, store.get_filters(), geocoder=None)

    payload = json.loads(store.property(pid)["payload"])
    assert payload["fields"]["price_eur"] == 350
    assert store.property(pid)["sent"] == 0  # карточка снова в очереди на отправку
