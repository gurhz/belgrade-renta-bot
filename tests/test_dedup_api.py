"""Дедуп на реальных JPEG через локальный мок-API.

Тесты не ходят в сеть: `tests/mockapi.py` поднимает HTTP-сервер на 127.0.0.1
и отдаёт детерминированные фото квартиры в вариантах base / crop / resize /
q40 / bright / watermark / flip. Здесь проверяется весь путь, который в бою
проходит `hash_photos` -> `dhash` -> `score_pair` / `find_match`.
"""
from __future__ import annotations

import io

import httpx
import pytest
from PIL import Image

from mockapi import serve
from realtybot import dedup
from realtybot.fetch import fetch_image
from realtybot.models import Listing
from realtybot.photo import dhash, hamming
from realtybot.pipeline import hash_photos

TIMEOUT = 5.0


@pytest.fixture(scope="module")
def api():
    with serve() as server:
        yield server


@pytest.fixture(scope="module", autouse=True)
def _fast_local_http():
    """На Windows httpx тратит ~0.2 с на новый SSL-контекст при каждом Client.

    Для localhost HTTPS не нужен, поэтому кешируем контекст: `fetch_image`
    работает как есть, просто не пересобирает TLS на каждый запрос.
    """
    from httpx._transports import default as httpx_transport

    try:
        context = httpx_transport.create_ssl_context()
    except AttributeError:  # приватный API httpx переехал — просто не ускоряем
        yield
        return

    patcher = pytest.MonkeyPatch()
    patcher.setattr(httpx_transport, "create_ssl_context", lambda *args, **kwargs: context)
    yield
    patcher.undo()


@pytest.fixture(autouse=True)
def _localhost_only(monkeypatch):
    """fetch_image не должен уходить через системный прокси в локальный мок."""
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")


def make_listing(api, source: str, source_id: str, slug: str, variants: list[str], **overrides) -> Listing:
    """Объявление с фото из мока; хеши считаются тем же путём, что в пайплайне."""
    data = dict(
        source=source,
        source_id=source_id,
        url=api.listing_url(slug),
        title="Dvosoban stan, 45 m2, Čukarica",
        price_eur=450,
        area_m2=45,
        rooms=2,
        street="Zdravka Jovanovića 12",
        opstina="Čukarica",
        photos=[api.img_url(slug, variant) for variant in variants],
    )
    data.update(overrides)
    listing = Listing(**data)
    hash_photos(listing)
    return listing


def test_hash_photos_downloads_images_from_mock_api(api):
    """hash_photos реально скачивает JPEG с сервера и заполняет photo_hashes."""
    photos = [api.img_url("flat-a", "base"), api.img_url("flat-a", "resize")]
    listing = Listing(source="oglasi", source_id="1", url=api.listing_url("flat-a"), photos=photos)
    assert listing.photo_hashes == []

    hash_photos(listing, limit=5)

    assert len(listing.photo_hashes) == 2
    assert all(isinstance(h, int) and 0 <= h < 2**64 for h in listing.photo_hashes)
    # хеш ровно тот, что даёт прямой dhash скачанных байтов
    assert listing.photo_hashes == [dhash(fetch_image(url)) for url in photos]

    hash_photos(listing, limit=1)
    assert len(listing.photo_hashes) == 1


def test_same_flat_on_two_sites_is_duplicate(api):
    """base+crop и resize+q40+watermark сняты с одного объекта — это дубль."""
    a = make_listing(api, "oglasi", "1", "flat-a", ["base", "crop"])
    b = make_listing(api, "4zida", "2", "flat-a", ["resize", "q40", "watermark"], price_eur=465)

    assert len(a.photo_hashes) == 2
    assert len(b.photo_hashes) == 3

    score = dedup.score_pair(a, b)
    assert score.matched_photos >= 2
    assert score.score >= dedup.DUP_THRESHOLD

    match, best, borderline = dedup.find_match(a, [b])
    assert match is b
    assert best is not None and best.score >= dedup.DUP_THRESHOLD
    assert borderline == []


