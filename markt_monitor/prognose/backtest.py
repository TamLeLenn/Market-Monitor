"""Ehrlicher Rückblick-Test ("Walk-forward-Backtest").

So, als hätte das Programm das letzte Jahr über schon live gearbeitet:
- Jede Woche (Montag 00:00 UTC) wird Modell B neu trainiert – NUR mit Daten,
  deren Ergebnis zu diesem Zeitpunkt bekannt war ("wachsendes Fenster").
- Damit werden die Stunden der folgenden Woche vorhergesagt.
- Modell A sucht für jede Stunde nur in Situationen, deren Ausgang schon feststand.
- Die Ensemble-Gewichte, die Spanne und die Sicherheit stammen nur aus
  früheren Vorhersagen (aus den Wochen davor).
- Wie live gilt: Eine Prognose gibt es erst, wenn mindestens 300 frühere
  Vorhersagen geprüft werden konnten (wichtig bei jungen Börsengängen).
Nichts aus der Zukunft fließt ein – auch keine Normierung und keine Auswahl.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..config import Konfiguration
from ..raster import Raster
from . import gbm
from .analog import AnalogTabelle, analog_tabelle, analog_vorhersage
from .basis import Z80, basis_trend
from .ensemble import MIN_FAELLE, EnsembleParameter, kombiniere, richtung, schaetze, sicherheit
from .merkmale import Grundlagen, grundlagen, merkmale, ziel_normiert

log = logging.getLogger(__name__)

AUFWAERMEN = pd.Timedelta(days=30)
VORLAUF_WOCHEN = 16      # zusätzliche Wochen vor dem Testjahr, damit das Ensemble Erfahrung hat
FENSTER_WOCHEN = 52      # Ensemble lernt aus den Vorhersagen der letzten 52 Wochen


@dataclass
class MarktDaten:
    markt: str
    X: pd.DataFrame
    y: pd.Series            # normiertes Ergebnis H -> H+1
    ist: pd.Series          # tatsächliche log-Rendite H -> H+1
    vol: pd.Series
    trend: pd.Series        # Basis 2 (log-Rendite)
    gueltig: np.ndarray     # Zeile darf für Training/Test genutzt werden
    tabelle: AnalogTabelle


def vorbereiten(g: Grundlagen, m: str, laenge: int) -> MarktDaten:
    X = merkmale(g, m)
    y = ziel_normiert(g, m)
    ist = g.raster.ziel()[m]
    vol = g.vol_ziel[m]
    trend = basis_trend(g, m)
    gueltig = (y.notna() & vol.notna() & (g.raster.zeiten >= g.start_fuer(m) + AUFWAERMEN)).to_numpy()
    return MarktDaten(m, X, y, ist, vol, trend, gueltig, analog_tabelle(g, m, laenge))


def wochengrenzen(von: pd.Timestamp, bis: pd.Timestamp) -> pd.DatetimeIndex:
    erster = (von.normalize() - pd.Timedelta(days=von.weekday()))
    return pd.date_range(erster, bis + pd.Timedelta(days=7), freq="7D", tz="UTC")


def walk_forward(cfg: Konfiguration, raster: Raster, tage: int | None = None,
                 maerkte: list[str] | None = None) -> tuple[pd.DataFrame, dict[str, EnsembleParameter], dict]:
    """Rückgabe: (Backtest-Zeilen, Ensemble-Parameter je Markt für den Live-Betrieb, Infos)."""
    pc = cfg.prognose
    tage = int(tage or pc["backtest_tage"])
    laenge = int(pc["musterlaenge_stunden"])
    k = int(pc["nachbarn"])
    schwelle = float(pc["seitwaerts_anteil"])
    spanne = float(pc["spanne"])
    g = grundlagen(raster)
    ende = raster.zeiten[-1]
    test_start = ende - pd.Timedelta(days=tage)
    grenzen = wochengrenzen(test_start - pd.Timedelta(weeks=VORLAUF_WOCHEN), ende)
    zeilen, parameter, infos = [], {}, {}
    for m in (maerkte or raster.maerkte):
        t0 = time.time()
        d = vorbereiten(g, m, laenge)
        zeiten = raster.zeiten
        oos = pd.DataFrame(index=zeiten, columns=["y", "analog", "gbm", "trend", "woche"], dtype=float)
        test_idx_alle = []
        for i in range(len(grenzen) - 1):
            a, b = grenzen[i], grenzen[i + 1]
            test = d.gueltig & (zeiten >= a) & (zeiten < b)
            if not test.any():
                continue
            train = d.gueltig & (zeiten < a)     # Ergebnis von H ist bei H+1 <= a bekannt
            modell = gbm.trainiere(d.X[train], d.y[train])
            idx = np.flatnonzero(test)
            oos.iloc[idx, oos.columns.get_loc("gbm")] = gbm.vorhersage(modell, d.X.iloc[idx])
            oos.iloc[idx, oos.columns.get_loc("woche")] = i
            test_idx_alle.append(idx)
        if not test_idx_alle:
            parameter[m] = EnsembleParameter(seitwaerts=schwelle)   # zu wenig Daten: noch keine Prognose
            infos[m] = {"sekunden": round(time.time() - t0, 1), "vorhersagen": 0}
            continue
        idx = np.concatenate(test_idx_alle)
        erw, hoch, runter, _ = analog_vorhersage(d.tabelle, idx, k=k)
        oos.iloc[idx, oos.columns.get_loc("analog")] = erw
        oos["y"] = d.y
        oos["trend"] = d.trend / d.vol
        oos = oos.iloc[idx].copy()
        # Ensemble je Woche – nur aus früheren Vorhersagen
        ergebnis = []
        for i in sorted(oos["woche"].dropna().unique()):
            a = grenzen[int(i)]
            if a < test_start - pd.Timedelta(days=7):
                continue
            frueher = oos[(oos.index < a) & (oos.index >= a - pd.Timedelta(weeks=FENSTER_WOCHEN))]
            p = schaetze(frueher, spanne, schwelle)
            if p.n < MIN_FAELLE:
                continue                   # wie live: zu wenig geprüfte Vorhersagen -> keine Prognose
            w = oos[oos["woche"] == i]
            s = kombiniere(p, w["analog"], w["gbm"], w["trend"])
            ergebnis.append(pd.DataFrame({
                "s": s, "q_u": p.q_unten, "q_o": p.q_oben, "sicherheit": sicherheit(p, s),
            }, index=w.index))
        # Parameter für den Live-Betrieb: aus den Vorhersagen der letzten 52 Wochen
        letzte = oos[oos.index >= ende - pd.Timedelta(weeks=FENSTER_WOCHEN)]
        parameter[m] = schaetze(letzte, spanne, schwelle)
        infos[m] = {"sekunden": round(time.time() - t0, 1), "vorhersagen": 0}
        if not ergebnis:
            continue
        e = pd.concat(ergebnis)
        e = e[e.index >= test_start]
        w = oos.loc[e.index]
        v = d.vol.loc[e.index]
        zeilen.append(pd.DataFrame({
            "zeit": e.index, "markt": m, "vol": v.to_numpy(),
            "e_ensemble": (e["s"] * v).to_numpy(),
            "e_analog": (w["analog"] * v).to_numpy(),
            "e_gbm": (w["gbm"] * v).to_numpy(),
            "e_basis1": 0.0,
            "e_basis2": d.trend.loc[e.index].to_numpy(),
            "unten": ((e["s"] + e["q_u"]) * v).to_numpy(),
            "oben": ((e["s"] + e["q_o"]) * v).to_numpy(),
            "unten_b1": (-Z80 * v).to_numpy(),
            "oben_b1": (Z80 * v).to_numpy(),
            "richtung": richtung(e["s"].to_numpy(), schwelle),
            "sicherheit": e["sicherheit"].to_numpy(),
            "ist": d.ist.loc[e.index].to_numpy(),
        }))
        infos[m]["vorhersagen"] = int(len(e))
        log.info("Backtest %s: %d Vorhersagen in %.1f s", m, len(e), time.time() - t0)
    bt = pd.concat(zeilen, ignore_index=True) if zeilen else pd.DataFrame()
    return bt, parameter, infos


def trainiere_endgueltig(cfg: Konfiguration, raster: Raster, maerkte: list[str] | None = None) -> dict:
    """Modell B je Markt mit ALLEN bekannten Daten – für die Live-Prognosen."""
    g = grundlagen(raster)
    laenge = int(cfg.prognose["musterlaenge_stunden"])
    modelle = {}
    for m in (maerkte or raster.maerkte):
        d = vorbereiten(g, m, laenge)
        modell = gbm.trainiere(d.X[d.gueltig], d.y[d.gueltig])
        if modell is not None:
            modelle[m] = modell
    return modelle
