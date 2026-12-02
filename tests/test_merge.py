from realtybot.merge import merge
from realtybot.models import Listing


def test_merge_takes_cheapest_price_and_cityexpert_costs():
    oglasi = Listing(
        source="oglasi", source_id="1", url="u1",
        price_eur=400, area_m2=45, rooms=2, street="Zdravka Jovanovića",
        lat=44.75, lon=20.41, geo_precision="exact", description="короткое",
        photos=["a.jpg", "b.jpg"],
    )
    city = Listing(
        source="cityexpert", source_id="2", url="u2",
        price_eur=450, area_m2=45, rooms=2, street="Zdravka Jovanovića",
        infostan_eur=8.55, deposit_eur=450, description="длинное описание квартиры",
        photos=["b.jpg", "c.jpg"],
    )

    merged = merge([oglasi, city])

    assert merged.fields["price_eur"] == 400
    assert merged.fields["infostan_eur"] == 8.55
    assert merged.field_sources["infostan_eur"] == "cityexpert"
    assert merged.fields["lat"] == 44.75
    assert merged.field_sources["lat"] == "oglasi"
    assert set(merged.fields["photos"]) == {"a.jpg", "b.jpg", "c.jpg"}
    assert len(merged.fields["photos"]) == 3
    assert len(merged.sources) == 2
    assert merged.fields["conflicts"]


def test_merge_single_listing():
    only = Listing(source="4zida", source_id="9", url="u9", price_eur=500, area_m2=30, rooms=1)
    merged = merge([only])
    assert merged.fields["price_eur"] == 500
    assert merged.fields["infostan_eur"] is None
    assert merged.fields["conflicts"] == []


def test_false_values_survive_merge():
    """False (без мебели, без животных) — это значение, а не пустота."""
    only = Listing(source="oglasi", source_id="1", url="u", price_eur=400,
                   furnished=False, pets=False)
    merged = merge([only])

    assert merged.fields["furnished"] is False
    assert merged.fields["pets"] is False
