# Playbook: Reparatur des Wochenlaufs

Eine geplante Claude-Aufgabe («Vivino Wein Scanner – Wochenlauf-Wächter») prüft am
Freitag und Samstag, ob der Wochenlauf vom Freitag 07:00 durchgelaufen ist. Ist er es
nicht, sucht sie die Ursache, repariert, holt nach und schaltet die Seite auf. Rafi hat
das am 04.12.2026 so verlangt: «wenn der Durchlauf schief läuft, korrigieren, flicken
und aufschalten».

Diese Datei ist das Playbook: die Anleitung, nach der der Agent (die geplante Aufgabe)
handelt. Sie wird mit dem Code gepflegt; die Aufgabe liest sie bei jedem Lauf. Was
persönlich ist (Mailadresse, Zeitplan), steht nur in der Aufgabe. Das Repo ist öffentlich: keine Adressen, Schlüssel oder Personendaten hier.

## Orte

- Repo und Arbeitskopie: `~/Projekte/Privat/tools/winecheck` (GitHub
  `hilfsscheriff/Vivino-check`, Seite `hilfsscheriff.github.io/Vivino-check`)
- Protokoll: `state/wochenlauf.log` (ausführlich), `~/Library/Logs/winecheck-wochenlauf.log` (Kurzfassung)
- Quellenbericht des letzten Holens: `state/fetch_reports.json`
- Händler und URLs: `sources/retailers.yaml`, Leser je Plattform: `src/winecheck/adapters/`
- Wochenlauf: `scripts/wochenlauf.sh` (launchd `ch.winecheck.wochenlauf`, Fr 07:00)
- Fortsetzen: `scripts/nachlauf.sh` (siehe Kopf der Datei)

## 1. Lage feststellen

Massgeblich ist der Freitag dieser Woche (am Samstag: gestern).

1. Kurzprotokoll ab dem letzten «── Wochenlauf gestartet» lesen.
2. **Fertig** – «── Wochenlauf fertig», «── Nachlauf fertig», «── Handlauf fertig» oder
   «Keine Änderung an der Seite» mit Datum ≥ Freitag *und* der letzte Pages-Lauf ist grün
   (`gh run list -R hilfsscheriff/Vivino-check -L 1`): nichts tun, kurz «lief durch»
   antworten, keine Meldung. Pages rot → siehe Tabelle unten.
3. **Läuft noch** – `state/.lauf.lock` existiert *und* `pgrep -f "wochenlauf.sh|nachlauf.sh"`
   findet einen Prozess: nichts tun («läuft noch»), der nächste Termin prüft wieder.
   Sperre da, aber kein Prozess: verwaiste Sperre aus einem Absturz → `rmdir` und weiter.
4. **Nicht gestartet** – kein Start mit Datum ≥ Freitag (Mac schlief, App zu):
   `nohup bash scripts/wochenlauf.sh >/dev/null 2>&1 &` starten und enden. Er dauert
   3–4 Stunden; der nächste Termin prüft das Ergebnis.
5. **Abgebrochen** – sonst. Die letzte FEHLER-/ABBRUCH-Zeile und das ausführliche
   Protokoll davor sagen, woran.

## 2. Ursache und Reparatur

| Meldung | Ursache prüfen | Reparatur |
| --- | --- | --- |
| «eingebrochen gegenüber den letzten Läufen — X 0 statt üblich N» (Seitensperre) | Je Quelle X: Eintrag in `state/fetch_reports.json`, dann die URL aus `retailers.yaml` selbst abrufen (curl mit normalem Browser-User-Agent, robots.txt beachten) | siehe «Eingebrochene Quelle» |
| «Parse-Fehler», «unlesbar», «nicht gelesen», Exception in einem Adapter | Seite abrufen, Struktur mit dem Adapter vergleichen | Leser reparieren (siehe unten) |
| «Keine Namensaufloesung», DNS-/Netzfehler, viele Quellen gleichzeitig leer | Netz jetzt da? | Wochenlauf neu starten (wie 1.4) |
| «FEHLER beim Abgleich» | Ausnahme im Protokoll | Code-Fehler → reparieren; sonst `nachlauf.sh --ab rate` |
| «ABBRUCH: … blockiert» (Reissleine, Vivino sperrt) | – | **nicht umgehen.** Beim nächsten Termin `nachlauf.sh --ab rate` erneut versuchen; am Samstagabend aufgeben und melden |
| «ABBRUCH: nur X bewertet gegenüber Y» | Welche Quellen fehlen? | wie eingebrochene Quelle; nie die Reissleine lockern |
| «FEHLER beim Push» | `git status`, Fernstand | `git pull --rebase` und pushen; Anmeldefehler → melden |
| Test- oder Startfehler (`uv`, Python) | Fehlermeldung | beheben, wenn klar; sonst melden |
| Lauf «fertig», aber Seite nicht neu: Pages-Deploy rot (`gh run list -R hilfsscheriff/Vivino-check -L 3`) | `gh run view <id> --log-failed`, githubstatus.com | Störung bei GitHub → `gh run rerun <id>`, sonst beim nächsten Termin. Veraltete Action (z.B. 04.12.2026: «No artifacts named github-pages» mit upload-pages-artifact@v3/deploy-pages@v4) → `.github/workflows/pages.yml` auf die aktuellen Hauptversionen anheben, pushen |

