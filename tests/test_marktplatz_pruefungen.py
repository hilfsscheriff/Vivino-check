"""Drei Prüfungen, bevor ein Vivino-Marktplatzangebot seine Note mitbringen darf.

Der Marktplatz-Adapter übernimmt Note und Weinname ohne Namensabgleich. Am 13.11.2026
standen damit zwei falsche Weine in den Spitzen der Listen:

* „Marc Morey Chassagne-Montrachet 1er Cru 'En Virondot'" für CHF 40.50 mit 4.3 —
  verkauft wurde auf Gerstls Seite ein Bourgogne Chardonnay AOC.
* „Billecart-Salmon Vintage 2013" für CHF 48.95 mit 4.3 — von WineNZ.com in
  Neuseeland, das nicht in die Schweiz liefert.

Die Messung an allen 813 Angeboten desselben Tages fand dazu 11 Händlerseiten, die
Vivino je zwei verschiedenen Weinen zuordnet.
"""

import pytest

from winecheck.adapters.vivinoshop import (
    HAENDLER_AUSNAHMEN,
    VivinoShopAdapter,
    _lagenstufe,
    widerspricht_der_adresse,
)
from winecheck.config import SourceConfig

GERSTL_BOURGOGNE = "https://www.gerstl.ch/2024-domaine-marc-morey-bourgogne-chardonnay-aoc-fra-267497-2024/p"


@pytest.fixture
def adapter():
    cfg = SourceConfig(key="vivinoshop", name="Vivino Aktionen",
                       adapter="vivinoshop", domain="vivino.com", wine_only=True)
    a = VivinoShopAdapter(cfg, fetcher=None)
    a._korrekturen = {}
    return a


def _treffer(*, wein_id=222, name="Rioja Reserva", haus="Imperial", region="",
             url=None, haendler=None, preis_id=333, note=4.3):
    preis = {"id": preis_id, "amount": 40.5, "discounted_from": 45.0,
             "bottle_type": {"id": 1}, "sku": "x"}
    if url:
        preis["url"] = url
    if haendler is not None:
        preis["merchant_id"] = haendler
    return {
        "vintage": {"id": preis_id + 1, "year": 2024,
                    "wine": {"id": wein_id, "name": name, "type_id": 2,
                             "winery": {"name": haus}, "region": {"name": region}},
                    "statistics": {"ratings_average": note, "ratings_count": 2333}},
        "price": preis,
    }


# -- Händlerland -----------------------------------------------------------
def test_ein_haendler_im_ausland_faellt_weg(adapter):
    adapter._laender[6341] = "nz"  # WineNZ.com
    assert adapter._offer(_treffer(haendler=6341)) is None
    assert adapter.bewertungen == []


def test_ein_schweizer_haendler_bleibt(adapter):
    adapter._laender[99] = "ch"
    assert adapter._offer(_treffer(haendler=99)) is not None


def test_vivino_selbst_bleibt_obwohl_es_in_daenemark_sitzt(adapter):
    vivino = next(i for i, n in HAENDLER_AUSNAHMEN.items() if n == "Vivino")
    assert adapter._offer(_treffer(haendler=vivino)) is not None


def test_ein_unbekanntes_land_gilt_nicht(adapter):
    """Ist das Land nicht zu erfahren, ist auch nicht zu belegen, dass der Händler in
    die Schweiz liefert — lieber eine Lücke."""
    assert adapter._offer(_treffer(haendler=12345)) is None


# -- Lagenstufe ------------------------------------------------------------
@pytest.mark.parametrize("text,stufe", [
    ("Chassagne-Montrachet 1er Cru 'En Virondot'", "premier"),
    ("pommard-1er-cru-aoc", "premier"),
    ("Pommard Premier Cru 'Les Epenots'", "premier"),
    ("Mailly Grand Cru L'Intemporelle", "grand"),
    ("Château Lynch-Bages Pauillac (Grand Cru Classé)", "keine"),
    ("Mouton Rothschild Premier Grand Cru Classé", "keine"),
    ("bourgogne-chardonnay-aoc", "keine"),
])
def test_lagenstufe(text, stufe):
    assert _lagenstufe(text) == stufe


