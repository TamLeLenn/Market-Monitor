"""Modell B – LightGBM (Entscheidungsbäume) auf den Merkmalen aus merkmale.py.

Vorhergesagt wird die normierte Änderung der nächsten Stunde. Die Einstellungen
sind bewusst vorsichtig (wenige Blätter, viele Daten je Blatt, kleine
Lernrate), weil Kursdaten sehr verrauscht sind und ein Modell sonst nur
Zufallsmuster auswendig lernt.
"""
from __future__ import annotations

import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd

PARAMETER = {
    "objective": "huber",
    "alpha": 1.5,
    "learning_rate": 0.03,
    "num_leaves": 15,
    "min_data_in_leaf": 100,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 10.0,
    "verbose": -1,
    "seed": 7,
    "deterministic": True,
    "force_row_wise": True,
}
RUNDEN = 300
MIN_ZEILEN = 500


def trainiere(X: pd.DataFrame, y: pd.Series, runden: int = RUNDEN) -> lgb.Booster | None:
    ok = y.notna()
    if ok.sum() < MIN_ZEILEN:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        daten = lgb.Dataset(X[ok].to_numpy(dtype=np.float32), label=y[ok].to_numpy(dtype=np.float32),
                            feature_name=list(X.columns), free_raw_data=True)
        return lgb.train(PARAMETER, daten, num_boost_round=runden)


def vorhersage(modell: lgb.Booster | None, X: pd.DataFrame) -> np.ndarray:
    if modell is None or len(X) == 0:
        return np.full(len(X), np.nan)
    return modell.predict(X[modell.feature_name()].to_numpy(dtype=np.float32))


def beitraege(modell: lgb.Booster, X: pd.DataFrame) -> pd.Series:
    """Wie stark hat jedes Merkmal die (eine) Vorhersage verschoben? (SHAP-Werte)"""
    werte = modell.predict(X[modell.feature_name()].to_numpy(dtype=np.float32), pred_contrib=True)[0]
    return pd.Series(werte[:-1], index=modell.feature_name())


def als_text(modell: lgb.Booster) -> str:
    return modell.model_to_string()


def aus_text(text: str) -> lgb.Booster:
    return lgb.Booster(model_str=text)
