"""Tests der Alarm-Regeln a–e und der Bremse."""
import numpy as np
import pandas as pd
import pytest

from markt_monitor.alarme.drossel import darf_senden
from markt_monitor.alarme.regeln import (
    Entkopplungsmodell,
    regel_a,
    regel_b,
    regel_c,
    regel_d,
    regel_e,
    schaetze_entkopplungsmodell,
    tagesstufe,
)


# --- a ---------------------------------------------------------------------
@pytest.mark.parametrize("wert, erwartet", [(-0.024, True), (0.02, True), (0.0199, False), (None, False), (float("nan"), False)])
def test_regel_a_schwelle(wert, erwartet):
    assert (regel_a(wert, 2.0) is not None) is erwartet


def test_regel_a_text_mit_minuszeichen():
    t = regel_a(-0.024, 2.0)
    assert "−2,4 %" in t.beschreibung and t.regel == "a"


# --- b ---------------------------------------------------------------------
def test_tagesstufen():
    assert tagesstufe(0.019, 2, 1) is None
    assert tagesstufe(0.023, 2, 1) == 2
    assert tagesstufe(-0.030, 2, 1) == 3
    assert tagesstufe(0.0499, 2, 1) == 4
    assert tagesstufe(0.052, 5, 1) == 5  # Bitcoin-Schwelle 5 %


def test_regel_b_einmal_pro_tag_dann_jedes_volle_prozent():
    erster = regel_b(0.023, 2, 1, None)
    assert erster is not None and erster.zusatz["stufe"] == 2
    assert regel_b(0.028, 2, 1, 2) is None          # gleiche Stufe: kein neuer Alarm
    zweiter = regel_b(0.031, 2, 1, 2)
    assert zweiter is not None and zweiter.zusatz["stufe"] == 3
    assert regel_b(0.039, 2, 1, 3) is None
    assert regel_b(0.041, 2, 1, 3).zusatz["stufe"] == 4


def test_regel_b_richtung_wird_gemerkt():
    t = regel_b(-0.025, 2, 1, None)
    assert t.zusatz["richtung"] == -1


# --- c ---------------------------------------------------------------------
def test_regel_c_ueberraschung():
    assert regel_c(0.011, 0.0025, 4.0) is not None    # 4,4-fach
    assert regel_c(-0.009, 0.0025, 4.0) is None       # 3,6-fach
    assert regel_c(0.011, None, 4.0) is None
    assert regel_c(0.011, 0.0, 4.0) is None


# --- d ---------------------------------------------------------------------
def test_entkopplungsmodell_schaetzung():
    rng = np.random.default_rng(3)
    x = rng.normal(0, 0.003, (500, 2))
    y = 0.8 * x[:, 0] - 0.3 * x[:, 1] + rng.normal(0, 0.001, 500)
    m = schaetze_entkopplungsmodell(y, x, ["a", "b"])
    assert m.beta[0] == pytest.approx(0.8, abs=0.05)
    assert m.beta[1] == pytest.approx(-0.3, abs=0.05)
    assert m.r2 > 0.8
    assert m.rest_sigma == pytest.approx(0.001, rel=0.15)


def test_entkopplungsmodell_zu_wenig_daten():
    assert schaetze_entkopplungsmodell(np.zeros(10), np.zeros((10, 1)), ["a"]) is None


def test_regel_d_entgegen_dem_partner():
    modell = Entkopplungsmodell(["sp500"], np.array([1.0]), r2=0.5, rest_sigma=0.001, n=500)
    # S&P fällt 1 %, erwartet wäre also −1 % – tatsächlich +0,5 % => 15-fache Abweichung
    t = regel_d(0.005, {"sp500": -0.01}, modell, 3.0, 0.1, {"sp500": "S&P 500"})
    assert t is not None and "S&P 500" in t.beschreibung
    assert t.zusatz["erwartet"] == pytest.approx(-0.01)


def test_regel_d_nicht_ohne_aktiven_partner_oder_bei_schwachem_zusammenhang():
    modell = Entkopplungsmodell(["sp500"], np.array([1.0]), r2=0.5, rest_sigma=0.001, n=500)
    assert regel_d(0.005, {"sp500": None}, modell, 3.0, 0.1) is None
    schwach = Entkopplungsmodell(["sp500"], np.array([1.0]), r2=0.05, rest_sigma=0.001, n=500)
    assert regel_d(0.005, {"sp500": -0.01}, schwach, 3.0, 0.1) is None
    # passt zum Partner => kein Alarm
    assert regel_d(-0.0095, {"sp500": -0.01}, modell, 3.0, 0.1) is None


# --- e ---------------------------------------------------------------------
def test_regel_e_eroeffnungsluecke():
    assert regel_e(0.016, 15.5, 1.5, 6) is not None
    assert regel_e(-0.016, 15.5, 1.5, 6).beschreibung.startswith("Eröffnung −1,6 % unter")
    assert regel_e(0.014, 15.5, 1.5, 6) is None     # zu klein
    assert regel_e(0.020, 1.0, 1.5, 6) is None      # nur kurze Pause (z. B. Terminbörse)
    assert regel_e(None, 15.5, 1.5, 6) is None


# --- Bremse ------------------------------------------------------------------
def test_bremse():
    jetzt = pd.Timestamp("2026-12-16 12:07", tz="UTC")
    assert darf_senden(None, jetzt, 0.02, 3, 1.0)[0]
    vorher = (jetzt - pd.Timedelta(hours=1), 0.021)
    assert not darf_senden(vorher, jetzt, 0.026, 3, 1.0)[0]          # nur +0,5 Prozentpunkte
    assert darf_senden(vorher, jetzt, 0.031, 3, 1.0)[0]              # +1,0 Prozentpunkte
    alt = (jetzt - pd.Timedelta(hours=3), 0.021)
    assert darf_senden(alt, jetzt, 0.021, 3, 1.0)[0]                 # Sperrzeit vorbei
