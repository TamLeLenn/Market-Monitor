"""Erkennt fehlerhafte Kurse, bevor sie Fehlalarme auslösen.

Regeln:
  1. Kurs fehlt, ist 0 oder negativ                -> Kerze wird verworfen.
  2. Open/High/Low unplausibel                      -> werden aus dem Schlusskurs ergänzt.
  3. Sprung größer als 'max_sprung' (je Markttyp):
       - geht der nächste Kurs wieder zurück (Ausreißer) -> Kerze wird verworfen,
       - bleibt der Kurs auf dem neuen Niveau             -> echter Sprung, wird übernommen,
       - es gibt noch keinen nächsten Kurs               -> "verdächtig": wird gespeichert,
         aber nicht für Alarme/Prognosen genutzt, bis der nächste Lauf ihn bestätigt.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class Pruefergebnis:
    sauber: pd.DataFrame
    verworfen: list[pd.Timestamp] = field(default_factory=list)
    notizen: list[str] = field(default_factory=list)

    @property
    def anzahl_verdaechtig(self) -> int:
        return int(self.sauber["verdaechtig"].sum()) if not self.sauber.empty else 0


def pruefe_kurse(neu: pd.DataFrame, vorher_schluss: float | None, max_sprung: float) -> Pruefergebnis:
    """Prüft neue Stundenkerzen.

    neu:            Kerzen (Index = Kerzenbeginn UTC), Spalten open/high/low/close/volume
    vorher_schluss: letzter gültiger Schlusskurs VOR der ersten neuen Kerze (oder None)
    max_sprung:     z. B. 0.20 für 20 %
    """
    erg = Pruefergebnis(sauber=pd.DataFrame(columns=list(neu.columns) + ["verdaechtig"]))
    if neu is None or neu.empty:
        return erg
    df = neu.sort_index().copy()

    # 1. fehlende / unmögliche Schlusskurse
    ungueltig = ~np.isfinite(df["close"].astype(float)) | (df["close"] <= 0)
    for t in df.index[ungueltig]:
        erg.verworfen.append(t)
        erg.notizen.append(f"{t:%d.%m. %H:%M} UTC: Kurs fehlt oder ist 0 – verworfen")
    df = df[~ungueltig]

    # 2. Open/High/Low reparieren
    for c in ("open", "high", "low"):
        schlecht = ~np.isfinite(df[c].astype(float)) | (df[c] <= 0)
        df.loc[schlecht, c] = df.loc[schlecht, "close"]
    for c in ("open", "high", "low"):  # unplausible Ausreißer innerhalb der Kerze
        weit = (df[c] / df["close"] - 1).abs() > max_sprung
        df.loc[weit, c] = df.loc[weit, "close"]
    df["high"] = df[["high", "open", "close"]].max(axis=1)
    df["low"] = df[["low", "open", "close"]].min(axis=1)

    # 3. Sprünge
    df["verdaechtig"] = 0
    closes = df["close"].to_numpy(dtype=float)
    behalten = np.ones(len(df), dtype=bool)
    ref = vorher_schluss
    for i in range(len(df)):
        if ref is None or not np.isfinite(ref) or ref <= 0:
            ref = closes[i]
            continue
        sprung = closes[i] / ref - 1
        if abs(sprung) <= max_sprung:
            ref = closes[i]
            continue
        t = df.index[i]
        if i + 1 < len(df):
            naechster = closes[i + 1] / ref - 1
            if abs(naechster) <= max_sprung / 2:
                behalten[i] = False
                erg.verworfen.append(t)
                erg.notizen.append(
                    f"{t:%d.%m. %H:%M} UTC: Ausreißer {sprung:+.1%} (Kurs kehrte zurück) – verworfen"
                )
            else:
                erg.notizen.append(f"{t:%d.%m. %H:%M} UTC: großer Sprung {sprung:+.1%} – durch Folgekurs bestätigt")
                ref = closes[i]
        else:
            df.iloc[i, df.columns.get_loc("verdaechtig")] = 1
            erg.notizen.append(
                f"{t:%d.%m. %H:%M} UTC: Sprung {sprung:+.1%} noch unbestätigt – vorerst ignoriert"
            )
    erg.sauber = df[behalten]
    return erg
