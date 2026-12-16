"""Kursabruf von Yahoo Finance (über yfinance, mit Ersatzweg).

Ablauf pro Markt: bis zu 1 + N Versuche (N = 'wiederholungen' aus config.yaml).
In jedem Versuch zuerst yfinance, bei Fehlern der direkte Abruf der
Yahoo-Chart-Schnittstelle. Scheitert alles, wird ein Fehler gemeldet –
der Lauf geht mit den anderen Märkten weiter.
"""
from __future__ import annotations

import logging
import time
from typing import Callable
from urllib.parse import quote

import pandas as pd
import requests

log = logging.getLogger(__name__)

SPALTEN = ["open", "high", "low", "close", "volume"]


class AbrufFehler(Exception):
    pass


def _normiere(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=SPALTEN)
    df = df.rename(columns=str.lower)
    df = df[[c for c in SPALTEN if c in df.columns]].copy()
    for c in SPALTEN:
        if c not in df:
            df[c] = float("nan")
    idx = pd.DatetimeIndex(df.index)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    df.index = idx.as_unit("s")
    df.index.name = "zeit"
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df.astype(float)


def _mit_yfinance(ticker: str, tage: int | None, start: pd.Timestamp | None) -> pd.DataFrame:
    import yfinance as yf

    t = yf.Ticker(ticker)
    if start is not None:
        df = t.history(start=start.to_pydatetime(), interval="1h", auto_adjust=False, actions=False, raise_errors=True)
    else:
        df = t.history(period=f"{tage}d", interval="1h", auto_adjust=False, actions=False, raise_errors=True)
    return _normiere(df)


def _direkt(ticker: str, tage: int | None, start: pd.Timestamp | None) -> pd.DataFrame:
    """Ersatzweg: Yahoo-Chart-Schnittstelle direkt abfragen."""
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{quote(ticker)}"
    params = {"interval": "1h", "includePrePost": "false"}
    if start is not None:
        params["period1"] = str(int(start.timestamp()))
        params["period2"] = str(int(time.time()) + 3600)
    else:
        params["range"] = f"{tage}d"
    r = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    daten = r.json()["chart"]
    if daten.get("error"):
        raise AbrufFehler(str(daten["error"]))
    res = daten["result"][0]
    if "timestamp" not in res:
        return pd.DataFrame(columns=SPALTEN)
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({c: q.get(c) for c in SPALTEN}, index=pd.to_datetime(res["timestamp"], unit="s", utc=True))
    return _normiere(df)


def _direkt_zeitraum(ticker: str, tage: int | None, start: pd.Timestamp | None) -> pd.DataFrame:
    """Wie _direkt, aber immer mit festem Zeitraum statt "letzte N Tage".

    Nötig bei jüngeren Börsengängen (z. B. GE Vernova): Dort lehnt Yahoo die Abfrage
    "letzte 730 Tage" ab, weil sie vor dem ersten Handelstag beginnen würde.
    """
    if start is None:
        start = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=max(int(tage or 730) - 1, 1))
    return _direkt(ticker, None, start)


def lade_kurse(
    ticker: str,
    tage: int | None = 730,
    start: pd.Timestamp | None = None,
    wiederholungen: int = 3,
    wartezeiten: list[float] | None = None,
    schlafen: Callable[[float], None] = time.sleep,
    quellen: list[Callable] | None = None,
) -> pd.DataFrame:
    """Lädt Stundenkerzen. Gibt einen DataFrame (Index UTC) zurück oder wirft AbrufFehler."""
    wartezeiten = wartezeiten or [5, 15, 45]
    quellen = quellen or [_mit_yfinance, _direkt, _direkt_zeitraum]
    fehler: list[str] = []
    for versuch in range(wiederholungen + 1):
        for quelle in quellen:
            try:
                df = quelle(ticker, tage, start)
                df = df.dropna(subset=["close"])
                if df.empty:
                    raise AbrufFehler("keine Kurse erhalten")
                return df
            except Exception as e:  # bewusst breit: jede Störung soll nur diesen Markt treffen
                fehler.append(f"Versuch {versuch + 1} ({getattr(quelle, '__name__', 'quelle')}): {e}")
                log.warning("Abruf %s fehlgeschlagen: %s", ticker, e)
        if versuch < wiederholungen:
            schlafen(wartezeiten[min(versuch, len(wartezeiten) - 1)])
    raise AbrufFehler(f"{ticker}: alle Versuche fehlgeschlagen – " + " | ".join(fehler[-2:]))
