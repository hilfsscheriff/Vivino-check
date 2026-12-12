"""Gran Reserva, die mediterrane Vinothek (Wetzikon), Aktionsseite «Jetzt in Aktion».

Aufbau
------
Die Aktionsseite ``/jetzt-in-aktion/`` führt alle Aktionen ohne Blättern als
Teaserliste (``ngpluginshopteaserpicturetext``). Jede Kachel trägt Namen, Link,
Aktionspreis und Streichpreis::

    <span style="font-weight:bold;">116,60 CHF</span>…(<s>149,50 CHF</s>)

Jahrgang und Füllmenge stehen dort **nicht**, nur auf der Detailseite, und zwar
sauber ausgezeichnet::

    <input data-id="variantdescription" value="Füllmenge: 150cl, Jahrgang: 2022">
    <b data-id="price">79,80 CHF</b> <s data-id="regularprice">(85,60 CHF)</s>

Darum holt der Leser für jede Kachel die Detailseite. Ohne Füllmenge ginge eine
Magnum als 75-cl-Flasche durch und landete zum halben Preis in der Rangliste. Ohne
Jahrgang fehlt die Trinkreife. Rund 100 Abrufe bei 2 s Abstand, also etwa 4 Minuten.

Was kein Wein ist
-----------------
Auf der Aktionsseite stehen auch Ibérico-Schinken und -Würste. Gran Reserva legt
jedes Produkt unter seiner Warengruppe ab (``/rotwein/…``, ``/iberico-spezialitaeten/…``).
Der erste Pfadteil ist darum der verlässlichste Weinfilter, verlässlicher als der
Name: «Chorizo mild Iberico de Bellota» enthält kein Weinwort, «Mauro Tinto
Cosecha» aber auch nicht.

Dubletten
---------
Unter der Hauptliste wiederholt eine Randspalte («Aktionen und Schnäppchen») einige
Positionen. Sie fallen über den Link weg.

Sperre
------
Die Seite steht hinter der Webland Application Firewall. Ein nackter Abruf mit
``User-Agent: Mozilla/5.0`` bekommt «Webland Application Firewall Alert» mit HTTP 200
zurück. Der Abruf mit unserem Kennzeichen geht durch (gemessen am 12.12.2026). Schlägt
die Firewall mitten in den Detailseiten an, wird **nicht** weiter versucht: die
restlichen Kacheln gehen mit den Angaben der Aktionsseite in den Bericht, und die
Lücke wird gemeldet.
"""

from __future__ import annotations

import html as _html
import re
import urllib.parse
from dataclasses import dataclass

from ..fetching import Blocked
from ..models import Offer
from .base import RetailerAdapter, absolute_url, parse_price

#: Warengruppen im Pfad, die Wein sind. Alles andere (Ibérico, Öl, Geschenke) fällt weg.
WEIN_GRUPPEN = frozenset({
    "rotwein", "weisswein", "schaumwein", "rosewein", "roséwein", "suesswein", "süsswein",
})

_RE_KACHEL = re.compile(
    r'<li>\s*<div class="ngpluginshopteaserpicturetextleftcontainer">(.*?)</li>', re.S
)
_RE_HREF = re.compile(r'href="([^"#][^"]*)"')
_RE_NAME = re.compile(r'font-weight:bold;">([^<]+)</span></p>\s*</a>')
_RE_PREISBLOCK = re.compile(r'text-align:right;[^"]*">(.*?)</p>', re.S)
_RE_STATT = re.compile(r"<s>([^<]+)</s>")
_RE_BETRAG = re.compile(r"font-weight:bold;\">([\d'’.,]+)\s*CHF")

_RE_VARIANTE = re.compile(r'data-id="variantdescription"[^>]*value="([^"]*)"')
_RE_DETAIL_PREIS = re.compile(r'data-id="price">([^<]+)<')
_RE_DETAIL_STATT = re.compile(r'data-id="regularprice">([^<]+)<')
_RE_FUELLMENGE = re.compile(r"Füllmenge:\s*([\d.,]+\s*c?l)", re.I)
_RE_JAHRGANG = re.compile(r"Jahrgang:\s*((?:19|20)\d\d)")


@dataclass
class Kachel:
    """Eine Position der Aktionsseite, wie sie dort steht."""

    name: str
    url: str
    preis: float | None
    statt: float | None


@dataclass
class Detail:
    """Was nur die Detailseite verrät."""

    fuellmenge: str = ""
    jahrgang: int | None = None
    preis: float | None = None
    statt: float | None = None


