"""Tests für den Bereich "Firmen" (einzelne Aktien aus config.yaml → firmen:).

Wichtig:
- Eine Firma braucht nur Name und Kürzel – der Rest wird richtig ergänzt.
- Die großen Märkte bleiben völlig unberührt: gleiche Merkmale, gleiche Muster,
  gleicher Backtest – egal ob Firmen dabei sind oder nicht.
- Junge Börsengänge (z. B. Anthropic) bekommen erst eine Prognose, wenn genug
  Kursgeschichte für einen ehrlichen Rückblick da ist.
- Musterdepot und Wochenbericht weisen Firmen als eigenen Block aus.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import yaml

from conftest import TEST_CONFIG, werktage, xetra_kerzen
from markt_monitor.config import PROJEKT, KonfigFehler, lade_konfiguration
from markt_monitor.daten import abruf
from markt_monitor.dashboard.bauen import korrelation_daten
from markt_monitor.prognose import backtest as bt_modul
from markt_monitor.prognose import gbm
from markt_monitor.prognose.ensemble import MIN_FAELLE
from markt_monitor.prognose.merkmale import grundlagen, merkmale, muster
from markt_monitor.prognose.musterdepot import depot_dashboard, wochenbericht_text
from markt_monitor.raster import Raster, baue_raster
from test_prognose import krypto_kerzen, us_kerzen


# ---------------------------------------------------------------- Konfiguration

def _config_mit(tmp_path, firmen, firmen_alarme=None):
    roh = yaml.safe_load(TEST_CONFIG.read_text(encoding="utf-8"))
    roh["firmen"] = firmen
    if firmen_alarme is not None:
        roh["firmen_alarme"] = firmen_alarme
    pfad = tmp_path / "config.yaml"
    pfad.write_text(yaml.safe_dump(roh, allow_unicode=True), encoding="utf-8")
    return lade_konfiguration(pfad)


def test_firma_braucht_nur_name_und_kuerzel(tmp_path):
    cfg = _config_mit(tmp_path, [
        {"name": "GE Vernova", "ticker": "gev"},
        {"name": "Münchener Rück", "ticker": "MUV2.DE", "alarme": {"stunde_prozent": 5.0}},
        {"name": "Ivanhoe Mines", "ticker": "IVN.TO"},
    ], firmen_alarme={"tag_prozent": 6.0})
    assert len(cfg.hauptmaerkte) == 7
    ge, mr, iv = cfg.firmen
    assert (ge.id, ge.ticker, ge.kalender, ge.waehrung) == ("ge_vernova", "GEV", "XNYS", "USD")
    assert (mr.id, mr.kalender, mr.waehrung) == ("muenchener_rueck", "XETR", "EUR")
    assert (iv.id, iv.kalender, iv.waehrung) == ("ivanhoe_mines", "XTSE", "CAD")
    assert all(f.typ == "aktie" and f.gruppe == "firma" and f.ist_firma for f in cfg.firmen)
    assert ge.suche == "GE Vernova Aktie" and ge.stichworte == ["ge vernova"]
    # Schwellen: Firmen-Standard, Abschnitt firmen_alarme, eigene Einstellung, sonst allgemein
    assert cfg.alarm_wert(ge, "stunde_prozent") == 3.0
    assert cfg.alarm_wert(mr, "stunde_prozent") == 5.0
    assert cfg.alarm_wert(ge, "tag_prozent") == 6.0
    assert cfg.alarm_wert(ge, "luecke_prozent") == 3.0
    assert cfg.alarm_wert(ge, "ueberraschung_sigma") == cfg.alarme["ueberraschung_sigma"]
    # die großen Märkte behalten ihre Schwellen
    assert cfg.alarm_wert(cfg.markt("dax"), "stunde_prozent") == 2.0


def test_echte_config_enthaelt_genau_die_depot_werte():
    echt = lade_konfiguration(PROJEKT / "config.yaml")
    assert [(m.ticker, m.typ, m.kalender) for m in echt.hauptmaerkte] == [("ZPRS.DE", "etf", "XETR"), ("BTC-USD", "krypto", "24/7")]
    assert [(f.ticker, f.kalender, f.waehrung) for f in echt.firmen] == [("NVDA", "XNYS", "USD"), ("LUN.TO", "XTSE", "CAD"),
                                                                          ("VRT", "XNYS", "USD")]
    assert echt.kosten(echt.hauptmaerkte[0]) == 0.001


def test_firma_fehler_werden_verstaendlich_gemeldet(tmp_path):
    with pytest.raises(KonfigFehler, match="schon vergeben"):
        _config_mit(tmp_path, [{"name": "DAX", "ticker": "XYZ"}])
    with pytest.raises(KonfigFehler, match="Börse zum Kürzel"):
        _config_mit(tmp_path, [{"name": "Irgendwas", "ticker": "ABC.XX"}])
    with pytest.raises(KonfigFehler, match="'ticker' fehlt"):
        _config_mit(tmp_path, [{"name": "Ohne Kürzel"}])
    # mit ausdrücklichem Kalender geht auch eine unbekannte Endung
    cfg = _config_mit(tmp_path, [{"name": "Irgendwas", "ticker": "ABC.XX", "kalender": "XLON"}])
    assert cfg.firmen[0].kalender == "XLON"


# ---------------------------------------------------------------- Prognose: große Märkte unberührt

@pytest.fixture(scope="module")
def mit_firma():
    btc = krypto_kerzen(200)
    dax = xetra_kerzen(werktage("2026-01-02", "2026-07-15"), seed=11)
    # junge Firma: erst seit Mai an der Börse (wie ein frischer Börsengang)
    firma = us_kerzen(werktage("2026-05-04", "2026-07-15"), seed=21)
    bis = pd.Timestamp("2026-07-19 00:00", tz="UTC")
    kal = {"bitcoin": "24/7", "dax": "XETR", "jungfirma": "XNYS"}
    ohne = baue_raster({"bitcoin": btc, "dax": dax}, kal, bis)
    mit = baue_raster({"bitcoin": btc, "dax": dax, "jungfirma": firma}, kal, bis)
    mit.haupt = ["bitcoin", "dax"]
    return ohne, mit


def test_firmen_veraendern_die_prognose_der_grossen_maerkte_nicht(mit_firma):
    ohne, mit = mit_firma
    g1, g2 = grundlagen(ohne), grundlagen(mit)
    assert g1.start == g2.start                          # junge Firma verschiebt den Start nicht
    assert g2.start_fuer("jungfirma") > g2.start
    for m in ("dax", "bitcoin"):
        pd.testing.assert_frame_equal(merkmale(g1, m), merkmale(g2, m))
        np.testing.assert_array_equal(muster(g1, m, 8), muster(g2, m, 8))
        assert not any(c.startswith("jungfirma") for c in merkmale(g2, m).columns)
    # die Firma lernt aus den großen Märkten
    spalten = merkmale(g2, "jungfirma").columns
    assert {"dax_r1", "bitcoin_r1", "eigen_r1"} <= set(spalten)


def test_junge_firma_bekommt_noch_keine_prognose(mit_firma, cfg, monkeypatch):
    original = gbm.trainiere
    monkeypatch.setattr(gbm, "trainiere", lambda X, y: original(X, y, runden=40))
    ohne, mit = mit_firma
    a, _, _ = bt_modul.walk_forward(cfg, ohne, tage=35)
    b, parameter, _ = bt_modul.walk_forward(cfg, mit, tage=35)
    # zu wenig geprüfte Vorhersagen -> Platzhalter-Parameter, aber keine Rückblick-Prognosen
    assert parameter["jungfirma"].n < MIN_FAELLE
    assert (b["markt"] == "jungfirma").sum() == 0
    # große Märkte: exakt dieselben Rückblick-Prognosen wie ohne Firma
    spalten = ["zeit", "markt", "e_ensemble", "e_analog", "e_gbm", "unten", "oben"]
    pd.testing.assert_frame_equal(a[spalten].reset_index(drop=True),
                                  b[b["markt"] != "jungfirma"][spalten].reset_index(drop=True))


# ---------------------------------------------------------------- Musterdepot und Wochenbericht

def _depot_zeile(woche, quelle, markt, variante, trades, treffer, netto):
    return (woche, quelle, markt, variante, trades, treffer, 1000.0, netto + 1.0, netto)


def test_musterdepot_und_wochenbericht_weisen_firmen_getrennt_aus(cfg, db):
    w = "2026-12-07"
    zeilen = [
        _depot_zeile(w, "live", "dax", "gesamt_kaufen", 2, 1, 3.0),
        _depot_zeile(w, "live", "dax", "halten", 1, 1, 10.0),
        _depot_zeile(w, "live", "nvidia", "gesamt_kaufen", 3, 2, 5.5),
        _depot_zeile(w, "live", "nvidia", "halten", 1, 0, -7.0),
        _depot_zeile(w, "live", "rheinmetall", "halten", 1, 1, 4.0),
        _depot_zeile(w, "live", "geloescht", "gesamt_kaufen", 9, 9, 999.0),   # nicht mehr in config.yaml
    ]
    db.con.executemany("INSERT INTO musterdepot (woche, quelle, markt, variante, trades, treffer, einsatz, "
                       "gewinn_brutto, gewinn_netto) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", zeilen)
    db.con.commit()
    jetzt = pd.Timestamp("2026-12-13 18:00", tz="UTC")       # Sonntag dieser Woche
    titel, text = wochenbericht_text(cfg, db, jetzt)
    assert "+8,50 €" in titel                                 # Summe aller Kaufvorschläge (3,00 + 5,50)
    gross, firmen = text.split("Firmen:")
    assert "Märkte:" in gross and "+3,00 € (2 Trades" in gross and "+10,00 € (1 Markt," in gross
    assert "+5,50 € (3 Trades, 67 % im Plus)" in firmen
    assert "−3,00 € (2 Firmen, davon 1 im Plus)" in firmen
    assert "999" not in text

    d = depot_dashboard(cfg, db, jetzt)
    titel = [t["titel"] for t in d["tabellen"]]
    assert titel == ["Märkte: Live – laufende Woche (bis jetzt)", "Firmen: Live – laufende Woche (bis jetzt)"]
    firmen_tab = {z[0]: z for z in d["tabellen"][1]["zeilen"]}
    assert firmen_tab["Gesamtprognose: kaufen"][1] == "+5,50 €"


# ---------------------------------------------------------------- Dashboard und Kursabruf

def test_korrelationstabelle_zeigt_nur_grosse_maerkte(cfg):
    ids = ["dax", "sp500", "nvidia", "rheinmetall"]
    korr = pd.DataFrame(0.5, index=ids, columns=ids)
    k = korrelation_daten(cfg, korr)
    assert k["namen"] == ["DAX", "S&P 500"]


def test_bei_wenigen_werten_wird_alles_mit_allem_verglichen():
    """Echte config (Depot: ETF, Bitcoin, 3 Firmen): Korrelation und Vergleiche umfassen auch die Firmen."""
    echt = lade_konfiguration(PROJEKT / "config.yaml")
    ids = [m.id for m in echt.maerkte]
    k = korrelation_daten(echt, pd.DataFrame(0.5, index=ids, columns=ids))
    assert k["namen"] == [m.name for m in echt.maerkte]
    leer = pd.DataFrame(columns=ids)
    r = Raster(pd.DatetimeIndex([]), leer, leer, leer, leer, leer, leer, haupt=[m.id for m in echt.hauptmaerkte])
    assert r.vergleichsmaerkte == ids and r.hauptmaerkte == ["world_small_cap", "bitcoin"]


def test_kursabruf_mit_festem_zeitraum_fuer_junge_boersengaenge(monkeypatch):
    """GE Vernova: Yahoo lehnt 'letzte 730 Tage' ab -> Ersatzabfrage mit festem Start."""
    gesehen = {}

    def falsch(ticker, tage, start):
        raise abruf.AbrufFehler("1h data not available ... must be within the last 730 days")

    def direkt(ticker, tage, start):
        gesehen["start"] = start
        idx = pd.date_range("2026-12-14 14:30", periods=3, freq="h", tz="UTC")
        return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": [1.0, 2.0, 3.0], "volume": 1.0}, index=idx)

    monkeypatch.setattr(abruf, "_direkt", direkt)
    df = abruf.lade_kurse("GEV", tage=730, wiederholungen=0, quellen=[falsch, abruf._direkt_zeitraum])
    assert len(df) == 3
    alter = pd.Timestamp.now(tz="UTC") - gesehen["start"]
    assert pd.Timedelta(days=728) < alter < pd.Timedelta(days=730)
