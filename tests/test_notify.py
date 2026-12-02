from realtybot.pipeline import publish
from realtybot.report import format_caption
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


class FakePoster:
    def __init__(self, ok: bool):
        self.ok = ok
        self.calls = 0

    def post(self, fields, sources) -> bool:
        self.calls += 1
        return self.ok


def test_publish_marks_sent_only_on_success(tmp_path):
    store = Store(connect(tmp_path / "pub.sqlite3"))

    ok_id = store.create_property({"fields": {"title": "ok"}, "sources": []}, 400, 1.0)
    assert publish(store, ok_id, FakePoster(True)) is True
    assert store.property(ok_id)["sent"] == 1

    bad_id = store.create_property({"fields": {"title": "bad"}, "sources": []}, 400, 1.0)
    assert publish(store, bad_id, FakePoster(False)) is False
    assert store.property(bad_id)["sent"] == 0


def test_publish_without_poster_is_noop(tmp_path):
    store = Store(connect(tmp_path / "pub2.sqlite3"))
    pid = store.create_property({"fields": {"title": "x"}, "sources": []}, 400, 1.0)

    assert publish(store, pid, None) is False
    assert store.property(pid)["sent"] == 0
