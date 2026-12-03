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


def test_oglasi_decodes_phone(oglasi_html):
    listing = parsers.parse(oglasi_html, URL, "oglasi")
    assert listing.phone == "0645742512"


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


def test_kp_parses_ad_card():
    html = (
        "<html><head><title>Petosoban stan - Dimitrija Tucovića, Zvezdara, Beograd - KupujemProdajem</title></head>"
        "<body><h1>Dimitrija Tucovića, Zvezdara, Beograd</h1>"
        "<p>1.400 € 2 0 danas Direktno od vlasnika ID Oglasa: #197831158</p>"
        "<p>Osnovne informacije Broj soba 5+ Površina 140 m² Sprat 6. sprat "
        "Nameštenost Namešteno Dodatne informacije Parking</p></body></html>"
    )
    url = "https://www.kupujemprodajem.com/nekretnine-izdavanje/stanovi/x-beograd/oglas/197831158"
    listing = parsers.parse(html, url, "kupujemprodajem")

    assert listing.price_eur == 1400.0
    assert listing.area_m2 == 140.0
    assert listing.rooms == 5.0
    assert listing.opstina == "Звездара"
    assert listing.published_at is not None
    assert listing.title.endswith("KupujemProdajem") is False


def test_nekretnine_price_from_price_block():
    html = (
        '<html><body><h1>Četvorosobni stan</h1>'
        '<div class="Price_price__x Overview_price__y">€ 3.600/mesec</div>'
        "</body></html>"
    )
    url = "https://www.nekretnine.rs/oglasi/1441549/"
    listing = parsers.parse(html, url, "nekretnine")

    assert listing.price_eur == 3600.0


def test_extract_links_respects_must_contain():
    html = (
        '<html><body>'
        '<a href="/nekretnine-izdavanje/stanovi/x-beograd/oglas/1">a</a>'
        '<a href="/nekretnine-izdavanje/stanovi/x-novi-sad/oglas/2">b</a>'
        "</body></html>"
    )
    links = parsers.extract_links(
        html, "https://www.kupujemprodajem.com",
        parsers.SITES["kupujemprodajem"].link_re,
        limit=10, must_contain="beograd",
    )

    assert links == ["https://www.kupujemprodajem.com/nekretnine-izdavanje/stanovi/x-beograd/oglas/1"]


def test_4zida_extracts_date_and_parking():
    html = (
        '<html><body><h1>Dvosoban stan</h1>'
        '<script>var x = {"createdAt":"2026-11-30T20:18:19.000Z","parkingSpace":1,"garage":0};</script>'
        "</body></html>"
    )
    url = "https://www.4zida.rs/izdavanje-stanova/x/dvosoban-stan/6b022a6ec0ffd563ed09617f"
    listing = parsers.parse(html, url, "4zida")

    assert listing.published_at.startswith("2026-11-30")
    assert listing.parking is True


def test_halooglasi_takes_price_from_jsonld(halo_rendered_html):
    url = "https://www.halooglasi.com/nekretnine/izdavanje-stanova/novi-beograd---ledine-68975/5425648021359"
    listing = parsers.parse(halo_rendered_html, url, "halooglasi")

    assert listing.price_eur == 500.0
    assert listing.raw["page_type"] == "listing"
    assert "Ledine" in listing.title
    assert listing.opstina == "Нови Београд"


def test_halooglasi_extracts_structure_and_coords(halo_rendered_html):
    url = "https://www.halooglasi.com/nekretnine/izdavanje-stanova/novi-beograd---ledine-68975/5425648021359"
    listing = parsers.parse(halo_rendered_html, url, "halooglasi")

    assert listing.area_m2 == 40.0
    assert listing.rooms == 1.0
    assert listing.floor == "1/2"
    assert abs(listing.lat - 44.8088) < 0.001
    assert abs(listing.lon - 20.3479) < 0.001
    assert listing.raw.get("deposit_required") is True


def test_cityexpert_http_without_browser(cityexpert_live_html):
    """cityexpert отдаёт полные данные обычным HTTP — браузер не нужен."""
    url = "https://cityexpert.rs/izdavanje-nekretnina/beograd/10221/dvosoban-stan-dobracina-stari-grad"
    listing = parsers.parse(cityexpert_live_html, url, "cityexpert")

    assert listing.price_eur == 1200.0
    assert listing.area_m2 == 76.0
    assert listing.rooms == 2.0
    assert listing.opstina == "Стари Град"
    assert listing.street == "Dobračina"
    assert abs(listing.lat - 44.81751) < 0.0001
    assert abs(listing.lon - 20.45992) < 0.0001
    assert listing.infostan_eur == round(15000 / 117, 2)
    assert listing.deposit_eur == 2400.0
    assert listing.seller == "agency_no_fee"


def test_4zida_stale_link_is_collection_page(zida_rendered_html):
    """Ссылка на снятое объявление отдаёт список — это не карточка, её нельзя публиковать."""
    url = "https://www.4zida.rs/izdavanje-stanova/lekino-brdo-vozdovac-opstina-beograd/dvosoban-stan/6b022a6ec0ffd563ed09617f"
    listing = parsers.parse(zida_rendered_html, url, "4zida")

    assert listing.raw["page_type"] == "collection"


def test_extract_photos_skips_ads_logos_and_small_images():
    html = (
        '<html><head>'
        '<meta property="og:image" content="https://img.halooglasi.com/slike/oglasi/1.jpg">'
        "</head><body>"
        '<img src="https://rs.adocean.pl/ado.js">'
        '<img src="https://img.halooglasi.com/slike/logoi/agency.png">'
        '<img src="https://img.halooglasi.com/slike/kategorije/share.png">'
        '<img src="https://img.halooglasi.com/slike/oglasi/2.jpg" width="800" height="600">'
        '<img src="https://img.halooglasi.com/slike/oglasi/3.jpg" width="80" height="60">'
        "</body></html>"
    )
    photos = parsers.extract_photos(parsers.soup_of(html), html)

    assert photos == [
        "https://img.halooglasi.com/slike/oglasi/1.jpg",
        "https://img.halooglasi.com/slike/oglasi/2.jpg",
    ]


def test_halooglasi_photos_only_from_listing_gallery(halo_live_html):
    url = "https://www.halooglasi.com/nekretnine/izdavanje-stanova/komforan-stan-na-petlovom-brdu-za-izdavanje/5425645912090"
    listing = parsers.parse(halo_live_html, url, "halooglasi")

    assert listing.photos
    assert all("/slike/oglasi/" in photo for photo in listing.photos)
    assert not any("adocean" in photo or "logoi" in photo for photo in listing.photos)


def test_halooglasi_takes_description_from_json(halo_live_html):
    url = "https://www.halooglasi.com/nekretnine/izdavanje-stanova/komforan-stan-na-petlovom-brdu-za-izdavanje/5425645912090"
    listing = parsers.parse(halo_live_html, url, "halooglasi")

    assert listing.raw["page_type"] == "listing"
    assert len(listing.description) > 80
    assert "Petlovom brdu" in listing.description
    assert "Humanitarni" not in listing.description
    assert listing.raw.get("valid_to")