def test_photo_variants_keep_the_hash(api):
    """Кроп 8 %, ресайз 50 % и q40 не должны уводить dHash за допуск 6 бит."""
    base = dhash(fetch_image(api.img_url("flat-a", "base")))
    for variant in ("crop", "resize", "q40"):
        assert hamming(base, dhash(fetch_image(api.img_url("flat-a", variant)))) <= 6


def test_same_numbers_different_photos_not_duplicate(api):
    """Цена, площадь, комнаты и район совпадают, но фото разные — не дубль.

    Улицы намеренно разные: правило «фото перезалиты, но адрес и цена совпали»
    иначе само по себе дало бы 0.86.
    """
    a = make_listing(api, "oglasi", "1", "flat-sunny", ["base", "crop"], street="Nemanjina 4")
    b = make_listing(api, "4zida", "2", "flat-nordic", ["base", "crop"], street="Kneza Miloša 8")

    assert (a.price_eur, a.area_m2, a.rooms, a.opstina) == (b.price_eur, b.area_m2, b.rooms, b.opstina)
    assert dedup.compatible(a, b)
    assert hamming(a.photo_hashes[0], b.photo_hashes[0]) > 6

    score = dedup.score_pair(a, b)
    assert score.matched_photos == 0
    assert score.score < dedup.DUP_THRESHOLD

    match, _, _ = dedup.find_match(a, [b])
    assert match is None


def test_mirrored_photo_is_not_matched(api):
    """Известное ограничение: dHash не инвариантен к зеркалу.

    dHash сравнивает только левый и правый соседние отсчёты, поэтому
    отражённый кадр того же объекта даёт hamming > 6 и по фото не склеивается.
    Если агенты начнут зеркалить фотографии, понадобится второй хеш от
    отражённой картинки; пока это осознанно не чинится.
    """
    a = make_listing(api, "oglasi", "1", "flat-flip", ["base"], street="Nemanjina 4")
    b = make_listing(api, "4zida", "2", "flat-flip", ["flip"], street="Bulevar oslobođenja 2")

    assert hamming(a.photo_hashes[0], b.photo_hashes[0]) > 6

    score = dedup.score_pair(a, b)
    assert score.matched_photos == 0
    assert score.score < dedup.DUP_THRESHOLD

    match, _, _ = dedup.find_match(a, [b])
    assert match is None


def test_brightness_and_watermark_do_not_break_the_match(api):
    """Яркость +12 % и полупрозрачный водяной знак не мешают дедупу."""
    base = dhash(fetch_image(api.img_url("flat-water", "base")))
    for variant in ("bright", "watermark"):
        assert hamming(base, dhash(fetch_image(api.img_url("flat-water", variant)))) <= 6

    a = make_listing(api, "oglasi", "1", "flat-water", ["base", "crop"])
    b = make_listing(api, "4zida", "2", "flat-water", ["bright", "watermark"])
    score = dedup.score_pair(a, b)
    assert score.matched_photos >= 2
    assert score.score >= dedup.DUP_THRESHOLD


def test_listing_page_serves_og_image(api):
    """/listing отдаёт карточку с og:image, а картинка по ссылке — живой JPEG."""
    page = httpx.get(api.listing_url("flat-a"), timeout=TIMEOUT, trust_env=False)
    assert page.status_code == 200
    assert 'property="og:image"' in page.text
    assert api.img_url("flat-a", "base") in page.text
    assert page.text.count("<img") == 2

    image = httpx.get(api.img_url("flat-a", "base"), timeout=TIMEOUT, trust_env=False)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    assert image.content.startswith(b"\xff\xd8")
    assert Image.open(io.BytesIO(image.content)).size == (640, 420)


def test_mock_api_rejects_unknown_paths(api):
    assert httpx.get(api.img_url("flat-a", "nope"), timeout=TIMEOUT, trust_env=False).status_code == 404
    assert httpx.get(f"{api.base_url}/nope", timeout=TIMEOUT, trust_env=False).status_code == 404
    assert httpx.get(f"{api.base_url}/img/{'x' * 100}/base", timeout=TIMEOUT, trust_env=False).status_code == 404
