"""Handelszeiten und Feiertage je Markt.

Grundlage ist die Bibliothek exchange_calendars. Zusätzlich gibt es zwei
eigene Kalender:
  FX   – Devisenmarkt: Sonntag 17 Uhr New York bis Freitag 17 Uhr New York
         (= So. 23 Uhr bis Fr. 23 Uhr deutsche Zeit), geschlossen am 25.12. und 1.1.
  24/7 – rund um die Uhr (Kryptowährungen)

Alle Zeiten intern in UTC. Eine "Sitzung" ist ein zusammenhängender
Handelszeitraum (open bis close), ggf. mit Mittagspause (break).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from .zeit import STUNDE, jetzt

NY = "America/New_York"


def _ns(werte) -> np.ndarray:
    """Zeitstempel -> int64-Nanosekunden (UTC); NaT -> sehr kleiner Wert."""
    idx = pd.DatetimeIndex(werte)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    idx = idx.tz_convert("UTC").as_unit("ns")
    return idx.asi8.copy()


NAT = np.iinfo(np.int64).min


class Handelskalender:
    def __init__(self, code: str, start: pd.Timestamp, ende: pd.Timestamp):
        self.code = code
        self.durchgehend = code == "24/7"
        if code == "24/7":
            tage = pd.date_range(start.normalize(), ende.normalize(), freq="D", tz="UTC")
            plan = pd.DataFrame({"open": tage, "close": tage + pd.Timedelta(days=1)}, index=tage.date)
            plan["break_start"] = pd.NaT
            plan["break_end"] = pd.NaT
        elif code == "FX":
            plan = _fx_plan(start, ende)
        else:
            import exchange_calendars as xc

            try:
                kal = xc.get_calendar(code, start=start.strftime("%Y-%m-%d"), end=ende.strftime("%Y-%m-%d"))
            except Exception as e:  # unbekannter Code o. Ä.
                raise ValueError(
                    f"Unbekannter Börsenkalender '{code}'. Gültig sind z. B. XETR, XNYS, XTKS, CMES, FX, 24/7."
                ) from e
            plan = kal.schedule.copy()
            if "break_start" not in plan:
                plan["break_start"] = pd.NaT
                plan["break_end"] = pd.NaT
        self.plan = plan
        self.labels = np.array([pd.Timestamp(x).date() for x in plan.index])
        self.opens = _ns(plan["open"])
        self.closes = _ns(plan["close"])
        bs = pd.to_datetime(plan["break_start"], utc=True)
        be = pd.to_datetime(plan["break_end"], utc=True)
        self.brk_s = np.where(bs.isna(), NAT, _ns(bs.fillna(pd.Timestamp("1970-01-01", tz="UTC"))))
        self.brk_e = np.where(be.isna(), NAT, _ns(be.fillna(pd.Timestamp("1970-01-01", tz="UTC"))))

    # -- Einzelabfragen ---------------------------------------------------
    def _sitzung_index(self, t: pd.Timestamp) -> int:
        """Index der letzten Sitzung, die vor oder zu t begonnen hat (-1 = keine)."""
        return int(np.searchsorted(self.opens, _ns([t])[0], side="right")) - 1

    def ist_offen(self, t: pd.Timestamp) -> bool:
        return bool(self.offen_array(_ns([t]))[0])

    def in_pause(self, t: pd.Timestamp) -> bool:
        i = self._sitzung_index(t)
        if i < 0:
            return False
        x = _ns([t])[0]
        return bool(self.brk_s[i] != NAT and self.brk_s[i] <= x < self.brk_e[i])

    def aktuelle_oder_letzte_sitzung(self, t: pd.Timestamp) -> tuple[pd.Timestamp, pd.Timestamp] | None:
        i = self._sitzung_index(t)
        if i < 0:
            return None
        return pd.Timestamp(self.opens[i], tz="UTC"), pd.Timestamp(self.closes[i], tz="UTC")

    def sitzungsbeginn(self, t: pd.Timestamp) -> pd.Timestamp | None:
        """Beginn der Sitzung, die zu t läuft (None, wenn geschlossen)."""
        i = self._sitzung_index(t)
        x = _ns([t])[0]
        if i < 0 or x >= self.closes[i]:
            return None
        return pd.Timestamp(self.opens[i], tz="UTC")

    def vorheriger_schluss(self, t: pd.Timestamp) -> pd.Timestamp | None:
        """Schlusszeit der Sitzung VOR der aktuellen (bzw. zuletzt begonnenen) Sitzung.

        Bei 24/7-Märkten: genau 24 Stunden vor t.
        """
        if self.durchgehend:
            return t - pd.Timedelta(hours=24)
        i = self._sitzung_index(t)
        if i < 1:
            return None
        return pd.Timestamp(self.closes[i - 1], tz="UTC")

    def pause_vor_sitzung_stunden(self, t: pd.Timestamp) -> float:
        """Wie lange war der Markt vor dem Beginn der aktuellen Sitzung geschlossen?"""
        if self.durchgehend:
            return 0.0
        i = self._sitzung_index(t)
        if i < 1:
            return float("inf")
        return (self.opens[i] - self.closes[i - 1]) / 3.6e12

    def naechste_oeffnung(self, t: pd.Timestamp) -> pd.Timestamp | None:
        x = _ns([t])[0]
        i = self._sitzung_index(t)
        # in einer Mittagspause: Ende der Pause
        if i >= 0 and self.brk_s[i] != NAT and self.brk_s[i] <= x < self.brk_e[i]:
            return pd.Timestamp(self.brk_e[i], tz="UTC")
        j = int(np.searchsorted(self.opens, x, side="right"))
        if j >= len(self.opens):
            return None
        return pd.Timestamp(self.opens[j], tz="UTC")

    def sitzungsdatum(self, t: pd.Timestamp) -> str:
        """Kennung des Handelstags (für 'einmal pro Tag')."""
        if self.durchgehend:
            return pd.Timestamp(t).tz_convert("Europe/Berlin").strftime("%Y-%m-%d")
        i = self._sitzung_index(t)
        return str(self.labels[i]) if i >= 0 else "?"

    def handelte_zwischen(self, a: pd.Timestamp, b: pd.Timestamp) -> bool:
        return bool(self.handelt_im_intervall(_ns([a]), _ns([b]))[0])

    # -- Vektorisiert (für das Stundenraster) -------------------------------
    def offen_array(self, x_ns: np.ndarray) -> np.ndarray:
        i = np.searchsorted(self.opens, x_ns, side="right") - 1
        gueltig = i >= 0
        ii = np.clip(i, 0, None)
        offen = gueltig & (x_ns < self.closes[ii])
        in_pause = (self.brk_s[ii] != NAT) & (self.brk_s[ii] <= x_ns) & (x_ns < self.brk_e[ii])
        return offen & ~in_pause

    def prognose_moeglich_array(self, x_ns: np.ndarray) -> np.ndarray:
        """Darf zur Zeit x eine Prognose für die nächste Stunde erstellt werden?

        Ja, wenn der Markt offen ist und die laufende Sitzung schon mindestens
        1 Std. läuft – sonst enthielte die "nächste Stunde" die Lücke seit dem
        letzten Schlusskurs (die erste Stundenkerze steht erst nach 1 Std. fest).
        """
        offen = self.offen_array(x_ns)
        if self.durchgehend:
            return offen
        i = np.clip(np.searchsorted(self.opens, x_ns, side="right") - 1, 0, None)
        return offen & (self.opens[i] <= x_ns - 3_600_000_000_000)

    def handelt_im_intervall(self, a_ns: np.ndarray, b_ns: np.ndarray) -> np.ndarray:
        """Gibt es Handel im Zeitraum (a, b]? (Sitzungen überlappen sich nie.)"""
        i = np.searchsorted(self.opens, b_ns, side="left") - 1
        gueltig = i >= 0
        ii = np.clip(i, 0, None)
        return gueltig & (self.closes[ii] > a_ns)


def _fx_plan(start: pd.Timestamp, ende: pd.Timestamp) -> pd.DataFrame:
    tage = pd.date_range(start.normalize().tz_localize(None), ende.normalize().tz_localize(None), freq="D")
    tage = [d for d in tage if d.weekday() < 5 and not (d.month == 12 and d.day == 25) and not (d.month == 1 and d.day == 1)]
    opens, closes = [], []
    for d in tage:
        # Ein Devisen-Handelstag läuft von 17 Uhr New York am Vortag bis 17 Uhr New York.
        # Der Montag beginnt also am Sonntag um 17 Uhr New York (23 Uhr deutsche Zeit).
        schluss = pd.Timestamp(d.year, d.month, d.day, 17).tz_localize(NY)
        beginn = (pd.Timestamp(d.year, d.month, d.day, 17) - pd.Timedelta(days=1)).tz_localize(NY)
        opens.append(beginn.tz_convert("UTC"))
        closes.append(schluss.tz_convert("UTC"))
    plan = pd.DataFrame({"open": opens, "close": closes}, index=[d.date() for d in tage])
    plan["break_start"] = pd.NaT
    plan["break_end"] = pd.NaT
    return plan


@lru_cache(maxsize=64)
def _kalender_cache(code: str, tag: str) -> Handelskalender:
    heute = pd.Timestamp(tag, tz="UTC")
    return Handelskalender(code, heute - pd.Timedelta(days=3 * 365), heute + pd.Timedelta(days=60))


def kalender(code: str, bezug: pd.Timestamp | None = None) -> Handelskalender:
    bezug = bezug or jetzt()
    return _kalender_cache(code, bezug.strftime("%Y-%m-%d"))