def test_der_marc_morey_widerspricht_seiner_adresse():
    assert widerspricht_der_adresse(
        GERSTL_BOURGOGNE, "Domaine Marc Morey & Fils Chassagne-Montrachet 1er Cru 'En Virondot'",
        "Chassagne-Montrachet 1er Cru 'En Virondot'")


def test_ein_echter_1er_cru_bei_gerstl_bleibt():
    assert not widerspricht_der_adresse(
        "https://www.gerstl.ch/2022-domaine-pierre-girardin-pommard-1er-cru-aoc-fra-261874-2022/p",
        "Pierre Girardin Les Grands Epenots Pommard Premier Cru", "Pommard 1er Cru 'Les Epenots'")


def test_eine_adresse_ohne_appellation_sagt_nichts():
    """Kurze Adressen lassen die Lage oft weg — ihr Schweigen ist kein Widerspruch."""
    assert not widerspricht_der_adresse(
        "https://arvi.ch/en/chateau_mouton_rothschild/mouton_rothschild/1975/75-cl",
        "Château Mouton Rothschild Pauillac", "Pauillac")


def test_vivinos_eigene_adressen_werden_nicht_geprueft():
    assert not widerspricht_der_adresse(
        "https://www.vivino.com/wines/123", "Chassagne-Montrachet 1er Cru", "")


def test_der_adapter_verwirft_den_widerspruch_samt_note(adapter):
    m = _treffer(name="Chassagne-Montrachet 1er Cru 'En Virondot'", haus="Domaine Marc Morey & Fils",
                 region="Chassagne-Montrachet 1er Cru 'En Virondot'", url=GERSTL_BOURGOGNE)
    assert adapter._offer(m) is None
    assert adapter.bewertungen == []


# -- Mehrdeutige Händlerseiten ----------------------------------------------
def test_zwei_weine_an_einer_seite_fallen_beide_weg(adapter, monkeypatch):
    seite = "https://www.gerstl.ch/2017-franck-pascal-champagne-aoc-fra-264152-2017/p"
    treffer = [
        _treffer(wein_id=1, name="Harmonie Blanc de Noirs", haus="Franck Pascal", url=seite, preis_id=10),
        _treffer(wein_id=2, name="Cuvée de Réserve", haus="Franck Pascal", url=seite, preis_id=20),
        _treffer(wein_id=3, name="Rioja Reserva", url="https://www.gerstl.ch/anders/p", preis_id=30),
    ]
    monkeypatch.setattr(adapter, "_alle", lambda: iter(treffer))
    bericht = adapter.fetch()
    assert [o.url for o in bericht.offers] == ["https://www.gerstl.ch/anders/p"]
    assert [b["wine_id"] for b in adapter.bewertungen] == [3]
    assert "2 verworfen: Händlerseite gehört zu mehreren Vivino-Weinen" in bericht.message


def test_derselbe_wein_zweimal_an_einer_seite_ist_nicht_mehrdeutig(adapter, monkeypatch):
    seite = "https://www.gerstl.ch/x/p"
    treffer = [_treffer(wein_id=1, url=seite, preis_id=10),
               _treffer(wein_id=1, url=seite, preis_id=20)]
    monkeypatch.setattr(adapter, "_alle", lambda: iter(treffer))
    assert len(adapter.fetch().offers) == 2


def test_hinweise_erscheinen_im_bericht(adapter, monkeypatch):
    """Vorher verschluckt: der Adapter ersetzt ``fetch`` und hängte sie nie an."""
    monkeypatch.setattr(adapter, "_alle", lambda: iter([]))
    adapter.melde_luecke("Testhinweis")
    assert "Testhinweis" in adapter.fetch().message
