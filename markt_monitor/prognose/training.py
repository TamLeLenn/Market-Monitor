"""Wöchentliches Training (sonntags) – und das erste Training beim allerersten Lauf.

1. Ehrlicher Rückblick-Test (Walk-forward-Backtest) über die letzten 12 Monate.
2. Modell B neu trainieren – mit allen bis jetzt bekannten Daten.
3. Ensemble-Gewichte, Spanne und Sicherheit aus dem Rückblick übernehmen.
4. Vorlaufeffekte zwischen den Märkten statistisch prüfen.
5. Musterdepot: Wochenbilanz und Push "Was wäre passiert, wenn …".
"""
from __future__ import annotations

import logging
import time

import pandas as pd

from ..config import Konfiguration
from ..daten.speicher import Datenbank
from ..raster import Raster, raster_aus_db
from ..zeit import jetzt as jetzt_utc
from .auswertung import speichere_backtest
from .backtest import trainiere_endgueltig, walk_forward
from .guete import guete_kurztext
from .merkmale import grundlagen
from .musterdepot import aktualisiere_musterdepot, wochenbericht_text
from .zusammenhaenge import vorlauf_dashboard, vorlauf_tests

log = logging.getLogger(__name__)


def trainiere_modelle(cfg: Konfiguration, db: Datenbank, raster: Raster, jetzt: pd.Timestamp, protokoll=None) -> dict:
    from .live import speichere_modelle

    t0 = time.time()
    bt, parameter, infos = walk_forward(cfg, raster)
    speichere_backtest(db, bt)
    modelle = trainiere_endgueltig(cfg, raster)
    speichere_modelle(db, modelle, parameter, jetzt)
    try:
        db.setze_meta("vorlauf", vorlauf_dashboard(cfg, vorlauf_tests(grundlagen(raster))))
    except Exception as e:  # Vorlauf-Tests sind nur Zusatzinfo
        if protokoll:
            protokoll.fehler("Vorlauf-Tests", e)
    db.setze_meta("letztes_training", str(jetzt))
    if protokoll:
        protokoll.info(f"Training fertig in {time.time() - t0:.0f} s: {len(bt)} Rückblick-Prognosen, "
                       f"{len(modelle)} Modelle.")
    return infos


def woechentliches_training(cfg: Konfiguration, db: Datenbank, senden: bool = True) -> bool:
    from ..lauf import Protokoll

    jetzt = jetzt_utc()
    start = time.time()
    p = Protokoll()
    ok = True
    raster = None
    try:
        raster = raster_aus_db(cfg, db, jetzt)
        trainiere_modelle(cfg, db, raster, jetzt, p)
    except Exception as e:
        p.fehler("Training", e, kritisch=True)
        ok = False
    try:
        aktualisiere_musterdepot(cfg, db, raster)
        if senden and cfg.musterdepot.get("wochenbericht_push", True):
            bericht = wochenbericht_text(cfg, db, jetzt)
            if bericht:
                from ..benachrichtigung.senden import Nachricht, sende

                titel, text = bericht
                text += "\n\n" + guete_kurztext(cfg, db)
                link = cfg.dashboard_url + "#musterdepot" if cfg.dashboard_url else ""
                z = sende(cfg, Nachricht(titel=titel, text=text, tags=["bar_chart"], link=link))
                p.info("Wochenbericht gesendet." if z.ok else f"Wochenbericht nicht zugestellt: {z.fehler}")
    except Exception as e:
        p.fehler("Musterdepot-Wochenbericht", e)
    db.speichere_lauf(jetzt, "Training", ok, time.time() - start, p.meldungen[-12:])
    log.info("Training %s in %.0f s", "ok" if ok else "FEHLGESCHLAGEN", time.time() - start)
    return ok
