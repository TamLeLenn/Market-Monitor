"""Testmodus: schickt eine Probe-Nachricht an dein Handy – ohne auf echte Bewegungen zu warten.

Nutzt echte aktuelle Kurse (falls vorhanden) und baut daraus einen Beispiel-Alarm
im echten Format, deutlich als PROBE gekennzeichnet.
"""
from __future__ import annotations

import logging

from ..alarme.regeln import Treffer
from ..config import Konfiguration
from ..daten.speicher import Datenbank
from ..lage import alle_lagen
from ..zeit import jetzt as jetzt_utc
from ..zeit import prozent
from .senden import Nachricht, sende
from .text import nachrichtentext

log = logging.getLogger(__name__)


def probe_nachricht(cfg: Konfiguration, db: Datenbank) -> bool:
    j = jetzt_utc()
    lagen = {}
    try:
        lagen = alle_lagen(cfg, db, j)
    except Exception as e:
        log.warning("Keine Kursdaten für die Probe: %s", e)
    m = cfg.maerkte[0]
    lage = lagen.get(m.id)
    if lage is None or lage.preis is None:
        from ..lage import Lage

        lage = Lage(markt=m, status="offen", offen=True, pruefbar=True, preis=None)
    wert = -0.024  # Beispielwert – die Probe soll nicht wie ein echter Alarm aussehen
    treffer = [Treffer("a", f"{prozent(wert)} in 1 Std. (BEISPIELWERT für die Probe)", wert)]
    schlagzeilen = []
    try:  # echte Schlagzeilen: so prüft die Probe gleich mit, ob die Nachrichten-Feeds funktionieren
        from ..nachrichten.rss import schlagzeilen_fuer

        schlagzeilen = schlagzeilen_fuer(cfg, [m], j).get(m.id, [])
        print(f"Schlagzeilen für {m.name} gefunden: {len(schlagzeilen)}")
    except Exception as e:
        print(f"Schlagzeilen nicht abrufbar: {e}")
    prognose = {
        "ziel_zeit": "in 1 Std.",
        "richtung": "seitwärts",
        "erwartet": "+0,0 %",
        "spanne": "−0,3 % … +0,3 %",
        "sicherheit": "50 %",
        "begruendung": "Beispieltext: So erscheint die Begründung der Prognose.",
    }
    text = nachrichtentext(lage, treffer, lagen or {m.id: lage}, None, schlagzeilen, prognose, cfg.dashboard_url,
                           probe=True)
    try:
        from ..nachrichten.rss import FEED_STATUS

        if FEED_STATUS:
            text += "\n\nTechnik-Check Nachrichten-Feeds:\n" + "\n".join(f"• {k}: {v}" for k, v in FEED_STATUS.items())
    except Exception:
        pass
    n = Nachricht(
        titel=f"🧪 Probe: {m.name} {prozent(wert)} in 1 Std.",
        text=text,
        hoch=False,
        tags=["test_tube"],
        link=cfg.dashboard_url,
    )
    erg = sende(cfg, n)
    if erg.ok:
        print(f"✓ Probe-Nachricht gesendet über: {', '.join(erg.erfolgreich)}")
    for kanal, fehler in erg.fehler.items():
        print(f"✗ {kanal}: {fehler}")
    if not erg.ok and not erg.fehler:
        print("✗ Kein Kanal gewählt (config.yaml → benachrichtigung → kanal).")
    return erg.ok
