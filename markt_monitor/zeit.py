"""Zeit (immer deutsche Zeit in der Anzeige) und deutsche Zahlenformate."""
from __future__ import annotations

import math
import os

import pandas as pd

BERLIN = "Europe/Berlin"
STUNDE = pd.Timedelta(hours=1)
MINUS = "−"  # typografisches Minuszeichen, wie in "−2,4 %"

WOCHENTAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def jetzt() -> pd.Timestamp:
    """Aktuelle Zeit in UTC. Für Tests über MARKT_MONITOR_JETZT einstellbar."""
    fest = os.environ.get("MARKT_MONITOR_JETZT")
    if fest:
        t = pd.Timestamp(fest)
        return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return pd.Timestamp.now(tz="UTC")


def utc(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def berlin(t) -> pd.Timestamp:
    return utc(t).tz_convert(BERLIN)


def zeit_text(t, mit_datum: bool = True, mit_wochentag: bool = False) -> str:
    """z. B. '16.12.2026, 14:07 Uhr'."""
    if t is None or (isinstance(t, float) and math.isnan(t)):
        return "–"
    b = berlin(t)
    teile = []
    if mit_wochentag:
        teile.append(WOCHENTAGE[b.weekday()] + ",")
    if mit_datum:
        teile.append(b.strftime("%d.%m.%Y,"))
    teile.append(b.strftime("%H:%M Uhr"))
    return " ".join(teile)


def datum_text(t) -> str:
    return berlin(t).strftime("%d.%m.%Y")


def zahl(x: float | None, stellen: int = 2, vorzeichen: bool = False) -> str:
    """Deutsche Schreibweise: 23.456,78 – mit echtem Minuszeichen."""
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "–"
    gerundet = round(float(x), stellen)
    text = f"{abs(gerundet):,.{stellen}f}".replace(",", "§").replace(".", ",").replace("§", ".")
    if gerundet < 0:
        return MINUS + text
    if vorzeichen and gerundet > 0:
        return "+" + text
    return text


def prozent(anteil: float | None, stellen: int = 1, vorzeichen: bool = True) -> str:
    """0.024 -> '+2,4 %', -0.031 -> '−3,1 %'."""
    if anteil is None or (isinstance(anteil, float) and not math.isfinite(anteil)):
        return "–"
    return zahl(anteil * 100.0, stellen, vorzeichen) + " %"


def preis(x: float | None, stellen: int = 2) -> str:
    return zahl(x, stellen, vorzeichen=False)
