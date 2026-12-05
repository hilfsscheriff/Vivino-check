#!/bin/bash
# Einen abgebrochenen Wochenlauf fortsetzen, statt ihn neu zu starten.
#
# Der volle Lauf dauert drei bis vier Stunden, fast alles davon im Abgleich mit
# Vivino. Bricht er am Ende ab — meist an der Seitensperre, weil eine Quelle
# eingebrochen ist —, ist nach der Reparatur nur nachzuholen, was fehlt: die eine
# Quelle neu holen und ab dem Abgleich weiterbauen (bereits bewertete Weine kommen
# aus dem Cache, das dauert Minuten).
#
#   bash scripts/nachlauf.sh --quellen divo,alloboissons   # Quellen neu holen, dann weiter
#   bash scripts/nachlauf.sh --ab rate                      # ab dem Abgleich
#   bash scripts/nachlauf.sh --ab report                    # nur Seite neu bauen
#   bash scripts/nachlauf.sh --ab report --trotzdem         # Seitensperre aussetzen
#
# Wann welche Option gilt, regelt playbooks/reparatur-playbook.md (danach handelt der
# Waechter, die geplante Claude-Aufgabe).
#
# --trotzdem nur nach einer Pruefung je Quelle: die eingebrochene Quelle hat diese
# Woche wirklich keine Aktionen oder ist gesperrt — nie, wenn der Leser kaputt ist.
#
# Alles Uebrige wie im Wochenlauf: dieselbe Sperre (kein zweiter Lauf gleichzeitig),
# dieselbe Reissleine, dieselbe Sicherung von Noten und Preisen, derselbe Commit
# "Wochenlauf <Datum>". Das Datum ist das des Laufs, der nachgeholt wird: am Samstag
# nachgeholt, traegt der Commit trotzdem das Freitagsdatum (--datum).

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
PROJEKT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJEKT" || exit 1
PROTOKOLL="$PROJEKT/state/wochenlauf.log"
LOG="$HOME/Library/Logs/winecheck-wochenlauf.log"
sage() { echo "$(date '+%d.%m.%Y %H:%M:%S')  $*" | tee -a "$PROTOKOLL" "$LOG"; }

QUELLEN=""; AB="rate"; TROTZDEM=0; DATUM="$(date '+%d.%m.%Y')"
while [ $# -gt 0 ]; do
  case "$1" in
    --quellen) QUELLEN="$2"; AB="fetch"; shift 2 ;;
    --ab) AB="$2"; shift 2 ;;
    --trotzdem) TROTZDEM=1; shift ;;
    --datum) DATUM="$2"; shift 2 ;;
    *) echo "unbekannte Option: $1" >&2; exit 2 ;;
  esac
done
case "$AB" in fetch|rate|report) ;; *) echo "--ab fetch|rate|report" >&2; exit 2 ;; esac
if [ "$AB" = "fetch" ] && [ -z "$QUELLEN" ]; then
  echo "--ab fetch braucht --quellen (alles neu holen: scripts/wochenlauf.sh)" >&2; exit 2
fi

SPERRE="$PROJEKT/state/.lauf.lock"
if ! mkdir "$SPERRE" 2>/dev/null; then
  sage "Nachlauf: ein Lauf laeuft schon (Sperre $SPERRE) — abgebrochen."
  exit 3
fi
trap 'rmdir "$SPERRE" 2>/dev/null' EXIT
command -v caffeinate >/dev/null 2>&1 && caffeinate -i -w $$ &

sage "── Nachlauf gestartet (ab $AB${QUELLEN:+, Quellen $QUELLEN}$([ $TROTZDEM = 1 ] && echo ', Seitensperre ausgesetzt'))"

if [ "$AB" = "fetch" ]; then
  sage "Quellen neu holen: $QUELLEN"
  if ! uv run wine-check fetch --retailers "$QUELLEN" --refresh-prices >>"$PROTOKOLL" 2>&1; then
    sage "FEHLER beim Holen — nichts eingecheckt"; exit 1
  fi
  AB="rate"
fi

if [ "$AB" = "rate" ]; then
  sage "Bewertungen abgleichen …"
  if ! uv run wine-check rate >>"$PROTOKOLL" 2>&1; then
    sage "FEHLER beim Abgleich — nichts eingecheckt"; exit 1
  fi
fi

sage "Report und Seite bauen …"
if ! uv run wine-check report --out ./output >>"$PROTOKOLL" 2>&1; then
  sage "FEHLER beim Report — nichts eingecheckt"; exit 1
fi
SEITE_ARGS=()
[ $TROTZDEM = 1 ] && SEITE_ARGS=(--trotzdem)
if ! uv run wine-check site --out ./docs "${SEITE_ARGS[@]+"${SEITE_ARGS[@]}"}" >>"$PROTOKOLL" 2>&1; then
  sage "FEHLER beim Seitenbau — nichts eingecheckt (siehe Protokoll)"; exit 4
fi

# Reissleine wie im Wochenlauf: nie eine schlechtere Datenlage veroeffentlichen.
PRUEFUNG=$(uv run python - <<'PY'
import csv, subprocess, sys
rows = list(csv.DictReader(open("output/results.csv", encoding="utf-8-sig"), delimiter=";"))
bew = sum(1 for r in rows if r.get("vivino_rating"))
blockiert = sum(1 for r in rows if r.get("vivino_status") == "blocked")
alt = subprocess.run(["git", "show", "HEAD:docs/index.html"], capture_output=True, text=True).stdout
alt_bew = alt.count('"r":')
print(f"{len(rows)} Weine, {bew} bewertet, {blockiert} blockiert (bisher {alt_bew} bewertet)")
if blockiert > len(rows) * 0.2:
    sys.exit(f"ABBRUCH: {blockiert} von {len(rows)} blockiert")
if alt_bew >= 20 and bew < alt_bew * 0.66:
    sys.exit(f"ABBRUCH: nur {bew} bewertet gegenüber {alt_bew}")
PY
)
STATUS=$?
sage "$PRUEFUNG"
if [ $STATUS -ne 0 ]; then
  sage "Nicht eingecheckt — der bisherige Stand bleibt online."; exit 5
fi

uv run wine-check ratings-export >>"$PROTOKOLL" 2>&1
uv run wine-check preise-export >>"$PROTOKOLL" 2>&1

if git diff --quiet -- docs state/ratings-cache.json state/preisverlauf.csv; then
  sage "Keine Änderung an der Seite — nichts einzuchecken."
  sage "── Nachlauf fertig"; exit 0
fi
git add docs state/ratings-cache.json state/preisverlauf.csv
if ! git commit -q -m "Wochenlauf $DATUM"; then
  sage "FEHLER beim Einchecken — nicht gepusht"; exit 1
fi
sage "eingecheckt (Nachlauf)"
if git push -q origin HEAD:main 2>>"$PROTOKOLL" \
   || { git pull --rebase -q origin main 2>>"$PROTOKOLL" && git push -q origin HEAD:main 2>>"$PROTOKOLL"; }; then
  sage "gepusht — GitHub Pages liefert in ein bis zwei Minuten aus"
else
  sage "FEHLER beim Push — eingecheckt, aber nicht online"; exit 6
fi
sage "── Nachlauf fertig"
