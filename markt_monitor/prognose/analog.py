"""Modell A – "Analog-Suche": Wann sah es schon einmal so aus, und was kam danach?

Für die Zeit H wird das Muster der letzten Stunden (alle Märkte, normiert)
mit allen früheren Mustern verglichen. Die 20 ähnlichsten Situationen liefern
die Erwartung: Durchschnitt dessen, was in der Stunde danach passierte.

Kein Blick in die Zukunft: Eine frühere Situation H' darf nur verwendet werden,
wenn ihr Ergebnis (H' -> H'+1) zur Zeit H schon bekannt war. Zusätzlich werden
die letzten 24 Stunden ausgeschlossen, weil sich überlappende Muster trivial
ähnlich sind.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .merkmale import Grundlagen, muster, ziel_normiert

SPERRE_STUNDEN = 24


@dataclass
class AnalogTabelle:
    zeiten: pd.DatetimeIndex
    muster: np.ndarray          # (n, d)
    y: np.ndarray               # normiertes Ergebnis H -> H+1 (NaN = unbekannt/ungültig)
    ist: np.ndarray             # tatsächliche log-Rendite H -> H+1
    bibliothek: np.ndarray      # Indizes mit gültigem Ergebnis


def analog_tabelle(g: Grundlagen, m: str, laenge: int) -> AnalogTabelle:
    p = muster(g, m, laenge, gewicht_eigen=2.0)
    y = ziel_normiert(g, m).to_numpy(dtype=float)
    ist = g.raster.ziel()[m].to_numpy(dtype=float)
    start = g.raster.zeiten.get_indexer([g.start_fuer(m)])[0] + laenge
    gueltig = np.isfinite(y)
    gueltig[:max(start, 0)] = False
    return AnalogTabelle(g.raster.zeiten, p, y, ist, np.flatnonzero(gueltig))


def analog_vorhersage(t: AnalogTabelle, abfragen: np.ndarray, k: int = 20, block: int = 512):
    """Für jede Abfrage (Index ins Raster): Erwartung (normiert), Anzahl hoch/runter, Nachbar-Indizes.

    Rückgabe: (erwartung, hoch, runter, nachbarn[n, k] nach Ähnlichkeit sortiert, -1 = keiner)
    """
    abfragen = np.asarray(abfragen, dtype=int)
    n = len(abfragen)
    erw = np.full(n, np.nan)
    hoch = np.zeros(n, dtype=int)
    runter = np.zeros(n, dtype=int)
    nachbarn = np.full((n, k), -1, dtype=int)
    bib = t.bibliothek
    if len(bib) == 0 or n == 0:
        return erw, hoch, runter, nachbarn
    L = t.muster[bib]
    LL = (L.astype(np.float64) ** 2).sum(axis=1)
    yb = t.y[bib]
    for a in range(0, n, block):
        idx = abfragen[a:a + block]
        Q = t.muster[idx].astype(np.float64)
        d = (Q ** 2).sum(axis=1)[:, None] + LL[None, :] - 2.0 * Q @ L.T.astype(np.float64)
        erlaubt = bib[None, :] <= (idx[:, None] - SPERRE_STUNDEN)
        d = np.where(erlaubt, d, np.inf)
        anzahl = erlaubt.sum(axis=1)
        kk = min(k, d.shape[1])
        teil = np.argpartition(d, kk - 1, axis=1)[:, :kk]
        dteil = np.take_along_axis(d, teil, axis=1)
        ordnung = np.argsort(dteil, axis=1)
        teil = np.take_along_axis(teil, ordnung, axis=1)
        for z in range(len(idx)):
            if anzahl[z] < k:
                continue
            sel = teil[z]
            werte = yb[sel]
            erw[a + z] = float(np.mean(werte))
            hoch[a + z] = int((werte > 0).sum())
            runter[a + z] = int((werte < 0).sum())
            nachbarn[a + z, :kk] = bib[sel]
    return erw, hoch, runter, nachbarn
