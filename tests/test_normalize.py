from realtybot import normalize as nz


def test_price_formats():
    assert nz.find_price("Cena: 400,00 EUR")[0] == 400.0
    assert nz.find_price("450 € mesečno")[0] == 450.0
    assert nz.find_price("1.000 €")[0] == 1000.0
    assert nz.find_price("55.000 RSD")[0] == round(55000 / 117, 2)
    assert nz.find_price("без цены")[0] is None


def test_area():
    assert nz.find_area("Kvadratura: 45m2") == 45.0
    assert nz.find_area("površina 62,5 m²") == 62.5
    assert nz.find_area("нет данных") is None
    assert nz.find_area("3 m2") is None  # мусор, а не квартира


def test_area_requires_unit_and_ignores_distance():
    assert nz.find_area("500 m od centra") is None
    assert nz.find_area("1200 m2") is None
    assert nz.find_area("45 m²") == 45.0


def test_rooms():
    assert nz.find_rooms("Dvosoban stan") == 2.0
    assert nz.find_rooms("Garsonjera") == 0.5
    assert nz.find_rooms("trosoban, 3. sprat") == 3.0
    assert nz.find_rooms("2.5-soban") == 2.5


def test_floor_and_district():
    assert nz.find_floor("2. sprat") == "2"
    assert nz.find_floor("prizemlje") == "0"
    assert nz.find_floor("potkrovlje") == "potkrovlje"
    assert nz.find_opstina("Bele vode (Srbija, Beograd, Čukarica)") == "Чукарица"
    assert nz.find_opstina("Lekino Brdo, Voždovac") == "Вождовац"
    assert nz.find_opstina("Negde drugde") is None


def test_costs_extraction():
    text = "Depozit 400 EUR, infostan oko 60 EUR, minimalni zakup 12 meseci."
    costs = nz.extract_costs(text)
    assert costs["deposit_eur"] == 400.0
    assert costs["infostan_eur"] == 60.0
    assert costs["min_term_months"] == 12


def test_costs_rsd():
    costs = nz.extract_costs("Infostan 1000 RSD, depozit 450 €")
    assert costs["infostan_eur"] == round(1000 / 117, 2)
    assert costs["deposit_eur"] == 450.0


def test_costs_absent():
    costs = nz.extract_costs("Svetlo, tiho, blizu prevоza.")
    assert costs["infostan_eur"] is None
    assert costs["deposit_eur"] is None


def test_norm_strips_diacritics():
    assert nz.norm("Čukarica") == "cukarica"
    assert nz.norm("Đorđa Stanojevića") == "djordja stanojevica"


def test_price_prefix_currency():
    """nekretnine пишет «€ 3.600/mesec» — валюта перед числом."""
    assert nz.find_price("€ 3.600/mesec")[0] == 3600.0
    assert nz.find_price("€ 1.250")[0] == 1250.0
    assert nz.find_price("400 €")[0] == 400.0
    assert nz.is_daily_rental("Stan na dan, Aviv Park, 40 EUR")
    assert nz.is_daily_rental("Izdavanje dnevno / po danu")
    assert nz.is_daily_rental("Daily rent, city center")
    assert nz.is_daily_rental("Cena 5000 RSD na dan")
    assert not nz.is_daily_rental("Dvosoban stan, dnevna soba, 45m2")
    assert not nz.is_daily_rental("Izdaje se na duži period")
    assert not nz.is_daily_rental("Useljivo na dan potpisivanja ugovora, 400 EUR")
    assert not nz.is_daily_rental("Tri spavaće sobe, dnevnog boravka i kuhinje")


def test_footer_seo_link_is_not_daily_rental():
    """4zida в футере держит ссылки «stan na dan na zlatiboru» — это не объявление."""
    footer = "izdavanje stanova u pancevu izdavanje stanova u vranju stan na dan na zlatiboru popularne pretrage"
    assert not nz.is_daily_rental(footer)
    assert nz.is_daily_rental("Stan na dan na Zlatiboru, 40 EUR")


def test_find_parking():
    assert nz.find_parking("Stan sa parking mestom u garaži") is True
    assert nz.find_parking("Parking u dvorištu") is True
    assert nz.find_parking("Bez parkinga") is False
    assert nz.find_parking("Svetlo, tiho, blizu prevоza") is None


def test_detect_seller():
    assert nz.detect_seller("Izdaje vlasnik, bez posrednika") == "owner"
    assert nz.detect_seller("Direktno od vlasnika") == "owner"
    assert nz.detect_seller("Agencijska provizija 50%") == "agency"
    assert nz.detect_seller("Reg. br. 12345, agencija") == "agency"
    assert nz.detect_seller("Svetlo i tiho") is None


def test_pets_negative_cases():
    assert nz.allows_pets("Dozvoljeni ljubimci: Ne") is False
    assert nz.allows_pets("Ljubimci nisu moguci") is False
    assert nz.allows_pets("Bez ljubimaca") is False
    assert nz.allows_pets("Dozvoljeni ljubimci") is True
    assert nz.allows_pets("Ljubimci su dozvoljeni") is True
    assert nz.allows_pets("Svetlo, tiho") is None
