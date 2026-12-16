"""Befehle des Markt-Monitors.

  python -m markt_monitor run          stündlicher Lauf (Daten, Prognose, Alarme, Dashboard)
  python -m markt_monitor train        wöchentlich: Backtest + Neutraining + Musterdepot-Bilanz
  python -m markt_monitor test-push    Probe-Nachricht an dein Handy schicken
  python -m markt_monitor dashboard    nur das Dashboard neu erzeugen
  python -m markt_monitor backtest     Backtest-Ergebnisse als Text ausgeben
"""
from __future__ import annotations

import argparse
import logging
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="markt_monitor", description="Markt-Monitor")
    parser.add_argument("befehl", choices=["run", "train", "test-push", "dashboard", "backtest"])
    parser.add_argument("--ohne-push", action="store_true", help="keine Nachrichten senden (zum Ausprobieren)")
    parser.add_argument("-v", "--ausfuehrlich", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.ausfuehrlich else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for laut in ("yfinance", "urllib3", "peewee", "curl_cffi"):
        logging.getLogger(laut).setLevel(logging.WARNING)

    from .config import KonfigFehler, lade_konfiguration
    from .daten.speicher import Datenbank

    try:
        cfg = lade_konfiguration()
    except KonfigFehler as e:
        print(f"FEHLER in config.yaml: {e}", file=sys.stderr)
        return 2

    db = Datenbank(cfg.datenbank_pfad)
    try:
        if args.befehl == "run":
            from .lauf import stuendlicher_lauf

            return 0 if stuendlicher_lauf(cfg, db, senden=not args.ohne_push) else 1
        if args.befehl == "dashboard":
            from .dashboard.bauen import baue_dashboard
            from .lage import alle_lagen
            from .raster import korrelationen, raster_aus_db
            from .zeit import jetzt

            from .prognose.live import anzeige_zusatz

            j = jetzt()
            r = raster_aus_db(cfg, db, j)
            baue_dashboard(cfg, db, j, alle_lagen(cfg, db, j), korrelationen(r), anzeige_zusatz(cfg, db, j))
            return 0
        if args.befehl == "test-push":
            from .benachrichtigung.probe import probe_nachricht

            return 0 if probe_nachricht(cfg, db) else 1
        if args.befehl == "train":
            from .prognose.training import woechentliches_training

            return 0 if woechentliches_training(cfg, db, senden=not args.ohne_push) else 1
        if args.befehl == "backtest":
            from .prognose.bericht import backtest_text

            print(backtest_text(cfg, db))
            return 0
    finally:
        db.schliessen()
    return 0


if __name__ == "__main__":
    sys.exit(main())
