"""Der stündliche Lauf – jeder Schritt ist einzeln abgesichert.

Fällt ein Schritt aus (z. B. Nachrichten-Feeds nicht erreichbar), wird das
protokolliert und der Rest läuft weiter. Als "fehlgeschlagen" gilt ein Lauf
nur, wenn gar keine Kurse geladen werden konnten oder ein unerwarteter
Fehler das Dashboard verhindert hat.
"""
from __future__ import annotations

import logging
import time
import traceback

import pandas as pd

from .config import Konfiguration
from .daten.aktualisieren import aktualisiere_kurse
from .daten.speicher import Datenbank
from .lage import alle_lagen
from .raster import korrelationen, raster_aus_db
from .zeit import jetzt as jetzt_utc

log = logging.getLogger(__name__)


class Protokoll:
    def __init__(self):
        self.meldungen: list[str] = []
        self.kritisch = False

    def info(self, text: str) -> None:
        log.info(text)
        self.meldungen.append(text)

    def fehler(self, schritt: str, e: BaseException, kritisch: bool = False) -> None:
        log.error("%s fehlgeschlagen: %s\n%s", schritt, e, traceback.format_exc())
        self.meldungen.append(f"{schritt}: {type(e).__name__}: {e}")
        if kritisch:
            self.kritisch = True


def stuendlicher_lauf(cfg: Konfiguration, db: Datenbank, jetzt: pd.Timestamp | None = None,
                      senden: bool = True) -> bool:
    """Führt einen kompletten Lauf aus. Rückgabe: True = ok."""
    jetzt = jetzt or jetzt_utc()
    start = time.time()
    p = Protokoll()

    # 1. Kurse
    try:
        bericht = aktualisiere_kurse(cfg, db)
        for mid, fehler in bericht.fehler.items():
            p.meldungen.append(f"Kurse {cfg.markt(mid).name}: {fehler}")
        for mid, notizen in bericht.notizen.items():
            for n in notizen[-3:]:
                p.meldungen.append(f"Datenprüfung {cfg.markt(mid).name}: {n}")
        if bericht.alle_fehlgeschlagen:
            p.kritisch = True
            p.meldungen.append("Kein einziger Markt konnte aktualisiert werden.")
    except Exception as e:
        p.fehler("Kursabruf", e, kritisch=True)

    # 2. Lage aller Märkte
    lagen = {}
    try:
        lagen = alle_lagen(cfg, db, jetzt)
    except Exception as e:
        p.fehler("Marktlage", e, kritisch=True)

    zusatz: dict = {}

    # 3. Stundenraster + Korrelationen
    raster = None
    korr = None
    try:
        raster = raster_aus_db(cfg, db, jetzt)
        korr = korrelationen(raster)
    except Exception as e:
        p.fehler("Stundenraster", e)

    # 4. Prognosen (Etappe 3)
    try:
        from .prognose.live import prognose_schritt

        zusatz.update(prognose_schritt(cfg, db, jetzt, lagen, raster, p))
    except ModuleNotFoundError:
        pass
    except Exception as e:
        p.fehler("Prognose", e)

    # 5. Alarme + Push (Etappe 2)
    try:
        from .alarme.ablauf import alarm_schritt

        alarm_schritt(cfg, db, jetzt, lagen, raster, zusatz, p, senden=senden)
    except ModuleNotFoundError:
        pass
    except Exception as e:
        p.fehler("Alarme", e)

    # 6. Prüfzeitpunkt merken (Bezug für "seit der letzten Prüfung")
    for mid, lage in lagen.items():
        if lage.pruefbar and lage.preis:
            db.speichere_pruefung(mid, jetzt, lage.preis)

    # 7. Lauf protokollieren (vor dem Dashboard, damit er dort erscheint)
    ok = not p.kritisch
    db.speichere_lauf(jetzt, "stündlich", ok, time.time() - start, p.meldungen[-12:])

    # 8. Dashboard
    try:
        from .dashboard.bauen import baue_dashboard

        if zusatz.get("warnungen") is None:
            zusatz["warnungen"] = []
        if p.kritisch:
            zusatz["warnungen"].append("Beim letzten Lauf konnten keine neuen Kurse geladen werden. Angezeigt werden ältere Daten.")
        baue_dashboard(cfg, db, jetzt, lagen, korr, zusatz)
    except Exception as e:
        p.fehler("Dashboard", e, kritisch=True)
        ok = False
        db.speichere_lauf(jetzt, "stündlich", ok, time.time() - start, p.meldungen[-12:])
    log.info("Lauf beendet: %s in %.1f s", "ok" if ok else "FEHLER", time.time() - start)
    return ok
