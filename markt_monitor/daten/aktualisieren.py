"""Neue Kurse holen, prüfen und speichern."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pandas as pd

from ..config import Konfiguration
from .abruf import lade_kurse
from .qualitaet import pruefe_kurse
from .speicher import Datenbank

log = logging.getLogger(__name__)


@dataclass
class Abrufbericht:
    ok: dict[str, int] = field(default_factory=dict)        # markt -> Anzahl gespeicherter Kerzen
    fehler: dict[str, str] = field(default_factory=dict)    # markt -> Fehlertext
    notizen: dict[str, list[str]] = field(default_factory=dict)

    @property
    def alle_fehlgeschlagen(self) -> bool:
        return not self.ok and bool(self.fehler)


def aktualisiere_kurse(cfg: Konfiguration, db: Datenbank, lader=lade_kurse) -> Abrufbericht:
    bericht = Abrufbericht()
    for m in cfg.maerkte:
        try:
            letzte = db.letzte_kurszeit(m.id)
            if letzte is None:
                log.info("%s: lade komplette Historie (%s Tage)", m.name, cfg.daten["historie_tage"])
                neu = lader(
                    m.ticker,
                    tage=int(cfg.daten["historie_tage"]),
                    wiederholungen=int(cfg.daten["wiederholungen"]),
                    wartezeiten=list(cfg.daten["wartezeit_sekunden"]),
                )
            else:
                # 3 Tage Überlappung: vorläufige Kerzen werden so durch endgültige ersetzt
                neu = lader(
                    m.ticker,
                    tage=None,
                    start=letzte - pd.Timedelta(days=3),
                    wiederholungen=int(cfg.daten["wiederholungen"]),
                    wartezeiten=list(cfg.daten["wartezeit_sekunden"]),
                )
            vorher = db.kurse(m.id, seit=neu.index[0] - pd.Timedelta(days=10))
            vorher = vorher[vorher.index < neu.index[0]]
            vorher_schluss = float(vorher["close"].iloc[-1]) if not vorher.empty else None
            pruef = pruefe_kurse(neu, vorher_schluss, cfg.max_sprung(m))
            # alte Kerzen im neu geladenen Zeitraum ersetzen (inkl. inzwischen verworfener)
            db.con.execute(
                "DELETE FROM kurse WHERE markt=? AND zeit>=?",
                (m.id, int(neu.index[0].timestamp())),
            )
            n = db.speichere_kurse(m.id, pruef.sauber)
            bericht.ok[m.id] = n
            if pruef.notizen:
                bericht.notizen[m.id] = pruef.notizen
                for z in pruef.notizen:
                    log.info("%s: %s", m.name, z)
        except Exception as e:
            bericht.fehler[m.id] = str(e)
            log.error("%s: Kursabruf fehlgeschlagen: %s", m.name, e)
    return bericht
