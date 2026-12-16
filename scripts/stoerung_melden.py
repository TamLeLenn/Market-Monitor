"""Meldet per Push, wenn der stündliche Lauf 3-mal hintereinander fehlschlägt
(und noch einmal, wenn er danach wieder funktioniert).

Bewusst nur mit Python-Bordmitteln geschrieben: Es soll auch dann
funktionieren, wenn z. B. die Installation der Bibliotheken gescheitert ist.

Aufruf im Workflow:
  python3 scripts/stoerung_melden.py fehler    (nach einem fehlgeschlagenen Lauf)
  python3 scripts/stoerung_melden.py erfolg    (nach einem erfolgreichen Lauf)
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

GRENZE = 3
WORKFLOW = "stuendlich.yml"


def _api(pfad: str) -> dict:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{pfad}",
        headers={
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "markt-monitor",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def fruehere_ergebnisse() -> list[str]:
    """Ergebnisse der vorherigen abgeschlossenen Läufe (neueste zuerst), ohne abgebrochene."""
    daten = _api(f"actions/workflows/{WORKFLOW}/runs?per_page=20")
    eigene = str(os.environ.get("GITHUB_RUN_ID", ""))
    return [
        r["conclusion"]
        for r in daten.get("workflow_runs", [])
        if str(r["id"]) != eigene and r.get("status") == "completed" and r.get("conclusion") in ("success", "failure")
    ]


def kanal() -> str:
    try:
        text = Path("config.yaml").read_text(encoding="utf-8")
        m = re.search(r"^\s*kanal:\s*([a-z]+)", text, re.M)
        return m.group(1) if m else "ntfy"
    except OSError:
        return "ntfy"


def ntfy_server() -> str:
    try:
        text = Path("config.yaml").read_text(encoding="utf-8")
        m = re.search(r"^\s*ntfy_server:\s*(\S+)", text, re.M)
        return m.group(1).rstrip("/") if m else "https://ntfy.sh"
    except OSError:
        return "https://ntfy.sh"


def senden(titel: str, text: str, prioritaet: int) -> None:
    k = kanal()
    link = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions"
    gesendet = False
    if k in ("ntfy", "beide") and os.environ.get("NTFY_TOPIC"):
        body = json.dumps(
            {"topic": os.environ["NTFY_TOPIC"], "title": titel, "message": text, "priority": prioritaet,
             "tags": ["rotating_light"], "click": link}
        ).encode()
        req = urllib.request.Request(ntfy_server(), data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()
        gesendet = True
    if k in ("telegram", "beide") and os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        body = json.dumps({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": f"{titel}\n\n{text}\n\n{link}",
                           "disable_web_page_preview": True}).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
            data=body, headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=20).read()
        gesendet = True
    print("Nachricht gesendet." if gesendet else "Kein Kanal eingerichtet (Secrets fehlen) – nichts gesendet.")


def main() -> int:
    modus = sys.argv[1] if len(sys.argv) > 1 else "fehler"
    try:
        frueher = fruehere_ergebnisse()
    except Exception as e:  # ohne Verlauf lieber nichts senden als falsch alarmieren
        print(f"Lauf-Verlauf nicht abrufbar: {e}")
        return 0
    serie = 0
    for e in frueher:
        if e != "failure":
            break
        serie += 1
    print(f"Modus {modus}: {serie} Fehlläufe direkt davor.")
    try:
        if modus == "fehler" and serie == GRENZE - 1:
            senden(
                "🔴 Markt-Monitor: 3 Läufe hintereinander fehlgeschlagen",
                "Die stündliche Überwachung funktioniert gerade nicht. Häufige Ursachen: Yahoo Finance "
                "nicht erreichbar, GitHub-Störung oder ein Tippfehler in config.yaml. "
                "Antippen öffnet die Protokolle auf GitHub.",
                4,
            )
        elif modus == "erfolg" and serie >= GRENZE:
            senden("🟢 Markt-Monitor läuft wieder",
                   f"Nach {serie} fehlgeschlagenen Läufen hat es wieder geklappt.", 3)
    except Exception as e:
        print(f"Senden fehlgeschlagen: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
