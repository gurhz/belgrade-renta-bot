from realtybot.report import format_card, format_digest


def test_card_escapes_html_from_listing():
    card = format_card(
        {
            "title": "Stan <b>&</b> 45m2",
            "price_eur": 400,
            "opstina": "A & B",
            "description": "opis <script>alert(1)</script>",
        },
        [{"source": "oglasi", "url": "https://x/?a=1&b=2"}],
    )
    assert "<script>" not in card
    assert "&lt;script&gt;" in card
    assert "A &amp; B" in card
    assert "a=1&amp;b=2" in card


def test_card_without_distance_shows_dash():
    card = format_card({"price_eur": 300, "title": "x"}, [])
    assert "До центра: —" in card


def test_card_with_distance_and_precision():
    card = format_card(
        {"price_eur": 300, "title": "x", "lat": 44.75, "lon": 20.41, "geo_precision": "street"},
        [],
    )
    assert "До центра: ~" in card
    assert "(примерно)" in card


def test_digest_escapes_titles():
    text = format_digest([{"fields": {"price_eur": 400, "title": "A & B", "rooms": 2}}])
    assert "A &amp; B" in text


def test_card_survives_string_numbers():
    """LLM может вернуть числа строками — карточка не должна падать."""
    card = format_card(
        {"price_eur": "400", "area_m2": "45", "distance_km": "6.5", "title": "x"}, []
    )
    assert "400 €" in card
    assert "45 м²" in card
    assert "6.5 км" in card
