from realtybot import parsers

URL = "https://www.oglasi.rs/oglas/03-4014974/izdajem-stan-na-belim-vodama"


def test_oglasi_full_card(oglasi_html):
    listing = parsers.parse(oglasi_html, URL, "oglasi")

    assert listing.source == "oglasi"
    assert listing.source_id == "4014974"
    assert listing.price_eur == 400.0
    assert listing.area_m2 == 45.0
    assert listing.rooms == 2.0
    assert listing.opstina == "Чукарица"
    assert listing.street == "Zdravka Jovanovića"
    assert listing.floor == "2"
    assert listing.furnished is False
    assert listing.published_at and listing.published_at.startswith("2026-11-22")
    assert len(listing.photos) >= 5


def test_oglasi_has_exact_coordinates(oglasi_html):
    listing = parsers.parse(oglasi_html, URL, "oglasi")
    assert listing.lat is not None and listing.lon is not None
    assert abs(listing.lat - 44.7502) < 0.01
    assert abs(listing.lon - 20.4105) < 0.01
    assert listing.geo_precision == "exact"


def test_oglasi_deposit_flag(oglasi_html):
    listing = parsers.parse(oglasi_html, URL, "oglasi")
    assert listing.raw.get("deposit_required") is True


def test_js_shell_gives_no_data(cityexpert_html):
    """Angular-оболочка без браузера: парсер не должен падать и не должен врать."""
    listing = parsers.parse(cityexpert_html, "https://cityexpert.rs/izdavanje-nekretnina/beograd/45837/x", "cityexpert")
    assert listing.price_eur is None
    assert listing.area_m2 is None


def test_source_id_from_url():
    assert parsers._source_id("https://www.oglasi.rs/oglas/03-4014974/x") == "4014974"
    assert parsers._source_id("https://www.4zida.rs/izdavanje-stanova/a/b/6b022a6ec0ffd563ed09617f") == "6b022a6ec0ffd563ed09617f"


def test_halooglasi_takes_price_from_jsonld(halo_rendered_html):
    url = "https://www.halooglasi.com/nekretnine/izdavanje-stanova/novi-beograd---ledine-68975/5425648021359"
    listing = parsers.parse(halo_rendered_html, url, "halooglasi")

    assert listing.price_eur == 500.0
    assert listing.raw["page_type"] == "listing"
    assert "Ledine" in listing.title
    assert listing.opstina == "Нови Београд"


def test_4zida_stale_link_is_collection_page(zida_rendered_html):
    """Ссылка на снятое объявление отдаёт список — это не карточка, её нельзя публиковать."""
    url = "https://www.4zida.rs/izdavanje-stanova/lekino-brdo-vozdovac-opstina-beograd/dvosoban-stan/6b022a6ec0ffd563ed09617f"
    listing = parsers.parse(zida_rendered_html, url, "4zida")

    assert listing.raw["page_type"] == "collection"
