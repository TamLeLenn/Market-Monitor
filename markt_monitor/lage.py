"""Aktuelle Lage eines Marktes: Kurs, Änderungen, offen/geschlossen.

Wird von Alarmen, Push-Nachrichten und Dashboard gemeinsam genutzt, damit
überall dieselben Zahlen stehen.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import Konfiguration, Markt
from .daten.speicher import Datenbank
from .kalender import Handelskalender, kalender
from .zeit import STUNDE, zeit_text


@dataclass
class Lage:
    markt: Markt
    status: str                      # offen | geschlossen | Mittagspause | keine aktuellen Daten | keine Daten
    offen: bool                      # jetzt geöffnet
    pruefbar: bool                   # seit der letzten Prüfung gehandelt + Daten frisch + bestätigt
    preis: float | None = None
    kurszeit: pd.Timestamp | None = None
    aenderung_1h: float | None = None
    referenz_1h: float | None = None
    referenz_1h_text: str = ""
    aenderung_tag: float | None = None
    referenz_tag: float | None = None
    tag: str = ""                    # Handelstag (für "einmal pro Tag")
    luecke: float | None = None      # Eröffnungslücke (nur direkt nach Handelsbeginn)
    luecke_pause_h: float = 0.0
    eroeffnungskurs: float | None = None
    naechste_oeffnung: pd.Timestamp | None = None
    verdaechtig: bool = False
    hinweis: str = ""

    @property
    def staerke(self) -> float:
        """Stärke der Bewegung für die Alarm-Bremse: max(|1 Std.|, |Tag|)."""
        werte = [abs(x) for x in (self.aenderung_1h, self.aenderung_tag) if x is not None and np.isfinite(x)]
        return max(werte) if werte else 0.0


def preis_bis(kurse: pd.DataFrame, t: pd.Timestamp) -> float | None:
    """Schlusskurs der letzten vollständigen Stundenkerze bis t (Kerzenende <= t)."""
    s = kurse["close"][kurse.index + STUNDE <= t]
    return float(s.iloc[-1]) if len(s) else None


def preis_vor(kurse: pd.DataFrame, t: pd.Timestamp) -> float | None:
    """Schlusskurs der letzten Kerze, die vor t begonnen hat (z. B. letzter Kurs einer Sitzung)."""
    s = kurse["close"][kurse.index < t]
    return float(s.iloc[-1]) if len(s) else None


def intraday_renditen(kurse: pd.DataFrame) -> pd.Series:
    """Stundenrenditen innerhalb einer Handelssitzung (ohne Übernacht-Lücken).

    Folgt eine Kerze direkt (<= 1 Std.) auf die vorige: Schluss/Vorschluss - 1,
    sonst (erste Kerze nach einer Pause): Schluss/Eröffnung - 1.
    """
    if kurse.empty:
        return pd.Series(dtype=float)
    c = kurse["close"]
    abstand = kurse.index.to_series().diff()
    direkt = abstand <= STUNDE
    r = np.where(direkt, c / c.shift(1) - 1, c / kurse["open"] - 1)
    return pd.Series(r, index=kurse.index).iloc[1:]


def ermittle_lage(
    cfg: Konfiguration,
    db: Datenbank,
    m: Markt,
    jetzt: pd.Timestamp,
    kal: Handelskalender | None = None,
    kurse: pd.DataFrame | None = None,
) -> Lage:
    kal = kal or kalender(m.kalender, jetzt)
    if kurse is None:
        kurse = db.kurse(m.id, seit=jetzt - pd.Timedelta(days=10), mit_verdaechtigen=True)
    kurse = kurse[kurse.index <= jetzt]
    offen = kal.ist_offen(jetzt)
    naechste = None if offen else kal.naechste_oeffnung(jetzt)
    if kurse.empty:
        return Lage(m, "keine Daten", offen, False, naechste_oeffnung=naechste)

    verdaechtig = bool(kurse["verdaechtig"].iloc[-1]) if "verdaechtig" in kurse else False
    k = kurse[kurse["verdaechtig"] == 0] if "verdaechtig" in kurse else kurse
    if k.empty:
        return Lage(m, "keine Daten", offen, False, naechste_oeffnung=naechste, verdaechtig=True)

    preis = float(k["close"].iloc[-1])
    letzte_kerze = k.index[-1]
    kurszeit = min(letzte_kerze + STUNDE, jetzt)

    lp = db.letzte_pruefung(m.id, vor=jetzt)
    seit = lp[0] if lp else jetzt - STUNDE
    handelte = kal.handelte_zwischen(seit, jetzt)
    max_alter = pd.Timedelta(hours=float(cfg.datenqualitaet["max_alter_stunden"]))
    frisch = letzte_kerze >= jetzt - max_alter

    if offen:
        status = "offen" if frisch else "keine aktuellen Daten"
    elif kal.in_pause(jetzt):
        status = "Mittagspause"
    else:
        status = "geschlossen"

    lage = Lage(
        markt=m,
        status=status,
        offen=offen,
        pruefbar=bool(handelte and frisch and not verdaechtig),
        preis=preis,
        kurszeit=kurszeit,
        tag=kal.sitzungsdatum(jetzt),
        naechste_oeffnung=naechste,
        verdaechtig=verdaechtig,
    )
    if verdaechtig:
        lage.hinweis = "Neuester Kurs ist ein unbestätigter Sprung und wird vorerst ignoriert."

    # --- Änderung seit Vortag / 24 Std. ---------------------------------------
    if m.rund_um_die_uhr:
        lage.referenz_tag = preis_bis(k, jetzt - pd.Timedelta(hours=24))
    else:
        vs = kal.vorheriger_schluss(jetzt)
        lage.referenz_tag = preis_vor(k, vs) if vs is not None else None
    if lage.referenz_tag:
        lage.aenderung_tag = preis / lage.referenz_tag - 1

    # --- Änderung seit der letzten Prüfung (ca. 1 Std.) ------------------------
    sitzung = None if m.rund_um_die_uhr else kal.aktuelle_oder_letzte_sitzung(jetzt)
    sitz_beginn = sitzung[0] if sitzung else None
    erste_kerze = None
    if sitz_beginn is not None:
        in_sitzung = k[k.index >= sitz_beginn - pd.Timedelta(minutes=30)]
        if not in_sitzung.empty:
            erste_kerze = in_sitzung.iloc[0]
            lage.eroeffnungskurs = float(erste_kerze["open"])

    if handelte:
        if lp and pd.Timedelta(minutes=30) <= jetzt - lp[0] <= pd.Timedelta(hours=2) and (
            sitz_beginn is None or lp[0] >= sitz_beginn
        ):
            lage.referenz_1h = lp[1]
            lage.referenz_1h_text = f"seit der letzten Prüfung ({zeit_text(lp[0], mit_datum=False)})"
        elif sitz_beginn is not None and sitz_beginn > jetzt - pd.Timedelta(hours=2) and erste_kerze is not None:
            lage.referenz_1h = float(erste_kerze["open"])
            lage.referenz_1h_text = "seit Handelsbeginn"
        else:
            lage.referenz_1h = preis_bis(k, jetzt - STUNDE)
            lage.referenz_1h_text = "in 1 Std."
        if lage.referenz_1h:
            lage.aenderung_1h = preis / lage.referenz_1h - 1

    # --- Eröffnungslücke (nur in der ersten Prüfung nach Handelsbeginn) ------
    if sitz_beginn is not None and erste_kerze is not None and lage.referenz_tag:
        pause = kal.pause_vor_sitzung_stunden(jetzt)
        frueher = lp[0] if lp else jetzt - pd.Timedelta(hours=2)
        if sitz_beginn > frueher and sitz_beginn <= jetzt:
            lage.luecke = float(erste_kerze["open"]) / lage.referenz_tag - 1
            lage.luecke_pause_h = pause
    return lage


def alle_lagen(cfg: Konfiguration, db: Datenbank, jetzt: pd.Timestamp) -> dict[str, Lage]:
    return {m.id: ermittle_lage(cfg, db, m, jetzt) for m in cfg.maerkte}