def _text(roh: str) -> str:
    return " ".join(_html.unescape(roh).split())


def warengruppe(url: str) -> str:
    """Erster Pfadteil der Produktadresse, z.B. ``rotwein``."""
    pfad = urllib.parse.urlparse(url).path.strip("/")
    return urllib.parse.unquote(pfad.split("/", 1)[0]).lower() if pfad else ""


def kacheln(html: str, seiten_url: str) -> list[Kachel]:
    """Alle Positionen der Aktionsseite, ohne Dubletten, in Seitenreihenfolge."""
    gefunden: list[Kachel] = []
    gesehen: set[str] = set()
    for roh in _RE_KACHEL.findall(html):
        href = _RE_HREF.search(roh)
        name = _RE_NAME.search(roh)
        if not href or not name:
            continue
        url = absolute_url(_html.unescape(href.group(1)), seiten_url)
        if url in gesehen:
            continue
        gesehen.add(url)
        preis = statt = None
        block = _RE_PREISBLOCK.search(roh)
        if block:
            betrag = _RE_BETRAG.search(block.group(1))
            preis = parse_price(betrag.group(1)) if betrag else None
            s = _RE_STATT.search(block.group(1))
            statt = parse_price(s.group(1)) if s else None
        gefunden.append(Kachel(name=_text(name.group(1)), url=url, preis=preis, statt=statt))
    return gefunden


def detail(html: str) -> Detail:
    """Füllmenge, Jahrgang und Preise von der Detailseite."""
    d = Detail()
    variante = _RE_VARIANTE.search(html)
    if variante:
        text = _html.unescape(variante.group(1))
        if m := _RE_FUELLMENGE.search(text):
            d.fuellmenge = m.group(1).replace(" ", "")
        if m := _RE_JAHRGANG.search(text):
            d.jahrgang = int(m.group(1))
    if m := _RE_DETAIL_PREIS.search(html):
        d.preis = parse_price(m.group(1))
    if m := _RE_DETAIL_STATT.search(html):
        d.statt = parse_price(m.group(1))
    return d


class GranReservaAdapter(RetailerAdapter):
    key = "granreserva"

    def parse(self, html: str, url: str) -> list[Offer]:
        offers: list[Offer] = []
        gesperrt = False
        ohne_detail = 0
        for k in kacheln(html, url):
            if warengruppe(k.url) not in WEIN_GRUPPEN or not self.ist_wein(k.name, k.url):
                continue
            d: Detail | None = None
            if not gesperrt and self.fetcher is not None:
                try:
                    res = self.fetcher.get(k.url)
                except Blocked:
                    gesperrt = True
                else:
                    if res.ok:
                        d = detail(res.text)
            if d is None:
                ohne_detail += 1
            offer = self._offer(k, d)
            if offer is not None:
                offers.append(offer)
        if gesperrt:
            self.melde_luecke(
                f"Firewall sperrte die Detailseiten, {ohne_detail} Positionen ohne "
                f"Jahrgang und Füllmenge aus der Aktionsliste übernommen"
            )
        elif ohne_detail:
            self.melde_luecke(f"{ohne_detail} Detailseiten nicht erreichbar")
        return offers

    def _offer(self, k: Kachel, d: Detail | None) -> Offer | None:
        # Die Detailseite gilt vor der Kachel: dort steht der Preis der Variante,
        # die auch in den Warenkorb kommt.
        preis = (d.preis if d and d.preis else None) or k.preis
        statt = (d.statt if d and d.statt else None) or k.statt
        # Ohne Streichpreis ist es keine Aktion, sondern ein Angebot zum Normalpreis
        # («Nur 90.-!» beim T52 in der 300-cl-Flasche).
        if not preis or not statt or statt <= preis:
            return None
        fuellmenge = d.fuellmenge if d else ""
        return self.make_offer(
            name=k.name,
            url=k.url,
            price_text=preis,
            reference_text=statt,
            # Fehlt die Füllmenge, bleibt der Name: «Magnum» und «300 cl» stehen
            # bei Gran Reserva im Namen.
            gebinde_text=f"{fuellmenge} {k.name}".strip(),
            vintage=d.jahrgang if d else None,
            # Detailseite: «Inkl. 8,1 % Mwst. zzgl. Versand». Preis je Flasche.
            vat_included=True,
            price_basis="bottle",
        )
