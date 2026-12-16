"""Gesamtprognose (Ensemble) aus Modell A, Modell B und dem Trend.

Gewichte: so gewählt, dass die Prognosen der VERGANGENHEIT (nur echte
Vorhersagen aus dem Backtest, nie Trainingsdaten) möglichst genau gewesen
wären – nicht-negative Kleinstquadrate. Bringt ein Modell nichts, bekommt es
Gewicht 0. Bringt keines etwas, bleibt nur "Kurs bleibt gleich" übrig.

Spanne (80 %): aus den tatsächlichen früheren Fehlern ("konform"): 10 % der
früheren Fehler lagen darunter, 10 % darüber.

Sicherheit: Wie oft lag die Richtung in früheren Fällen mit ähnlich starkem
Signal richtig? Bei "seitwärts": Wie oft blieb die Bewegung innerhalb der
üblichen Stundenschwankung?
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import nnls

from .basis import Z80

KOMPONENTEN = ["analog", "gbm", "trend"]
STUFEN = [0.25, 0.5, 1.0]          # Signalstärke in üblichen Schwankungen
VORWISSEN = 20                     # "virtuelle" Fälle, die die Sicherheit Richtung 50 % ziehen
MIN_FAELLE = 300


@dataclass
class EnsembleParameter:
    gewichte: dict = field(default_factory=lambda: {"analog": 0.0, "gbm": 0.0, "trend": 0.0})
    q_unten: float = -Z80
    q_oben: float = Z80
    seitwaerts: float = 0.25
    treffer: list = field(default_factory=lambda: [0.5, 0.5, 0.5])   # je Stufe
    faelle: list = field(default_factory=lambda: [0, 0, 0])
    ruhig: float = 0.68            # Anteil |Änderung| < übliche Schwankung bei "seitwärts"
    n: int = 0
    fehler: dict = field(default_factory=dict)   # mittlerer quadratischer Fehler je Komponente (normiert)

    def als_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def aus_json(cls, text: str) -> "EnsembleParameter":
        return cls(**json.loads(text))


def kombiniere(p: EnsembleParameter, analog, gbm, trend) -> np.ndarray:
    """Normierte Gesamterwartung. Fehlende Komponenten zählen als 0."""
    a = np.nan_to_num(np.asarray(analog, dtype=float))
    b = np.nan_to_num(np.asarray(gbm, dtype=float))
    c = np.nan_to_num(np.asarray(trend, dtype=float))
    w = p.gewichte
    return w["analog"] * a + w["gbm"] * b + w["trend"] * c


def richtung(s, schwelle: float = 0.25) -> np.ndarray:
    s = np.asarray(s, dtype=float)
    return np.where(s >= schwelle, "steigt", np.where(s <= -schwelle, "fällt", "seitwärts"))


def stufe(betrag: np.ndarray) -> np.ndarray:
    return np.clip(np.searchsorted(STUFEN, betrag, side="right") - 1, 0, len(STUFEN) - 1)


def sicherheit(p: EnsembleParameter, s) -> np.ndarray:
    s = np.asarray(s, dtype=float)
    betrag = np.abs(s)
    werte = np.asarray(p.treffer, dtype=float)[stufe(betrag)]
    return np.where(betrag >= p.seitwaerts, werte, p.ruhig)


def schaetze(oos: pd.DataFrame, spanne: float = 0.80, seitwaerts: float = 0.25) -> EnsembleParameter:
    """oos: Spalten y (normiertes Ergebnis) und die normierten Vorhersagen analog, gbm, trend."""
    d = oos.dropna(subset=["y"])
    p = EnsembleParameter(seitwaerts=seitwaerts)
    if len(d) < MIN_FAELLE:
        return p
    A = np.column_stack([np.nan_to_num(d[k].to_numpy(dtype=float)) for k in KOMPONENTEN])
    y = d["y"].to_numpy(dtype=float)
    w, _ = nnls(A, y)
    if w.sum() > 1.5:                       # Sicherheitsgrenze gegen Überanpassung
        w = w * 1.5 / w.sum()
    p.gewichte = {k: float(x) for k, x in zip(KOMPONENTEN, w)}
    p.fehler = {k: float(np.mean((y - A[:, i]) ** 2)) for i, k in enumerate(KOMPONENTEN)}
    p.fehler["basis1"] = float(np.mean(y ** 2))
    s = A @ w
    p.fehler["ensemble"] = float(np.mean((y - s) ** 2))
    rest = y - s
    alpha = (1.0 - spanne) / 2.0
    p.q_unten = float(np.quantile(rest, alpha))
    p.q_oben = float(np.quantile(rest, 1.0 - alpha))
    # Sicherheit je Signalstufe
    betrag = np.abs(s)
    st = stufe(betrag)
    richtig = np.sign(y) == np.sign(s)
    treffer, faelle = [], []
    for i in range(len(STUFEN)):
        auswahl = (betrag >= seitwaerts) & (st == i)
        n = int(auswahl.sum())
        h = int(richtig[auswahl].sum())
        treffer.append(float((h + 0.5 * VORWISSEN) / (n + VORWISSEN)))
        faelle.append(n)
    p.treffer, p.faelle = treffer, faelle
    ruhe = betrag < seitwaerts
    n = int(ruhe.sum())
    p.ruhig = float(((np.abs(y[ruhe]) < 1.0).sum() + 0.68 * VORWISSEN) / (n + VORWISSEN))
    p.n = int(len(d))
    return p
