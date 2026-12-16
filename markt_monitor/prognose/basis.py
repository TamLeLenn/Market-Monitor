"""Die zwei einfachen Vergleichsmodelle ("Basislinien").

Basis 1 – "Kurs bleibt gleich": erwartete Änderung 0. Die 80-%-Spanne ist
          ±1,28 × übliche Stundenschwankung (Normalverteilung).
Basis 2 – "Trend setzt sich fort": erwartete Änderung = Durchschnitt der
          letzten 6 Stundenänderungen dieses Marktes.

Ein Modell ist nur dann etwas wert, wenn es diese beiden schlägt.
"""
from __future__ import annotations

import pandas as pd

from .merkmale import Grundlagen

Z80 = 1.2816  # 80 % einer Normalverteilung liegen innerhalb ±1,2816 Standardabweichungen


def basis_trend(g: Grundlagen, m: str, stunden: int = 6) -> pd.Series:
    """Erwartete log-Rendite H -> H+1 nach "Trend setzt sich fort" (für jede Rasterzeit H)."""
    r = g.raster.rendite[m].where(~g.raster.erste_stunde[m]).dropna()
    mittel = r.rolling(stunden, min_periods=3).mean()
    return mittel.reindex(g.raster.zeiten).ffill()
