"""Bremse gegen zu viele Nachrichten.

Pro Markt höchstens ein Alarm in `sperre_stunden` – außer die Bewegung hat
sich seit dem letzten Alarm um mindestens `ausnahme_prozentpunkte` verstärkt.
"""
from __future__ import annotations

import pandas as pd


def darf_senden(
    letzter: tuple[pd.Timestamp, float] | None,
    jetzt: pd.Timestamp,
    staerke_jetzt: float,
    sperre_stunden: float,
    ausnahme_prozentpunkte: float,
) -> tuple[bool, str]:
    """letzter = (Zeitpunkt, Stärke) des letzten Alarms für diesen Markt; Stärke als Anteil."""
    if letzter is None:
        return True, "erster Alarm"
    zeit, staerke_vorher = letzter
    if jetzt - zeit >= pd.Timedelta(hours=sperre_stunden):
        return True, "Sperrzeit abgelaufen"
    zuwachs_pp = (staerke_jetzt - staerke_vorher) * 100
    if zuwachs_pp >= ausnahme_prozentpunkte - 1e-9:
        return True, f"Bewegung um {zuwachs_pp:.1f} Prozentpunkte verstärkt"
    rest = pd.Timedelta(hours=sperre_stunden) - (jetzt - zeit)
    minuten = int(rest.total_seconds() // 60)
    return False, f"letzter Alarm vor weniger als {sperre_stunden:g} Std. (noch {minuten} Min. gesperrt)"
