"""Tests für Prognose, Backtest, Auswertung und Musterdepot.

Wichtigster Test: Es darf nichts aus der Zukunft in eine Prognose einfließen.
Dazu werden alle Kurse NACH einem Stichtag verändert – alles, was bis zum
Stichtag berechnet wurde, muss exakt gleich bleiben.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from conftest import werktage, xetra_kerzen
from markt_monitor.daten.speicher import ts
from markt_monitor.prognose import backtest as bt_modul
from markt_monitor.prognose import gbm
from markt_monitor.prognose.analog import SPERRE_STUNDEN, analog_tabelle, analog_vorhersage
from markt_monitor.prognose.auswertung import kennzahlen, werte_live_aus
from markt_monitor.prognose.ensemble import richtung, schaetze, sicherheit
from markt_monitor.prognose.merkmale import grundlagen, merkmale
from markt_monitor.prognose.musterdepot import handel
from markt_monitor.raster import baue_raster, frischer


# ---------------------------------------------------------------- künstliche Märkte

def krypto_kerzen(tage: int, seed: int = 3, start: str = "2026-01-01", vol: float = 0.004) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=tage * 24, freq="h", tz="UTC")
    p = 40000 * np.exp(np.cumsum(rng.normal(0, vol, len(idx))))
    o = np.r_[p[0], p[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, p), "low": np.minimum(o, p), "close": p,
                         "volume": 1.0, "verdaechtig": 0}, index=idx)


def us_kerzen(tage: list[str], seed: int = 5) -> pd.DataFrame:
    """Wie der S&P 500: Kerzen beginnen um :30 (14:30–20:30 UTC im Winter)."""
    rng = np.random.default_rng(seed)
    zeilen, idx, p = [], [], 5000.0
    for tag in tage:
        for h in range(7):
            o = p
            p = p * (1 + rng.normal(0, 0.002))
            zeilen.append({"open": o, "high": max(o, p), "low": min(o, p), "close": p, "volume": 1.0, "verdaechtig": 0})
            idx.append(pd.Timestamp(f"{tag} {14 + h:02d}:30", tz="UTC"))
    return pd.DataFrame(zeilen, index=pd.DatetimeIndex(idx))


KALENDER = {"bitcoin": "24/7", "dax": "XETR"}


def raster_aus(kurse: dict, bis: pd.Timestamp):
    return baue_raster(kurse, {m: KALENDER.get(m, "XNYS") for m in kurse}, bis)


def veraendere_ab(df: pd.DataFrame, stichtag: pd.Timestamp, faktor: float = 1.07, seed: int = 99) -> pd.DataFrame:
    """Alle Kurse ab dem Stichtag zufällig verändern."""
    d = df.copy()
    rng = np.random.default_rng(seed)
    ab = d.index >= stichtag
    zufall = np.exp(np.cumsum(rng.normal(0, 0.01, ab.sum()))) * faktor
    for s in ("open", "high", "low", "close"):
        d.loc[ab, s] = d.loc[ab, s].to_numpy() * zufall
    return d


@pytest.fixture(scope="module")
def daten():
    btc = krypto_kerzen(200)
    dax = xetra_kerzen(werktage("2026-01-02", "2026-07-15"), seed=11)
    bis = pd.Timestamp("2026-07-19 00:00", tz="UTC")
    return {"bitcoin": btc, "dax": dax}, bis


# ---------------------------------------------------------------- kein Blick in die Zukunft

def test_merkmale_aendern_sich_nicht_durch_zukuenftige_kurse(daten):
    kurse, bis = daten
    stichtag = pd.Timestamp("2026-05-04 12:00", tz="UTC")
    g1 = grundlagen(raster_aus(kurse, bis))
    veraendert = {m: veraendere_ab(df, stichtag) for m, df in kurse.items()}
    g2 = grundlagen(raster_aus(veraendert, bis))
    # Bis zur Rasterzeit H ist eine Kerze bekannt, wenn Beginn + 1 Std. <= H.
    # Die erste veränderte Kerze beginnt am Stichtag -> bekannt ab Stichtag + 1 Std.
    bis_h = stichtag
    for m in ("bitcoin", "dax"):
        a = merkmale(g1, m).loc[:bis_h]
        b = merkmale(g2, m).loc[:bis_h]
        pd.testing.assert_frame_equal(a, b)
        pd.testing.assert_series_equal(g1.vol_ziel[m].loc[:bis_h], g2.vol_ziel[m].loc[:bis_h])
        # ... und danach ändert sich tatsächlich etwas (sonst wäre der Test wertlos)
        assert not merkmale(g1, m).loc[bis_h + pd.Timedelta(hours=1):].equals(merkmale(g2, m).loc[bis_h + pd.Timedelta(hours=1):])


def test_analog_nutzt_nur_bekannte_vergangenheit(daten):
    kurse, bis = daten
    g = grundlagen(raster_aus(kurse, bis))
    tab = analog_tabelle(g, "bitcoin", 8)
    abfragen = np.array([len(g.raster.zeiten) - 500, len(g.raster.zeiten) - 2])
    _, hoch, runter, nachbarn = analog_vorhersage(tab, abfragen, k=20)
    for j, n in zip(abfragen, nachbarn):
        gueltig = n[n >= 0]
        assert len(gueltig) == 20
        # Ergebnis H'+1 muss zur Zeit H bekannt sein; zusätzlich 24 Std. Abstand
        assert (gueltig <= j - SPERRE_STUNDEN).all()
    assert (hoch + runter <= 20).all()


def test_backtest_ergebnisse_bis_stichtag_unveraendert(daten, cfg, monkeypatch):
    """Ganzer Walk-forward-Backtest: Kurse nach dem Stichtag verändern -> frühere Prognosen identisch."""
    original = gbm.trainiere
    monkeypatch.setattr(gbm, "trainiere", lambda X, y: original(X, y, runden=40))
    kurse, bis = daten
    stichtag = pd.Timestamp("2026-07-01 00:00", tz="UTC")
    a, _, _ = bt_modul.walk_forward(cfg, raster_aus(kurse, bis), tage=35)
    veraendert = {m: veraendere_ab(df, stichtag) for m, df in kurse.items()}
    b, _, _ = bt_modul.walk_forward(cfg, raster_aus(veraendert, bis), tage=35)
    assert len(a) > 300 and len(a) == len(b)
    # Prognose zur Zeit H nutzt Kurse bis H; das Ergebnis (ist) gehört zu H+1.
    vorher_a = a[a["zeit"] < stichtag].reset_index(drop=True)
    vorher_b = b[b["zeit"] < stichtag].reset_index(drop=True)
    assert len(vorher_a) > 100
    spalten = ["e_ensemble", "e_analog", "e_gbm", "e_basis2", "unten", "oben", "sicherheit", "vol"]
    pd.testing.assert_frame_equal(vorher_a[spalten], vorher_b[spalten])
    nachher = a["zeit"] >= stichtag + pd.Timedelta(days=1)
    assert not np.allclose(a.loc[nachher, "e_basis2"], b.loc[nachher, "e_basis2"])


def test_fruehere_kurse_anderer_maerkte_werden_zurueckgesetzt():
    """S&P-Kerzen enden um :30. Der DAX-Kurs von :00 ist 30 Min. jünger und darf
    für die S&P-Prognose nur um eine Stunde versetzt verwendet werden."""
    tage = werktage("2026-03-02", "2026-04-30")
    kurse = {"dax": xetra_kerzen(tage, seed=2), "sp500": us_kerzen(tage)}
    r = raster_aus(kurse, pd.Timestamp("2026-05-01", tz="UTC"))
    assert r.stand_minuten == {"dax": 0, "sp500": 30}
    assert frischer(r, "dax", "sp500") == 1
    assert frischer(r, "sp500", "dax") == 0
    g = grundlagen(r)
    x = merkmale(g, "sp500")
    pd.testing.assert_series_equal(x["dax_r1"], g.z["dax"].shift(1), check_names=False)
    pd.testing.assert_series_equal(merkmale(g, "dax")["sp500_r1"], g.z["sp500"], check_names=False)


# ---------------------------------------------------------------- Ensemble, Richtung, Sicherheit

def test_seitwaerts_einstufung():
    r = richtung(np.array([0.0, 0.24, 0.25, 0.9, -0.24, -0.25, -2.0]), 0.25)
    assert list(r) == ["seitwärts", "seitwärts", "steigt", "steigt", "seitwärts", "fällt", "fällt"]


def test_ensemble_gewichtet_nach_nutzen_und_spanne_trifft_80_prozent():
    rng = np.random.default_rng(0)
    n = 6000
    signal = rng.normal(0, 1, n)
    y = 0.3 * signal + rng.normal(0, 1, n)
    df = pd.DataFrame({"y": y, "analog": rng.normal(0, 1, n),   # reines Rauschen
                       "gbm": signal, "trend": rng.normal(0, 1, n)})
    p = schaetze(df.iloc[:4000])
    assert 0.2 < p.gewichte["gbm"] < 0.4
    assert p.gewichte["analog"] < 0.05 and p.gewichte["trend"] < 0.05
    test = df.iloc[4000:]
    s = p.gewichte["gbm"] * test["gbm"]
    abdeckung = ((test["y"] >= s + p.q_unten) & (test["y"] <= s + p.q_oben)).mean()
    assert 0.77 < abdeckung < 0.83
    # stärkeres Signal -> höhere (kalibrierte) Sicherheit
    assert sicherheit(p, [0.7])[0] > sicherheit(p, [0.3])[0] > 0.5


def test_ensemble_ohne_nutzen_bleibt_bei_kurs_bleibt_gleich():
    rng = np.random.default_rng(1)
    n = 3000
    df = pd.DataFrame({"y": rng.normal(0, 1, n), "analog": rng.normal(0, 1, n),
                       "gbm": rng.normal(0, 0.3, n), "trend": rng.normal(0, 1, n)})
    p = schaetze(df)
    assert sum(p.gewichte.values()) < 0.1
    assert abs(p.q_unten + 1.28) < 0.1 and abs(p.q_oben - 1.28) < 0.1


# ---------------------------------------------------------------- Kennzahlen

def _bewertungsdaten(ist, e, richtungen, unten=-0.01, oben=0.01):
    n = len(ist)
    return pd.DataFrame({"ist": ist, "e_ensemble": e, "e_analog": e, "e_gbm": e, "e_basis1": 0.0,
                         "e_basis2": [0.0] * n, "vol": 0.004, "unten": unten, "oben": oben,
                         "unten_b1": -0.005, "oben_b1": 0.005, "richtung": richtungen})


def test_kennzahlen_trefferquote_fehler_und_spanne():
    df = _bewertungsdaten(
        ist=[0.002, -0.001, 0.003, -0.004, 0.02],
        e=[0.001, 0.001, -0.001, 0.0, 0.0],
        richtungen=["steigt", "steigt", "fällt", "seitwärts", "seitwärts"],
    )
    k = kennzahlen(df)
    assert k.n == 5
    assert k.richtung_n == 3 and k.richtung_quote == pytest.approx(1 / 3)
    assert k.fehler["e_ensemble"] == pytest.approx((0.001 + 0.002 + 0.004 + 0.004 + 0.02) / 5)
    assert k.fehler["e_basis1"] == pytest.approx((0.002 + 0.001 + 0.003 + 0.004 + 0.02) / 5)
    assert k.abdeckung == pytest.approx(4 / 5)       # 0,02 liegt außerhalb von ±0,01
    assert k.abdeckung_b1 == pytest.approx(4 / 5)
    assert k.urteil == "gleich"                      # zu wenige Fälle für ein Urteil


def test_urteil_schlechter_als_kurs_bleibt_gleich_wird_erkannt():
    rng = np.random.default_rng(4)
    ist = rng.normal(0, 0.003, 2000)
    e = rng.normal(0, 0.003, 2000)                   # rät wild -> deutlich schlechter
    k = kennzahlen(_bewertungsdaten(ist, e, ["seitwärts"] * 2000))
    assert k.urteil == "schlechter"
    k2 = kennzahlen(_bewertungsdaten(ist, 0.6 * ist + rng.normal(0, 0.0005, 2000), ["seitwärts"] * 2000))
    assert k2.urteil == "besser"


# ---------------------------------------------------------------- Live-Auswertung

def test_live_prognose_wird_eine_stunde_spaeter_ausgewertet(db, daten):
    kurse, _ = daten
    h = pd.Timestamp("2026-07-14 11:00", tz="UTC")            # DAX offen, nicht erste Stunde
    db.con.execute("INSERT INTO prognosen (zeit, markt, erstellt, livepreis, richtung) VALUES (?, 'dax', ?, 20000, 'steigt')",
                   (ts(h), ts(h)))
    # Ein Lauf in derselben Stunde: noch nichts auszuwerten
    r1 = raster_aus(kurse, h + pd.Timedelta(minutes=10))
    assert werte_live_aus(db, r1, {"dax": 20010.0}) == 0
    # Lauf eine Stunde später: Ergebnis + Ausstiegskurs (aktueller Kurs) werden eingetragen
    r2 = raster_aus(kurse, h + pd.Timedelta(hours=1, minutes=10))
    assert werte_live_aus(db, r2, {"dax": 20123.0}) == 1
    z = db.tabelle("SELECT ist, ausstiegspreis, ausgewertet FROM prognosen").iloc[0]
    erwartet = np.log(r2.preis.at[h + pd.Timedelta(hours=1), "dax"] / r2.preis.at[h, "dax"])
    assert z["ist"] == pytest.approx(erwartet)
    assert z["ausstiegspreis"] == 20123.0 and z["ausgewertet"] == 1


# ---------------------------------------------------------------- Musterdepot

def test_musterdepot_rechnet_gewinne_und_kosten(cfg):
    zeiten = pd.to_datetime(["2026-12-14 10:00", "2026-12-14 11:00", "2026-12-15 10:00"], utc=True)
    df = pd.DataFrame({"zeit": zeiten, "markt": ["dax", "dax", "dax"], "vol": 0.002,
                       "richtung": ["steigt", "fällt", "seitwärts"],
                       "e_analog": [0.001, 0.0, 0.0], "e_gbm": [0.0, 0.0, 0.0], "e_basis2": [0.0, 0.0, 0.001]})
    rendite = pd.Series([0.01, -0.01, 0.005])
    t = handel(cfg, df, rendite, "backtest").set_index("variante")
    kosten = 1000 * cfg.kosten(cfg.markt("dax"))
    assert kosten == pytest.approx(0.4)
    # nur kaufen: ein Trade (+1 %)
    k = t.loc["gesamt_kaufen"]
    assert k["trades"] == 1 and k["treffer"] == 1
    assert k["gewinn_brutto"] == pytest.approx(1000 * (np.exp(0.01) - 1))
    assert k["gewinn_netto"] == pytest.approx(1000 * (np.exp(0.01) - 1) - kosten)
    # kaufen + leerverkaufen: zusätzlich Leerverkauf bei −1 % -> ebenfalls Gewinn
    b = t.loc["gesamt_beide"]
    assert b["trades"] == 2 and b["treffer"] == 2
    assert b["gewinn_brutto"] == pytest.approx(1000 * (np.exp(0.01) - 1) + 1000 * (1 - np.exp(-0.01)))
    assert b["gewinn_netto"] == pytest.approx(b["gewinn_brutto"] - 2 * kosten)
    # Einzelmodelle: Signal nur ab ¼ der üblichen Schwankung (0,0005)
    assert t.loc["analog_kaufen", "trades"] == 1
    assert "gbm_kaufen" not in t.index
    assert t.loc["trend_kaufen", "trades"] == 1 and t.loc["trend_kaufen", "gewinn_brutto"] > 0