### Eingebrochene Quelle

Drei mögliche Befunde, und nur zwei erlauben `--trotzdem`:

1. **Leser kaputt** – die Seite ist erreichbar und zeigt Aktionen/Produkte, der Adapter
   findet aber keine (Seite umgebaut, wie DIVO/Alloboissons am 04.12.2026: JSON-Kacheln
   wurden zu HTML). → Leser reparieren, dann `nachlauf.sh --quellen <X,…>`.
   `--trotzdem` ist hier **verboten** – sonst fehlt die Quelle still.
2. **Echt leer** – die Seite zeigt diese Woche wirklich keine Aktionen (z.B. Allo
   Boissons am 27.11.2026). Im HTML nachweisen (0 Produktkacheln, Text «keine
   Produkte» o.ä.), nicht vermuten. → `nachlauf.sh --ab report --trotzdem`.
3. **Gesperrt** – 403, Captcha, Datadome, robots.txt verbietet. **Nie umgehen**
   (kein User-Agent-Trick, kein Proxy, kein Browser-Umweg). →
   `nachlauf.sh --ab report --trotzdem`, in der Meldung nennen.

Sind mehrere Quellen eingebrochen, jede einzeln einordnen. `--trotzdem` nur, wenn
*alle* eingebrochenen Quellen Befund 2 oder 3 sind und reparierte bereits nachgeholt.

### Leser reparieren

1. Aktuelle Seite unter `/private/tmp` speichern, Struktur verstehen (Kacheln, Preise,
   Streichpreis, Gebinde, Warengruppe, Link). Bestehende Regeln im Adapter beibehalten –
   sie sind an echten Seiten gemessen und in den Tests begründet.
2. Adapter anpassen (alte Form weiter lesbar lassen, wenn billig).
3. Gekürzte echte Seite als Vorlage nach `tests/fixtures/` (gz, ohne Tokens/Cookies,
   ohne Personendaten) und Tests in `tests/test_<adapter>.py`, die genau den neuen Fall
   abdecken.
4. Gegen die echte Seite laufen lassen und Stichproben prüfen: Anzahl plausibel,
   Preise = Seite, Streichpreis = Seite, Kartonzwang richtig, kein Nicht-Wein.
5. `uv run pytest -q` **komplett grün**, sonst nicht einchecken.
6. Einchecken mit sprechender Nachricht (was hat sich an der Seite geändert, was macht
   der Leser jetzt), `git push origin HEAD:main`.
7. `bash scripts/nachlauf.sh --quellen <X> --datum <Freitag dd.mm.yyyy>`.

## 3. Grenzen

- Sperren, Captchas, robots.txt nie umgehen. Lieber eine Quelle weniger.
- Nie eine Note raten oder von Hand eintragen. Die Reissleine nie abschwächen.
- Seitensperre (`SEITE_MIN_ANTEIL`, `_einbrueche`) und Reissleine nicht ändern, um einen
  Lauf durchzubringen. Ist eine Schwelle wirklich falsch, nur melden.
- Kein `git push --force`, kein `reset --hard` über fremde Änderungen. Liegt nicht
  eingecheckte Handarbeit im Repo, die nicht vom Lauf stammt: nicht anfassen, nicht mit
  einchecken (nur gezielt die eigenen Dateien `git add`).
- Nur in diesem Repo arbeiten. Nichts installieren ausser über `uv`.
- Kein Erfolg ohne Beleg: «aufgeschaltet» erst, wenn `git push` geklappt hat, der
  Pages-Lauf zu diesem Commit grün ist (`gh run list -R hilfsscheriff/Vivino-check -L 1`)
  und die ausgelieferte Seite (`curl` mit `?x=<zufall>`) dieselbe Prüfsumme hat wie
  `docs/index.html`.
- Höchstens zwei Reparaturversuche je Termin. Bleibt es unklar: nichts veröffentlichen,
  der alte Stand bleibt online, melden.

## 4. Melden

- Lief alles von selbst: keine Meldung, nur kurze Antwort im Lauf.
- Sonst eine Mail an Rafi (Adresse und Weg stehen in der geplanten Aufgabe, nicht in
  diesem öffentlichen Repo), Betreff «Vivino Wein Scanner – Wochenlauf <dd.mm.>:
  <repariert | nachgeholt | nicht aufgeschaltet>». Inhalt kurz: was schief lief, Befund
  je Quelle, was geändert wurde (Commits), ob die Seite online ist (Anzahl Weine,
  bewertet), was offen bleibt.
- Zusätzlich eine Zeile ins Protokoll (`state/wochenlauf.log` und Kurzprotokoll),
  beginnend mit «Wächter:».
