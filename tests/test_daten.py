"""Tests für Datenprüfung, Kalender, Abruf-Wiederholungen und Marktlage."""
import numpy as np
import pandas as pd
import pytest

from markt_monitor.daten.abruf import AbrufFehler, lade_kurse
from markt_monitor.daten.qualitaet import pruefe_kurse
from markt_monitor.kalender import _ns, kalender
from markt_monitor.lage import ermittle_lage, intraday_renditen

from conftest import werktage, xetra_kerzen


def _df(closes, start="2026-12-14 08:00"):
    idx = pd.date_range(start, periods=len(closes), freq="h", tz="UTC")
    c = np.array(closes, dtype=float)
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=idx)


# --- Datenqualität ----------------------------------------------------------
def test_kurs_null_wird_verworfen():
    erg = pruefe_kurse(_df([100, 0, 101]), 100, 0.20)
    assert len(erg.sauber) == 2 and len(erg.verworfen) == 1


def test_ausreisser_der_zurueckkehrt_wird_verworfen():
    erg = pruefe_kurse(_df([100, 130, 100.5, 101]), 100, 0.20)
    assert list(erg.sauber["close"]) == [100, 100.5, 101]


def test_echter_sprung_bleibt():
    erg = pruefe_kurse(_df([100, 125, 126, 124]), 100, 0.20)
    assert list(erg.sauber["close"]) == [100, 125, 126, 124]
    assert erg.anzahl_verdaechtig == 0


def test_unbestaetigter_sprung_am_ende_ist_verdaechtig():
    erg = pruefe_kurse(_df([100, 101, 130]), 100, 0.20)
    assert erg.sauber["verdaechtig"].tolist() == [0, 0, 1]


def test_kleine_bewegung_ist_normal():
    erg = pruefe_kurse(_df([100, 102, 99]), 100, 0.20)
    assert erg.anzahl_verdaechtig == 0 and not erg.verworfen


# --- Abruf: Wiederholungen ------------------------------------------------------
def test_abruf_wiederholt_und_gibt_dann_auf():
    aufrufe = []

    def kaputt(t, tage, start):
        aufrufe.append(1)
        raise ConnectionError("weg")

    with pytest.raises(AbrufFehler):
        lade_kurse("X", wiederholungen=3, schlafen=lambda s: None, quellen=[kaputt])
    assert len(aufrufe) == 4  # 1 Versuch + 3 Wiederholungen


def test_abruf_ersatzweg_springt_ein():
    def kaputt(t, tage, start):
        raise ConnectionError("weg")

    def gut(t, tage, start):
        return _df([1, 2, 3])

    df = lade_kurse("X", wiederholungen=3, schlafen=lambda s: None, quellen=[kaputt, gut])
    assert len(df) == 3


# --- Kalender -----------------------------------------------------------------
def _t(s):
    return pd.Timestamp(s, tz="Europe/Berlin").tz_convert("UTC")


def test_devisen_wochenende():
    fx = kalender("FX", _t("2026-12-16 12:00"))
    assert not fx.ist_offen(_t("2026-12-12 12:00"))   # Samstag
    assert not fx.ist_offen(_t("2026-12-13 22:30"))   # Sonntag vor 23 Uhr
    assert fx.ist_offen(_t("2026-12-13 23:30"))       # Sonntag nach 23 Uhr
    assert fx.ist_offen(_t("2026-12-18 22:30"))       # Freitagabend
    assert not fx.ist_offen(_t("2026-12-18 23:30"))


def test_xetra_feiertag_und_prognose_erst_nach_erster_stunde():
    x = kalender("XETR", _t("2026-12-16 12:00"))
    assert not x.ist_offen(_t("2026-12-25 11:00"))    # Weihnachten
    assert x.ist_offen(_t("2026-12-16 09:30"))
    z = _ns([_t("2026-12-16 09:30"), _t("2026-12-16 10:00"), _t("2026-12-16 17:00"), _t("2026-12-16 18:00")])
    assert x.prognose_moeglich_array(z).tolist() == [False, True, True, False]


def test_bitcoin_immer_offen():
    k = kalender("24/7", _t("2026-12-16 12:00"))
    assert k.ist_offen(_t("2026-12-25 03:00"))
    assert k.vorheriger_schluss(_t("2026-12-16 12:00")) == _t("2026-12-15 12:00")


def test_tokio_mittagspause():
    k = kalender("XTKS", _t("2026-12-16 12:00"))
    assert k.ist_offen(_t("2026-12-16 02:00"))          # 10 Uhr Tokio
    assert k.in_pause(_t("2026-12-16 04:00"))           # 12 Uhr Tokio
    assert not k.ist_offen(_t("2026-12-16 04:00"))


# --- Marktlage ------------------------------------------------------------------
def test_lage_tagesaenderung_und_luecke(cfg, db):
    tage = werktage("2026-12-01", "2026-12-15")
    kerzen = xetra_kerzen(tage, start=20000, vol=0.0)
    schluss_vortag = float(kerzen["close"].iloc[-1])
    # 16.12.: Eröffnung 2 % höher
    neu = xetra_kerzen(["2026-12-16"], preise=[[schluss_vortag * 1.02] * 9])
    neu.iloc[0, neu.columns.get_loc("open")] = schluss_vortag * 1.02
    db.speichere_kurse("dax", pd.concat([kerzen, neu.iloc[:1]]))
    m = cfg.markt("dax")
    db.speichere_pruefung("dax", _t("2026-12-16 08:07"), schluss_vortag)  # Prüfung vor Handelsbeginn
    lage = ermittle_lage(cfg, db, m, _t("2026-12-16 09:07"))
    assert lage.offen and lage.pruefbar
    assert lage.aenderung_tag == pytest.approx(0.02, abs=1e-9)
    assert lage.luecke == pytest.approx(0.02, abs=1e-9)
    assert lage.luecke_pause_h > 6
    # die Stundenänderung beginnt bei der Eröffnung, nicht beim Vortagesschluss
    assert lage.aenderung_1h == pytest.approx(0.0, abs=1e-9)


def test_lage_geschlossen_am_abend(cfg, db):
    db.speichere_kurse("dax", xetra_kerzen(werktage("2026-12-01", "2026-12-16")))
    lage = ermittle_lage(cfg, db, cfg.markt("dax"), _t("2026-12-16 20:07"))
    assert not lage.offen and lage.status == "geschlossen"
    assert lage.naechste_oeffnung == _t("2026-12-17 09:00")


def test_intraday_renditen_ohne_uebernacht():
    k = xetra_kerzen(["2026-12-15", "2026-12-16"], preise=[[100] * 9, [110] * 9])
    k.loc[pd.Timestamp("2026-12-16 08:00", tz="UTC"), "open"] = 110
    r = intraday_renditen(k)
    assert r.abs().max() == pytest.approx(0.0)  # die 10-%-Lücke über Nacht zählt nicht
