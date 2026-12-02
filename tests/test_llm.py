from realtybot.llm import _normalize


def test_normalize_rejects_non_dict():
    assert _normalize([1, 2, 3]) == {}
    assert _normalize("строка") == {}
    assert _normalize(None) == {}


def test_normalize_coerces_string_numbers_and_bools():
    data = _normalize({
        "title_ru": "Квартира",
        "description_ru": ["не строка"],
        "infostan_eur": "60",
        "deposit_eur": "n/a",
        "min_term_months": "12",
        "furnished": "false",
        "pets_allowed": "true",
        "available_from": "odmah",
    })

    assert data["title_ru"] == "Квартира"
    assert "description_ru" not in data
    assert data["infostan_eur"] == 60.0
    assert "deposit_eur" not in data
    assert data["min_term_months"] == 12
    assert data["furnished"] is False
    assert data["pets_allowed"] is True
    assert data["available_from"] == "odmah"


def test_normalize_drops_absurd_values():
    data = _normalize({"infostan_eur": -5, "min_term_months": 0, "deposit_eur": "inf"})
    assert "infostan_eur" not in data
    assert "min_term_months" not in data
    assert "deposit_eur" not in data
