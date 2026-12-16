#!/usr/bin/env bash
# Sichert die Datenbank im Branch "daten" – als EIN Commit, der jedes Mal
# ersetzt wird. So wächst das Repository nicht mit jeder Stunde.
set -euo pipefail
DB=daten/markt.db
if [ ! -f "$DB" ]; then echo "Keine Datenbank vorhanden – nichts zu sichern."; exit 0; fi

# Schutz: eine beschädigte oder plötzlich viel kleinere Datenbank wird nicht gesichert
python3 - <<'PY'
import os, sqlite3, sys
con = sqlite3.connect("daten/markt.db")
if con.execute("pragma integrity_check").fetchone()[0] != "ok":
    sys.exit("Datenbank ist beschädigt – sie wird NICHT gesichert (der alte Stand bleibt erhalten).")
n = con.execute("select count(*) from kurse").fetchone()[0]
vorher = int(open("daten/.anzahl_vorher").read().strip() or 0) if os.path.exists("daten/.anzahl_vorher") else 0
if n < 0.9 * vorher:
    sys.exit(f"Datenbank hat deutlich weniger Kurse als vorher ({n} statt {vorher}) – wird NICHT gesichert.")
print(f"Datenbank ok ({n} Kurse).")
PY

TMP="${RUNNER_TEMP:-/tmp}"
gzip -c -6 "$DB" > "$TMP/markt.db.gz"
export GIT_AUTHOR_NAME="github-actions[bot]" GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
blob_db=$(git hash-object -w "$TMP/markt.db.gz")
blob_txt=$(printf '%s\n' "Dieser Branch enthält nur die Datenbank des Markt-Monitors (markt.db.gz)." \
  "Er wird bei jedem Lauf automatisch überschrieben. Bitte nicht von Hand ändern." | git hash-object -w --stdin)
tree=$(printf '100644 blob %s\tLIESMICH.txt\n100644 blob %s\tmarkt.db.gz\n' "$blob_txt" "$blob_db" | git mktree)
commit=$(git commit-tree "$tree" -m "Datenstand $(date -u +%Y-%m-%dT%H:%MZ)")
for versuch in 1 2 3 4; do
  if git push --quiet --force origin "$commit:refs/heads/daten"; then
    echo "Datenbank gesichert ($(du -h "$TMP/markt.db.gz" | cut -f1) komprimiert)."
    exit 0
  fi
  echo "Hochladen fehlgeschlagen, neuer Versuch in $((versuch * 5)) s …"
  sleep $((versuch * 5))
done
echo "Datenbank konnte nicht gesichert werden." >&2
exit 1
