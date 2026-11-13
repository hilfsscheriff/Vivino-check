"""Bewusst verworfene Noten sind kein Verlust — und kommen nicht zurück.

Anlass: vom 09.10. bis 13.11.2026 brach ``ratings-export`` in jedem Wochenlauf ab,
weil zwei Champagner-Noten fehlten, die am 14.09. mit Absicht entfernt worden waren
(Commit 3fa5b20, „Millésimé" ist ein eigener Wein). Die Sicherung stand zwei Monate
still. Die Meldung riet zu ``ratings-import`` — der hätte genau diese falschen Noten
zurückgespielt.
"""

import json
import time

from typer.testing import CliRunner

from winecheck import cli
from winecheck.cache import Cache
from winecheck.zuordnung import verworfene_noten_laden


def _zeile(name_key, vintage="2018", note=4.2):
    return {"source": "vivino", "name_key": name_key, "vintage": vintage,
            "status": "exact", "payload": json.dumps({"rating": note}),
            "fetched_at": time.time(), "retry_after": None}


VERWORFEN_YAML = """
version: 1
verworfen:
  - source: vivino
    name_key: charles heidsieck champagne brut
    vintage: "2018"
    verworfen_am: "2026-09-14"
    grund: hing am Brut Millésimé, einem anderen Wein
  - source: vivino
    name_key: ohne grund
    vintage: "2020"
"""


def _liste(tmp_path):
    p = tmp_path / "noten-verworfen.yaml"
    p.write_text(VERWORFEN_YAML, encoding="utf-8")
    return p


def test_ein_eintrag_ohne_grund_zaehlt_nicht(tmp_path):
    """Ohne Anlass ist ein entfernter Schlüssel nicht von einem verlorenen zu
    unterscheiden — genau dafür ist die Liste da."""
    assert verworfene_noten_laden(_liste(tmp_path)) == {
        ("vivino", "charles heidsieck champagne brut", "2018"),
    }


def test_verworfene_schluessel_gelten_nicht_als_verlust(tmp_path):
    vorher = [_zeile("charles heidsieck champagne brut"), _zeile("barolo testwein")]
    neu = [_zeile("barolo testwein"), _zeile("neuer wein")]
    verworfen = verworfene_noten_laden(_liste(tmp_path))
    assert cli.verlorene_schluessel(vorher, neu, verworfen) == set()


def test_ein_echter_verlust_bleibt_ein_verlust(tmp_path):
    vorher = [_zeile("charles heidsieck champagne brut"), _zeile("barolo testwein")]
    neu = [_zeile("neuer wein")]
    verworfen = verworfene_noten_laden(_liste(tmp_path))
    assert cli.verlorene_schluessel(vorher, neu, verworfen) == {
        ("vivino", "barolo testwein", "2018"),
    }


def test_jahrgang_als_zahl_und_als_text_ist_derselbe_schluessel():
    """Die Datei speichert den Jahrgang als Text; ein Eintrag mit Zahl darf nicht als
    anderer Schlüssel durchrutschen."""
    vorher = [_zeile("barolo testwein", vintage="2019")]
    neu = [dict(_zeile("barolo testwein"), vintage=2019)]
    assert cli.verlorene_schluessel(vorher, neu, set()) == set()


def _cli_umgebung(tmp_path, monkeypatch, vorher):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "noten-verworfen.yaml").write_text(VERWORFEN_YAML,
                                                              encoding="utf-8")
    (tmp_path / "state").mkdir()
    datei = tmp_path / "state" / "ratings-cache.json"
    datei.write_text(json.dumps(vorher), encoding="utf-8")
    return datei


def test_export_laeuft_durch_wenn_nur_verworfenes_fehlt(tmp_path, monkeypatch):
    datei = _cli_umgebung(tmp_path, monkeypatch, [
        _zeile("charles heidsieck champagne brut"), _zeile("barolo testwein"),
    ])
    c = Cache.open(tmp_path / "c.sqlite")
    c.import_ratings([_zeile("barolo testwein"), _zeile("neuer wein")])
    c.close()

    res = CliRunner().invoke(cli.app, ["ratings-export", "--out", str(datei),
                                       "--cache", str(tmp_path / "c.sqlite")])
    assert res.exit_code == 0, res.output
    keys = {r["name_key"] for r in json.loads(datei.read_text(encoding="utf-8"))}
    assert keys == {"barolo testwein", "neuer wein"}


def test_export_nennt_die_fehlenden_schluessel(tmp_path, monkeypatch):
    """Ohne die Namen bleibt nur Raten, ob der Verlust gewollt ist."""
    datei = _cli_umgebung(tmp_path, monkeypatch, [_zeile("barolo testwein")])
    c = Cache.open(tmp_path / "c.sqlite")
    c.import_ratings([_zeile("neuer wein")])
    c.close()

    res = CliRunner().invoke(cli.app, ["ratings-export", "--out", str(datei),
                                       "--cache", str(tmp_path / "c.sqlite")])
    assert res.exit_code == 2
    assert "barolo testwein" in res.output
    assert json.loads(datei.read_text(encoding="utf-8"))[0]["name_key"] == "barolo testwein"


def test_import_holt_verworfene_noten_nicht_zurueck(tmp_path, monkeypatch):
    datei = _cli_umgebung(tmp_path, monkeypatch, [
        _zeile("charles heidsieck champagne brut"), _zeile("barolo testwein"),
    ])
    res = CliRunner().invoke(cli.app, ["ratings-import", "--in", str(datei),
                                       "--cache", str(tmp_path / "c.sqlite")])
    assert res.exit_code == 0, res.output
    c = Cache.open(tmp_path / "c.sqlite")
    keys = {r["name_key"] for r in c.export_ratings()}
    c.close()
    assert keys == {"barolo testwein"}
