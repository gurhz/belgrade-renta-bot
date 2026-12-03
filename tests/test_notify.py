from realtybot.notify import photo_urls
from realtybot.pipeline import publish
from realtybot.report import format_caption, format_card
from realtybot.storage import Store, connect


def test_caption_fits_telegram_limit():
    fields = {"title": "Очень длинный заголовок " * 10, "price_eur": 400,
              "area_m2": 45, "distance_km": 6.2, "description_ru": "б" * 3000}
    caption = format_caption(fields, [{"source": "oglasi", "url": "https://a"}])

    assert len(caption) <= 1024
    assert "400 €" in caption
    assert "6.2 км" in caption


def test_caption_without_description():
    caption = format_caption({"title": "x", "price_eur": 300}, [])
    assert len(caption) <= 1024
    assert "300 €" in caption


def test_photo_urls_keep_avif_and_webp():
    """cityexpert отдаёт .avif (внутри JPEG), 4zida — .webp. Раньше они отсекались."""
    fields = {"photos": [
        "https://img.cityexpert.rs/a.avif",
        "https://resizer2.4zida.rs/b.webp",
        "https://media.oglasi.rs/c.jpg",
        "ftp://bad/d.jpg",
        "not-a-url",
    ]}
    urls = photo_urls(fields)

    assert len(urls) == 3
    assert urls[0].endswith(".avif")
    assert urls[1].endswith(".webp")


def test_photo_urls_cap_at_ten():
    fields = {"photos": [f"https://x/{i}.jpg" for i in range(20)]}
    assert len(photo_urls(fields)) == 10


def test_card_shows_dash_for_missing_fields():
    card = format_card({"title": "x", "price_eur": 400}, [])
    assert "📅 Опубликовано: —" in card
    assert "🅿️ Парковка: —" in card
    assert "Телефон" not in card
    assert "Животные: не указано" in card
    assert "👤 Не указано" in card


def test_card_shows_seller_availability_and_pets():
    card = format_card(
        {
            "price_eur": 400,
            "title": "x",
            "parking": False,
            "published_at": "2026-11-22T18:13:18+01:00",
            "seller": "agency_no_fee",
            "available_from": "Odmah",
        },
        [],
    )
    assert "22.11.2026" in card
    assert "Парковка: нет" in card
    assert "Агентство (без комиссии для арендатора)" in card
    assert "Заселение: Сразу" in card
    assert "Животные: не указано" in card


def test_card_prefers_russian_title():
    card = format_card({"title": "Stan za izdavanje", "title_ru": "Квартира в аренду", "price_eur": 400}, [])
    assert "Квартира в аренду" in card
    assert "Stan za izdavanje" not in card


def test_card_uses_infostan_label():
    card = format_card({"title": "x", "price_eur": 400, "infostan_eur": 86.15}, [])
    assert "Коммунальные платежи (Инфостан): 86.15 €" in card


class FakePoster:
    def __init__(self, ok: bool):
        self.ok = ok
        self.calls = 0

    def post(self, fields, sources) -> bool:
        self.calls += 1
        return self.ok


class FakeJournal:
    def __init__(self, known: bool):
        self.known = known
        self.added: list[str] = []

    def contains(self, keys) -> bool:
        return self.known

    def add(self, keys) -> None:
        self.added.extend(keys)


def make_property(store: Store, title: str = "x") -> int:
    return store.create_property(
        {"fields": {"title": title}, "sources": [{"source": "oglasi", "source_id": "1", "url": "u"}]},
        400, 1.0,
    )


def test_publish_marks_sent_on_success(tmp_path):
    store = Store(connect(tmp_path / "pub.sqlite3"))

    ok_id = make_property(store, "ok")
    assert publish(store, ok_id, FakePoster(True)) == "posted"
    assert store.property(ok_id)["sent"] == 1

    bad_id = make_property(store, "bad")
    assert publish(store, bad_id, FakePoster(False)) == "failed"
    assert store.property(bad_id)["sent"] == 0


def test_publish_skips_already_posted(tmp_path):
    store = Store(connect(tmp_path / "pub2.sqlite3"))
    journal = FakeJournal(known=True)
    poster = FakePoster(True)

    pid = make_property(store)

    assert publish(store, pid, poster, journal) == "skipped"
    assert poster.calls == 0
    assert store.property(pid)["sent"] == 1


def test_publish_writes_journal_after_success(tmp_path):
    store = Store(connect(tmp_path / "pub3.sqlite3"))
    journal = FakeJournal(known=False)

    pid = make_property(store)
    assert publish(store, pid, FakePoster(True), journal) == "posted"
    assert journal.added == ["oglasi:1"]


def test_publish_force_ignores_journal(tmp_path):
    """/rep должен уметь перепостить карточку, которую журнал считает опубликованной."""
    store = Store(connect(tmp_path / "pub5.sqlite3"))
    journal = FakeJournal(known=True)
    poster = FakePoster(True)

    pid = make_property(store)
    assert publish(store, pid, poster, journal, force=True) == "posted"
    assert poster.calls == 1
    assert journal.added == ["oglasi:1"]


def test_publish_without_poster_is_noop(tmp_path):
    store = Store(connect(tmp_path / "pub4.sqlite3"))
    pid = make_property(store)

    assert publish(store, pid, None) == "failed"
    assert store.property(pid)["sent"] == 0
