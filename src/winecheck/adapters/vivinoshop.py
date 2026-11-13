"""Vivinos eigene Aktionen — die einzige Quelle, die ihre Note mitbringt.

Vivino ist in diesem Projekt die Bewertungsquelle. Es ist daneben aber auch ein
Marktplatz, und derselbe ``/api/explore/explore``-Aufruf, der die Noten liefert,
gibt mit ``discount_prices=true`` die reduzierten Weine für die Schweiz aus.

Was das besonders macht
-----------------------
Bei jedem anderen Händler steht am Anfang ein Namensabgleich: aus „Ribera del Duero
DO Protos Roble 2024" muss erst der Vivino-Eintrag gefunden werden, und das gelingt
in rund vier von zehn Fällen. Hier entfällt dieser Schritt — die Antwort enthält die
Wein-ID, die Note und die Zahl der Bewertungen. Keine Suche, keine Fehlzuordnung,
keine Lücke.

Genau daraus folgt aber auch, dass diese Weine im Bericht **getrennt** ausgewiesen
werden. Sie hätten sonst in jeder Rangliste die Nase vorn, nicht weil sie besser
wären, sondern weil bei den Schweizer Händlern die Hälfte der Weine mangels
auffindbarer Note gar nicht erst antritt.

Preisbasis
----------
Der Markt wird auf ``ch``/``CHF`` festgelegt, und die Antwort bestätigt das im Feld
``market``. Jeder Preis trägt seinen ``bottle_type``; übernommen wird nur, was als
``Flasche (0,75 l)`` ausgewiesen ist. Andere Gebinde — Magnum, Sechserkarton —
werden übersprungen statt umgerechnet: die Angabe, wie viele Flaschen in einem
Karton stecken, steht in dieser Antwort nicht, und ein geratener Literpreis erzeugt
einen Scheinsieger.

Keine Umgehung
--------------
Es ist dieselbe öffentliche Schnittstelle, die dieses Projekt für die Bewertungen
ohnehin abfragt, mit demselben Tempolimit von einer Anfrage pro zwei Sekunden. Es
wird kein Schutzmechanismus umgangen und keine Anmeldung benötigt.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections import Counter, defaultdict
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

from ..fetching import Blocked

from ..models import Offer, VivinoResult, VivinoStatus
from ..ratings.vivino import API_URL, PER_PAGE, saat_payload, _struktur
from .base import FetchReport, RetailerAdapter, _join

#: Die Farben, die dieses Projekt führt — dieselben wie bei der Bewertungsabfrage.
#: Ohne Angabe liefert die Schnittstelle auch Sake und Bier.
WEINFARBEN = (1, 2, 3, 4, 7, 24)

#: Nur die normale Flasche. ``bottle_type.id`` 1 ist „Flasche (0,75 l)"; alles
#: andere ist Magnum, Halbflasche oder Karton, und wie viele Flaschen darin
#: stecken, sagt diese Antwort nicht.
FLASCHE_075 = 1

#: Wie viele Seiten je Farbe höchstens geholt werden. Bei 24 Treffern je Seite sind
#: das 480 Weine pro Farbe — mehr als die Schnittstelle für die Schweiz überhaupt
#: reduziert führt (484 Rotweine beim Bauen). Die Grenze ist eine Reissleine gegen
#: eine Endlosschleife, keine inhaltliche Beschränkung.
MAX_SEITEN = 20


#: Wo ein Händler sitzt, steht nicht in der Angebotsliste, nur unter dieser Adresse.
HAENDLER_URL = "https://www.vivino.com/api/merchants/{}"

#: Händler aus diesen Ländern gelten. Alle anderen nicht, auch wenn Vivino sie für die
#: Schweiz listet.
#:
#: Gemeldet am 13.11.2026: „Billecart-Salmon Vintage 2013" stand für CHF 48.95 in den
#: Aktionen, Vivino 4.3, Platz vier der Champagner bis CHF 50. Verkauft wird er von
#: WineNZ.com in Neuseeland für NZ$ 199.99, und der Laden liefert laut eigener Seite
#: nach Neuseeland, Australien, Asien, Grossbritannien und in die USA, nicht in die
#: Schweiz. Vivinos Schnittstelle meldet trotzdem ``ships_to_me: true``; auf das Feld
#: ist kein Verlass.
#:
#: Auch wo ein ausländischer Händler liefert, stimmt der Vergleich nicht: der Preis
#: enthält fremde Mehrwertsteuer, aber weder Einfuhrsteuer noch Zollabwicklung.
#: Gemessen am selben Tag: 813 Angebote von 58 Händlern, davon 12 von Händlern in
#: Deutschland, Österreich, Frankreich und Neuseeland.
ERLAUBTE_LAENDER = frozenset({"ch", "li"})

#: Händler mit Sitz im Ausland, die trotzdem gelten — jeder mit Grund.
HAENDLER_AUSNAHMEN: dict[int, str] = {
    # Vivino selbst (Sitz Dänemark). Das sind die ``xdo``-Angebote, die Vivino für
    # die Schweiz in Franken verkauft und ausliefert — 310 der 813 Angebote am
    # 13.11.2026, darunter Bollinger und Laurent-Perrier Rosé, beide nachgeprüft.
    34759: "Vivino",
    # „Vino.com - Switzerland": italienischer Händler mit eigenem Schweizer Laden,
    # Preise in Franken inklusive Schweizer Abgaben. 44 Angebote am 13.11.2026.
    35771: "Vino.com - Switzerland",
}

#: Woran zu erkennen ist, dass eine Händleradresse die Appellation ausschreibt —
#: Gerstl etwa baut sie als ``…-bourgogne-chardonnay-aoc-fra-267497-2024/p``. Nur dann
#: sagt das Fehlen von „1er Cru" in der Adresse etwas aus.
_APPELLATION_IN_ADRESSE = re.compile(
    r"(^|[-_/])(aoc|aop|doc|docg|doca|doq|do|igt|igp|dop|pdo)([-_/]|$)"
)


def _klartext(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " " + re.sub(r"[^a-z0-9]+", " ", t) + " "


def _lagenstufe(text: str) -> str:
    """Burgunder Lagenstufe: ``grand``, ``premier`` oder ``keine``.

    Bordeaux' „Grand Cru Classé" und „Cru Bourgeois" sind Klassierungen des Guts,
    keine Lage — sie zählen darum nicht. Das ist gesetzt, nicht gemessen: unter den
    Angeboten vom 13.11.2026 trug keine Bordeaux-Adresse eine Appellationsangabe,
    die Prüfung hätte sie also ohnehin nicht erreicht.
    """
    t = _klartext(text)
    t = re.sub(r" (premier )?grand cru class\w* | cru class\w* | cru bourgeois ", " ", t)
    if " grand cru " in t:
        return "grand"
    if re.search(r" (1er|premier|1) cru ", t):
        return "premier"
    return "keine"


def widerspricht_der_adresse(angebot: str, name: str, region: str) -> bool:
    """Verkauft die Händlerseite eine andere Lagenstufe als den Wein, den Vivino nennt?

    Gemeldet am 13.11.2026: „Marc Morey Chassagne-Montrachet 1er Cru 'En Virondot'
    2024" stand für CHF 40.50 mit Vivino 4.3 auf Platz drei der Weissweine bis
    CHF 50. Vivinos Angebot führt aber auf Gerstls
    ``2024-domaine-marc-morey-bourgogne-chardonnay-aoc``: einen Bourgogne AOC, die
    unterste Stufe desselben Hauses. Die Note gehört zum 1er Cru, der Preis zum
    Bourgogne.

    Geprüft wird nur, wo die Adresse die Appellation ausschreibt, und nur die
    Lagenstufe — ein Widerspruch dort ist eindeutig. An den 389 Angeboten mit
    Händleradresse vom 13.11.2026 schlug die Regel genau einmal an, beim Marc Morey;
    die elf echten 1er-Cru-Angebote von Gerstl (Pommard, Beaune, Vosne-Romanée)
    blieben unberührt.
    """
    host = urlparse(angebot).netloc.lower()
    if not host or host.endswith("vivino.com"):
        return False
    pfad = unquote(urlparse(angebot).path).lower()
    if not _APPELLATION_IN_ADRESSE.search(pfad):
        return False
    return _lagenstufe(pfad) != _lagenstufe(f"{name} {region}")


def _preis(m: dict) -> dict | None:
    p = m.get("price")
    return p if isinstance(p, dict) else None


def _name(m: dict) -> str:
    """Weingut und Wein zusammen — so, wie ein Mensch den Wein wiedererkennt.

    Vivino trennt beides: „Cune Imperial Rioja Reserva" heisst dort Weingut
    „Imperial", Wein „Rioja Reserva". Nur der Weinname ergäbe „Rioja Reserva", eine
    Gattungsbezeichnung.
    """
    wein = ((m.get("vintage") or {}).get("wine") or {})
    name = (wein.get("name") or "").strip()
    haus = ((wein.get("winery") or {}).get("name") or "").strip()
    if haus and haus.lower() not in name.lower():
        return f"{haus} {name}".strip()
    return name


class VivinoShopAdapter(RetailerAdapter):
    """Erbt Preisnormalisierung und Eigenmarken-Prüfung, ersetzt aber den Ablauf.

    Der gemeinsame Ablauf der Basisklasse holt HTML-Seiten und reicht sie an
    ``parse``. Diese Quelle spricht JSON und wird geblättert, bis die Schnittstelle
    nichts mehr liefert — darum ist ``fetch`` überschrieben und ``parse`` leer.
    """

    key = "vivinoshop"

    def __init__(self, cfg, fetcher):
        super().__init__(cfg, fetcher)
        #: Was hier gesammelt wird, kann ``rate`` ohne eine einzige Netzabfrage in
        #: den Bewertungs-Cache legen: (Name, Jahrgang, Wein-ID, Note, Anzahl).
        self.bewertungen: list[dict[str, Any]] = []
        #: Geprüfte Gegenauskunft, wo Vivino den falschen Wein an ein Angebot hängt.
        #: Siehe :mod:`winecheck.zuordnung` — dort steht auch, was ein Eintrag belegen
        #: muss.
        from ..zuordnung import marktplatz_laden

        self._korrekturen = marktplatz_laden()
        #: Sitzland je Händler-ID, einmal je Lauf nachgeschlagen. ``None`` heisst: nicht
        #: zu erfahren — und dann gilt das Angebot nicht.
        self._laender: dict[int, str | None] = {}
        #: Was aus welchem Grund verworfen wurde, für die Meldung im Bericht.
        self._verworfen: Counter[str] = Counter()

    # -- Netz --------------------------------------------------------------
    def _seite(self, farbe: int, seite: int) -> list[dict]:
        params: list[tuple[str, object]] = [
            ("country_code", "CH"),
            ("currency_code", "CHF"),
            ("language", "de"),
            ("discount_prices", "true"),
            ("order_by", "discount_percent"),
            ("order", "desc"),
            ("min_rating", "1"),
            ("per_page", str(PER_PAGE)),
            ("page", str(seite)),
            ("wine_type_ids[]", farbe),
        ]
        res = self.fetcher.get(API_URL, params=params, expect_json=True)
        if not res.ok:
            raise Blocked(f"Vivino API HTTP {res.status_code}", kind="http")
        try:
            payload = json.loads(res.text)
        except json.JSONDecodeError as exc:
            raise Blocked(f"Vivino API lieferte kein JSON: {exc}", kind="parse") from exc
        ev = payload.get("explore_vintage") or {}
        return [m for m in (ev.get("matches") or []) if isinstance(m, dict)]

    def _alle(self) -> Iterator[dict]:
        for farbe in WEINFARBEN:
            for seite in range(1, MAX_SEITEN + 1):
                treffer = self._seite(farbe, seite)
                if not treffer:
                    break
                yield from treffer
                if len(treffer) < PER_PAGE:
                    break

    def _haendler_gilt(self, haendler_id: int) -> bool:
        if haendler_id in HAENDLER_AUSNAHMEN:
            return True
        if haendler_id not in self._laender:
            land = None
            if self.fetcher is not None:
                try:
                    res = self.fetcher.get(HAENDLER_URL.format(haendler_id), expect_json=True)
                    if res.ok:
                        daten = (json.loads(res.text).get("merchant") or {})
                        land = ((daten.get("country") or {}).get("code") or "").lower() or None
                except (Blocked, json.JSONDecodeError, AttributeError):
                    land = None
            self._laender[haendler_id] = land
        return self._laender[haendler_id] in ERLAUBTE_LAENDER

    # -- Umsetzung ---------------------------------------------------------
    def _offer(self, m: dict) -> Offer | None:
        p = _preis(m)
        if not p:
            return None
        betrag, vorher = p.get("amount"), p.get("discounted_from")
        if not isinstance(betrag, (int, float)) or not betrag:
            return None
        if not isinstance(vorher, (int, float)) or vorher <= betrag:
            return None

        # Nur die 0,75-l-Flasche. Andere Gebinde nennen ihre Stückzahl nicht.
        flasche = (p.get("bottle_type") or {}).get("id")
        if flasche != FLASCHE_075:
            return None

        # Nur Händler mit Sitz in der Schweiz (Begründung bei ERLAUBTE_LAENDER).
        haendler = p.get("merchant_id")
        if isinstance(haendler, int) and not self._haendler_gilt(haendler):
            self._verworfen["Händler ausserhalb der Schweiz"] += 1
            return None

        # Wie viele Flaschen man abnehmen muss. Der Betrag gilt **je Flasche** und ist
        # damit richtig und vergleichbar — die Verpflichtung fehlte aber.
        #
        # Gemeldet mit den Worten „preis finde ich nicht": Pio Cesare Barolo 2016 stand mit
        # CHF 45.47 im Bericht, zu kaufen ist er bei vinpark.ch nur als Sechserkiste zu
        # CHF 272.82 — die Adresse sagt es selbst („6x75cl"). Wer den Einzelpreis sucht,
        # findet ihn nicht und hält die Zeile für erfunden.
        #
        # Am Bestand gemessen: 43 der 638 Angebote sind Kisten (7 %) — 29 Sechser, 8
        # Zwölfer, 6 Dreier —, und die grösste Verpflichtung liegt bei CHF 2728 für sechs
        # Flaschen Château La Mission Haut-Brion. Fast alle stecken in ``type: ppc``
        # (38 von 124), kaum eine in ``xdo`` (5 von 457).
        #
        # Ausschliessen wäre falsch: der Preis je Flasche ist korrekt und der Vergleich
        # gültig — nur eben unter der Bedingung, sechs zu nehmen. Also mitnehmen und die
        # Bedingung mitschreiben, wie es der Aligro-Adapter für seine Gebinde tut.
        flaschen = p.get("bottle_quantity")
        flaschen = int(flaschen) if isinstance(flaschen, int) and flaschen > 1 else None

        name = _name(m)
        if not name:
            return None

        v = m.get("vintage") or {}
        wein = v.get("wine") or {}
        stat = v.get("statistics") or {}
        jahr = v.get("year")
        jahrgang = int(jahr) if isinstance(jahr, int) or (isinstance(jahr, str) and jahr.isdigit()) else None

        wein_id = wein.get("id")
        # Zwei verschiedene Adressen, und sie dürfen nicht verwechselt werden.
        #
        # ``wein_url`` identifiziert den **Wein** und trägt keinen Jahrgang. Sie geht in
        # den Saat-Eintrag: die Note gilt dort oft über alle Jahrgänge.
        wein_url = f"https://www.vivino.com/w/{wein_id}" if wein_id else ""
        # ``url`` ist die Adresse des **Angebots** — die Seite, auf der der genannte Preis
        # tatsächlich steht. Sie kommt aus der Antwort und wird nicht nachgebaut.
        #
        # Nachgebaut wurde sie vorher, als ``/w/<wein_id>?year=<jahr>``, mit der Absicht,
        # den richtigen Jahrgang zu treffen. Der Parameter genügt dafür nicht: geprüft am
        # Pio Cesare Barolo 2016 (Angebot CHF 45.47) lieferte ``/w/22550?year=2016`` die
        # Daten des **2018er** zu CHF 84.03 von einem anderen Händler. Wer klickt, findet
        # den genannten Preis nicht und hält ihn für erfunden.
        #
        # Die Antwort weiss es besser: bei ``type: vc`` steht dort die Produktseite des
        # Händlers (gerstl.ch, moevenpick-wein.com), bei ``type: xdo`` eine
        # jahrgangsgenaue ``/wines/<jahrgang_id>``-Adresse. Beides führt an den Preis,
        # die nachgebaute Weinseite nicht.
        #
        # ``http`` kommt in der Antwort vor und wird angehoben — die Seite verlinkt sonst
        # unverschlüsselt.
        angebot = str(p.get("url") or "")
        if angebot.startswith("http://"):
            angebot = "https://" + angebot[len("http://"):]
        # Rückfall nur, wenn die Antwort keine Adresse mitgibt: dann ist die Weinseite mit
        # Jahrgang immer noch besser als kein Verweis.
        url = angebot or (
            f"{wein_url}?year={jahrgang}" if wein_id and jahrgang else wein_url
        )

        # Hängt Vivino hier den falschen Wein an das Angebot, gilt die geprüfte
        # Gegenauskunft: der Name des Weins, den der Händler auf dieser Seite wirklich
        # verkauft — und **keine** mitgelieferte Note. Die holt danach der normale
        # Abgleich über den korrigierten Namen, mit allen seinen Sicherungen.
        korrektur = self._korrekturen.get(url)
        if korrektur is not None:
            name = korrektur.name
            self.melde_luecke(
                f"{korrektur.name}: Vivinos Wein-Zuordnung verworfen (geprüft "
                f"{korrektur.geprueft_am})"
            )

        # Verkauft die Händlerseite eine andere Lagenstufe, gehören Preis und Note zu
        # zwei Weinen. Welcher Wein dort wirklich steht, lässt sich nicht sicher sagen —
        # also weder Note noch Preis (Begründung bei ``widerspricht_der_adresse``).
        region = ((wein.get("region") or {}).get("name") or "")
        if korrektur is None and widerspricht_der_adresse(angebot, name, region):
            self._verworfen["Händlerseite nennt eine andere Lagenstufe"] += 1
            self.melde_luecke(
                f"{name} {jahrgang or ''}: Händlerseite nennt eine andere Lagenstufe "
                f"({angebot}) — verworfen".replace("  ", " ")
            )
            return None

        note = stat.get("ratings_average")
        anzahl = stat.get("ratings_count")
        if korrektur is None and isinstance(note, (int, float)) and wein_id:
            self.bewertungen.append({
                "name": name, "vintage": jahrgang, "wine_id": wein_id,
                "rating": float(note), "rating_count": anzahl, "url": wein_url,
                # Die Adresse des Angebots, damit ``fetch`` die Note wieder entfernen
                # kann, wenn sich das Angebot als mehrdeutig herausstellt.
                "angebot": url,
                # Die Farbe. Sie kommt aus Vivinos Weindatenbank und ist damit
                # verlässlicher als jede Namensanalyse — ohne sie fielen 400 Weine
                # auf "unbekannt" zurück, weil Namen wie "Astrale Special Edition"
                # oder "The Guv'nor" kein Farbwort enthalten.
                "wine_type_id": wein.get("type_id"),
                # Machart und Herkunft. Sie stehen in derselben Antwort wie die Note
                # und kosten keine Anfrage. Ohne sie bekämen ausgerechnet die Weine
                # keinen Stil-Typ, deren Note am verlässlichsten ist: für sie fragt
                # ``rate`` bei Vivino gar nicht mehr nach, weil die Antwort schon
                # feststeht — und griff damit auch die Struktur nie ab. Über 700 von
                # 1450 Weinen blieben so ohne Typ.
                "style_name": (wein.get("style") or {}).get("name") or "",
                "country": (((wein.get("region") or {}).get("country") or {}).get("name") or ""),
                "region_name": (wein.get("region") or {}).get("name") or "",
                "taste": _struktur((wein.get("taste") or {}).get("structure")),
                "style_baseline": _struktur((wein.get("style") or {}).get("baseline_structure")),
            })

        offer = self.make_offer(
            name=name,
            url=url,
            price_text=float(betrag),
            reference_text=float(vorher),
            # Nur die Grösse, ohne den Namen. Sie steht oben schon fest
            # (``bottle_type.id == 1``), und der Name kann sie nur noch
            # durcheinanderbringen: „Moët & Chandon Ice Impérial (Demi-Sec)" wurde
            # über das „Demi" als halbe Flasche gelesen, womit die Normalisierung
            # zwei Volumen fand und den Wein als unsicher aus der Rangliste warf.
            gebinde_text="75 cl",
            article_no=str(p.get("sku") or "") or None,
            vintage=jahrgang,
            vat_included=True,
            price_basis="bottle",
        )
        if offer is None:
            return None
        # Die Herkunft des Preises gehört an den Preis. Vivino ist hier nicht der
        # Verkäufer, sondern der Vermittler — verkauft wird von Dritten, und der Betrag
        # kommt aus Vivinos Angebotsdaten, nicht von der Seite des Verkäufers.
        #
        # Vom Nutzer gemeldet und an der Quelle bestätigt: Pio Cesare Barolo 2016 stand
        # mit CHF 45.47 in Vivinos Daten, vinpark.ch verlangt CHF 57.65 — 21 % mehr, und
        # kein veralteter Cache: Vivino liefert die 45.47 weiterhin. Stichprobe über 12
        # Händlerangebote: bei 4 stand Vivinos Betrag nicht auf der Seite des Verkäufers
        # (ausverkauft, anderer Betrag, nur Referenzpreis).
        #
        # Bewusst **nicht** über PriceConfidence: das Feld trägt die Sicherheit der
        # Gebindegrösse. Zwei Bedeutungen in einem Feld waren hier schon einmal teuer.
        offer.price_raw_basis = (offer.price_raw_basis + ", Preis laut Vivino").lstrip(", ")
        if flaschen:
            offer.units = flaschen
            offer.source_note = (
                f"nur im {flaschen}er-Gebinde: CHF {betrag * flaschen:.2f} für "
                f"{flaschen} Flaschen, CHF {betrag:.2f} je Flasche"
            )
        return offer

    def parse(self, html: str, url: str) -> list[Offer]:
        """Nur der Vollständigkeit halber — diese Quelle liefert kein HTML."""
        return []

    def fetch(self):
        offers: list[Offer] = []
        weine_je_adresse: dict[str, set] = defaultdict(set)
        gesehen: set[str] = set()
        try:
            for m in self._alle():
                # Ein Wein steht in mehreren Farbabfragen nie doppelt, wohl aber
                # mehrfach innerhalb einer Farbe, wenn zwei Händler ihn führen.
                # Behalten wird der erste — die Antwort ist nach Rabatt sortiert.
                p = _preis(m) or {}
                schluessel = str(p.get("id") or ((m.get("vintage") or {}).get("id") or ""))
                if schluessel and schluessel in gesehen:
                    continue
                offer = self._offer(m)
                if offer is not None:
                    gesehen.add(schluessel)
                    offers.append(offer)
                    wein = ((m.get("vintage") or {}).get("wine") or {})
                    weine_je_adresse[offer.url].add(wein.get("id") or offer.name)
        except Blocked as exc:
            return FetchReport(retailer=self.cfg.key, status="blocked", message=str(exc))

        offers = self._ohne_mehrdeutige(offers, weine_je_adresse)

        message = f"{len(self.bewertungen)} Noten kamen mit — kein Namensabgleich nötig"
        for grund, zahl in sorted(self._verworfen.items()):
            message = _join(message, f"{zahl} verworfen: {grund}")
        # Die Hinweise gingen bisher verloren: dieser Adapter ersetzt ``fetch`` der
        # Basisklasse, und nur die hängte sie an. Auch die geprüften Korrekturen aus
        # ``sources/vivino-zuordnung.yaml`` meldeten sich darum nie im Bericht.
        for hinweis in self._hinweise:
            message = _join(message, hinweis)
        return FetchReport(
            retailer=self.cfg.key,
            status="ok" if offers else "empty",
            offers=offers,
            message=message,
        )

    def _ohne_mehrdeutige(self, offers: list[Offer], weine_je_adresse: dict) -> list[Offer]:
        """Angebote, deren Händlerseite Vivino mehreren Weinen zuordnet, fallen weg.

        Eine Seite verkauft einen Wein. Hängt Vivino zwei verschiedene daran, ist
        mindestens eine Zuordnung falsch, und welche, steht nicht in den Daten.

        Gemessen am 13.11.2026: 11 Händlerseiten mit je zwei Weinen (22 Angebote), zehn
        der Seiten bei Gerstl — Franck Pascal dreimal (die „Cuvée de Réserve" hing jedes Mal
        an der Seite eines anderen Weins), Clos Venturi Blanc und Rosé an derselben
        Seite, Feraud „Vieille Syrah" und „Blanc de Rolle" ebenso. Die Noten reichten
        von 3.7 bis 4.5; der Bericht hätte für zwei Weine einen Preis gezeigt, den es
        nur für einen gibt.

        Verworfen werden beide, auch der vermutlich richtige: eine ehrliche Lücke
        kostet eine Zeile, eine falsche Note das Vertrauen ins Werkzeug.
        """
        mehrdeutig = {
            adresse for adresse, weine in weine_je_adresse.items()
            if len(weine) > 1 and not urlparse(adresse).netloc.lower().endswith("vivino.com")
        }
        if not mehrdeutig:
            return offers
        behalten = [o for o in offers if o.url not in mehrdeutig]
        self._verworfen["Händlerseite gehört zu mehreren Vivino-Weinen"] += len(offers) - len(behalten)
        self.bewertungen = [b for b in self.bewertungen if b.get("angebot") not in mehrdeutig]
        return behalten

    # -- Noten weiterreichen ------------------------------------------------
    def saee_bewertungen(self, cache) -> int:
        """Legt die mitgelieferten Noten so im Cache ab, dass ``rate`` sie findet.

        ``rate`` fragt für jeden Wein bei Vivino nach und schaut vorher in den
        Cache. Für diese Weine steht die Antwort schon fest — sie kam mit dem
        Angebot. Wird sie unter demselben Schlüssel abgelegt, den die Suche
        verwenden würde, spart das nicht nur einige hundert Abfragen: es schliesst
        auch aus, dass die Suche einen *anderen* Wein findet als den, der hier
        tatsächlich verkauft wird.

        Der Status ist ``exact``, und das ist keine Schönfärberei: die Wein-ID kam
        von Vivino selbst, es wurde nichts zugeordnet.

        Gibt die Zahl der geschriebenen Noten zurück.
        """
        geschrieben = 0
        for b in self.bewertungen:
            # Ueber ein echtes VivinoResult statt ueber ein handgebautes Dictionary:
            # so erbt dieser Pfad jedes Feld, das dem Ergebnis hinzugefuegt wird.
            # Vorher stand die Feldliste hier ein zweites Mal, und als Machart und
            # Herkunft dazukamen, fehlten sie genau hier.
            ergebnis = VivinoResult(
                status=VivinoStatus.EXACT,
                query=b["name"],
                url=b["url"],
                note="Note kam mit dem Angebot — kein Namensabgleich nötig",
                rating=b["rating"],
                rating_count=b["rating_count"],
                matched_name=b["name"],
                checked_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                match_confidence="exact",
                wine_type_id=b.get("wine_type_id"),
                style_name=b.get("style_name") or "",
                country=b.get("country") or "",
                region_name=b.get("region_name") or "",
                taste=b.get("taste") or {},
                style_baseline=b.get("style_baseline") or {},
                # Kein Marktpreis: er kaeme von Vivino und wuerde mit einem
                # Vivino-Preis verglichen. Der Vergleich waere zirkulaer, und die
                # Schnaeppchen-Spalte bliebe eine Aussage ueber sich selbst.
                market_price_note="entfällt — Angebot und Marktpreis stammen beide von Vivino",
            )
            cache.put_rating("vivino", b["name"], b["vintage"],
                             saat_payload(ergebnis), status="exact")
            geschrieben += 1
        return geschrieben
