from realtybot import dedup
from realtybot.models import Listing


def make(source: str, sid: str, **kwargs) -> Listing:
    base = dict(
        source=source,
        source_id=sid,
        url=f"https://{source}/{sid}",
        price_eur=450,
        area_m2=45,
        rooms=2,
        opstina="Чукарица",
        street="Zdravka Jovanovića",
    )
    base.update(kwargs)
    return Listing(**base)


def test_same_listing_different_sources_is_duplicate():
    a = make("oglasi", "1", photo_hashes=[0b1010 << 60, 0b1100 << 50])
    b = make("4zida", "2", price_eur=460,
             photo_hashes=[(0b1010 << 60) | 1, (0b1100 << 50) | 3])
    score = dedup.score_pair(a, b)
    assert score.score >= dedup.DUP_THRESHOLD
    assert score.matched_photos == 2


def test_different_flats_not_duplicate():
    a = make("oglasi", "1", photo_hashes=[0xAAAA, 0xBBBB])
    b = make("4zida", "2", street="Nemanjina", area_m2=62, price_eur=520,
             photo_hashes=[0xCCCC, 0xDDDD])
    score = dedup.score_pair(a, b)
    assert score.score < dedup.DUP_THRESHOLD


def test_blocking_rejects_other_district():
    a = make("oglasi", "1", photo_hashes=[0xAAAA])
    b = make("4zida", "2", opstina="Звездара", photo_hashes=[0xAAAA], street="Preševska")
    assert not dedup.compatible(a, b)


def test_same_source_same_id_rejected():
    a = make("oglasi", "1")
    assert not dedup.compatible(a, a)


def test_no_photos_falls_back_to_text_and_price():
    a = make("oglasi", "1", title="Dvosoban stan Bele vode 45m2")
    b = make("cityexpert", "2", title="Dvosoban stan Bele vode 45m2")
    score = dedup.score_pair(a, b)
    assert score.score >= dedup.DUP_THRESHOLD


def test_find_match_returns_duplicate():
    a = make("oglasi", "1", photo_hashes=[0xAAAA, 0xBBBB])
    b = make("4zida", "2", photo_hashes=[0xAAAA, 0xBBBB])
    c = make("halooglasi", "3", price_eur=900, area_m2=70, rooms=3,
             opstina="Звездара", photo_hashes=[0x1111, 0x2222])
    match, score, borderline = dedup.find_match(a, [b, c])
    assert match is b
    assert score.score >= dedup.DUP_THRESHOLD
    assert borderline == []


def test_borderline_reported():
    a = make("oglasi", "1", photo_hashes=[0xAAAA, 0xBBBB])
    b = make("4zida", "2", price_eur=470, photo_hashes=[0xAAAA, 0xBBBB | 0x3F])
    score = dedup.score_pair(a, b)
    assert dedup.REVIEW_THRESHOLD <= score.score


def test_empty_texts_are_not_similar():
    assert dedup.text_similarity("", "") == 0.0
    assert dedup.text_similarity(None, None) == 0.0
    assert dedup.trigrams("") == set()


def test_same_numbers_without_street_different_districts_not_duplicate():
    """Разные районы без улиц — разные объекты, даже если цифры совпали."""
    a = make("oglasi", "1", opstina="Чукарица", street=None, photo_hashes=[])
    b = make("4zida", "2", opstina="Звездара", street=None, photo_hashes=[])
    assert not dedup.compatible(a, b)
    assert dedup.score_pair(a, b).score < dedup.DUP_THRESHOLD


def test_two_photos_override_price_gap():
    """Агент поднял цену на 20 % — фото важнее блокинга по цене."""
    a = make("oglasi", "1", price_eur=400, photo_hashes=[0xAAAA, 0xBBBB])
    b = make("4zida", "2", price_eur=480, photo_hashes=[0xAAAA, 0xBBBB])
    assert dedup.compatible(a, b)
    assert dedup.score_pair(a, b).score >= dedup.DUP_THRESHOLD


def test_one_photo_and_same_street_is_duplicate():
    a = make("oglasi", "1", photo_hashes=[0xAAAA, 0xBBBB])
    b = make("4zida", "2", photo_hashes=[0xAAAA, 0xCCCC])
    score = dedup.score_pair(a, b)
    assert score.matched_photos == 1
    assert score.score >= dedup.DUP_THRESHOLD


def test_reuploaded_photos_same_street_and_price_is_duplicate():
    """Фото перезалиты, но адрес и цена совпадают — это тот же объект."""
    a = make("oglasi", "1", photo_hashes=[0x1111, 0x2222])
    b = make("4zida", "2", photo_hashes=[0xAAAA, 0xBBBB])
    assert dedup.score_pair(a, b).score >= dedup.DUP_THRESHOLD
