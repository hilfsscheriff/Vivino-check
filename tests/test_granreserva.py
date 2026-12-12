"""Gran Reserva — Aktionsliste plus Detailseiten, mit echten Seiten vom 12.12.2026.

Die Aktionsseite nennt Preis und Streichpreis, aber weder Jahrgang noch Füllmenge.
Die Fallen: eine Magnum ginge ohne Detailseite als 75 cl durch, Ibérico-Würste
stehen mitten zwischen den Weinen, und eine Randspalte wiederholt Positionen.
"""

import gzip
from pathlib import Path

import pytest

from winecheck.adapters.granreserva import (
    GranReservaAdapter, detail, kacheln, warengruppe,
)
from winecheck.config import SourceConfig
from winecheck.fetching import Blocked, FetchResult, detect_block

FIX = Path(__file__).parent / "fixtures"
LISTE = "https://www.granreserva.ch/jetzt-in-aktion/"


def _lies(name: str) -> str:
    return gzip.decompress((FIX / f"granreserva-{name}-2026-12.html.gz").read_bytes()).decode()


def _cfg():
    return SourceConfig(key="granreserva", name="Gran Reserva", adapter="granreserva",
                        domain="granreserva.ch", vat_included=True, price_basis="bottle",
                        wine_only=True)


class _Fetcher:
    """Liefert für bekannte Weine die gespeicherte Detailseite, sonst eine leere."""

    def __init__(self, sperre_ab: int | None = None):
        self.abrufe: list[str] = []
        self.sperre_ab = sperre_ab
        self.seiten = {
            "elias-mora-crianza-toro-do": _lies("mora"),
            "mauro-tinto-cosecha-magnum": _lies("mauro_mag"),
        }

    def get(self, url, **_):
        self.abrufe.append(url)
        if self.sperre_ab is not None and len(self.abrufe) > self.sperre_ab:
            raise Blocked("Webland Application Firewall", kind="bot-protection")
        for teil, text in self.seiten.items():
            if teil in url:
                return FetchResult(url=url, status_code=200, text=text)
        return FetchResult(url=url, status_code=200, text="<html></html>")


@pytest.fixture(scope="module")
def liste():
    return _lies("liste")


def test_liste_ohne_dubletten(liste):
    k = kacheln(liste, LISTE)
    urls = [x.url for x in k]
    assert len(urls) == len(set(urls))
    # 109 Kacheln, davon 6 aus der Randspalte doppelt.
    assert len(k) == 103
    assert all(x.url.startswith("https://www.granreserva.ch/") for x in k)


def test_preis_und_streichpreis_aus_der_kachel(liste):
    biserno = next(x for x in kacheln(liste, LISTE) if x.name == "Biserno Toscana IGT Antinori")
    assert (biserno.preis, biserno.statt) == (116.60, 149.50)


def test_detailseite_liefert_fuellmenge_jahrgang_und_preise():
    d = detail(_lies("mora"))
    assert (d.fuellmenge, d.jahrgang, d.preis, d.statt) == ("75cl", 2020, 18.80, 22.80)
    m = detail(_lies("mauro_mag"))
    assert (m.fuellmenge, m.jahrgang, m.preis, m.statt) == ("150cl", 2022, 79.80, 85.60)


def test_iberico_ist_kein_wein(liste):
    assert warengruppe("https://www.granreserva.ch/iberico-spezialitaeten/x.html") == "iberico-spezialitaeten"
    offers = GranReservaAdapter(_cfg(), _Fetcher()).parse(liste, LISTE)
    assert not any("iberico-spezialitaeten" in o.url for o in offers)
    assert not any("Chorizo" in o.name or "Jamon" in o.name for o in offers)


def test_magnum_wird_auf_75cl_umgerechnet(liste):
    offers = GranReservaAdapter(_cfg(), _Fetcher()).parse(liste, LISTE)
    mag = next(o for o in offers if "mauro-tinto-cosecha-magnum" in o.url)
    assert mag.price_per_bottle_incl_vat == pytest.approx(39.90)
    mora = next(o for o in offers if "elias-mora" in o.url)
    assert mora.price_per_bottle_incl_vat == pytest.approx(18.80)
    assert mora.vintage == 2020


def test_ohne_streichpreis_keine_aktion(liste):
    """«Nur 90.-!» beim T52 in 300 cl hat keinen Streichpreis."""
    offers = GranReservaAdapter(_cfg(), _Fetcher()).parse(liste, LISTE)
    assert not any("t52" in o.url.lower() for o in offers)
    assert len(offers) > 90


def test_firewall_mitten_drin_bricht_detailabrufe_ab_und_meldet_luecke(liste):
    f = _Fetcher(sperre_ab=5)
    a = GranReservaAdapter(_cfg(), f)
    offers = a.parse(liste, LISTE)
    # Nach der Sperre kein weiterer Versuch.
    assert len(f.abrufe) == 6
    assert len(offers) > 90
    assert any("Firewall" in h for h in a._hinweise)


def test_webland_sperrseite_wird_erkannt():
    seite = ("<HTML><HEAD><TITLE>Webland Application Firewall Alert</TITLE></HEAD>"
             "<BODY>Your request triggered an alert!</BODY></HTML>")
    assert detect_block(seite, 200) is not None
