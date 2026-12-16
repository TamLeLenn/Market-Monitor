#!/usr/bin/env bash
# Lädt die Datenbank aus dem Branch "daten" (falls es ihn schon gibt).
set -euo pipefail
mkdir -p daten
if git ls-remote --exit-code --heads origin daten >/dev/null 2>&1; then
  git fetch --quiet --depth=1 origin daten
  git show FETCH_HEAD:markt.db.gz > daten/markt.db.gz
  gunzip -f daten/markt.db.gz
  python3 -c "import sqlite3; print(sqlite3.connect('daten/markt.db').execute('select count(*) from kurse').fetchone()[0])" > daten/.anzahl_vorher
  echo "Datenbank geladen ($(du -h daten/markt.db | cut -f1), $(cat daten/.anzahl_vorher) Kurse)."
else
  echo "Noch kein Branch 'daten' – erster Start: die Historie wird komplett geladen."
  echo 0 > daten/.anzahl_vorher
fi
