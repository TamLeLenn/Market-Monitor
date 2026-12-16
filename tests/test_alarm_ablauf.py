"""Durchlauf: Kursbewegung -> Regel -> Bremse -> Nachricht -> gespeicherter Alarm."""
import pandas as pd
import pytest

from markt_monitor.alarme import ablauf
from markt_monitor.benachrichtigung.senden import Zustellung
from markt_monitor.benachrichtigung.text import titel
from markt_monitor.lage import alle_lagen
from markt_monitor.lauf import Protokoll
from markt_monitor.nachrichten.rss import Schlagzeile, passt, schlagzeilen_fuer

from conftest import werktage, xetra_kerzen


def _t(s):
    return pd.Timestamp(s, tz="Europe/Berlin").tz_convert("UTC")


@pytest.fixture
def ruhiger_dax(db):
    """30 ruhige Handelstage, dann am 16.12. um 11 Uhr ein Absturz um 2,5 %."""
    kerzen = xetra_kerzen(werktage("2026-11-02", "2026-12-15"), vol=0.001, seed=7)
    p = float(kerzen["close"].iloc[-1])
    tag = [p] * 9
    tag[2] = p * 0.975  # Kerze 10:00 UTC (11 Uhr deutscher Zeit)
    for i in range(3, 9):
        tag[i] = p * 0.975
    neu = xetra_kerzen(["2026-12-16"], preise=[tag])
    neu.iloc[0, neu.columns.get_loc("open")] = p
    db.speichere_kurse("dax", pd.concat([kerzen, neu]))
    return p


@pytest.fixture
def gesendet(monkeypatch):
    liste = []

    def fake(cfg, n, versuche=3):
        liste.append(n)
        return Zustellung(erfolgreich=["ntfy"])

    monkeypatch.setattr(ablauf, "sende", fake)
    monkeypatch.setattr("markt_monitor.nachrichten.rss._lade_feed", lambda url, q: [])
    return liste


def test_alarm_wird_ausgeloest_gesendet_und_gebremst(cfg, db, ruhiger_dax, gesendet):
    # Prüfung um 11:07 (vor dem Absturz-Ende) und um 12:07
    db.speichere_pruefung("dax", _t("2026-12-16 11:07"), ruhiger_dax)
    j = _t("2026-12-16 12:07")
    lagen = alle_lagen(cfg, db, j)
    lagen = {"dax": lagen["dax"]}
    erg = ablauf.alarm_schritt(cfg, db, j, lagen, None, {}, Protokoll())
    assert len(erg) == 1 and erg[0]["gesendet"]
    n = gesendet[0]
    assert n.titel == "⚠️ DAX −2,5 % in 1 Std."
    assert n.hoch  # Regel c (bei ruhigem Markt) => hohe Priorität
    assert "Schätzung, keine Anlageberatung." in n.text
    gespeichert = db.tabelle("SELECT regeln, gesendet FROM alarme")
    assert set(gespeichert["regeln"][0].split(",")) >= {"a", "b", "c"}
    # Stufe für Regel b gemerkt
    assert db.con.execute("SELECT stufe FROM alarm_stufen WHERE markt='dax'").fetchone()[0] == 2

    # eine Stunde später: gleiche Lage, keine Verstärkung -> gebremst
    db.speichere_pruefung("dax", j, lagen["dax"].preis)
    j2 = _t("2026-12-16 13:07")
    erg2 = ablauf.alarm_schritt(cfg, db, j2, {"dax": alle_lagen(cfg, db, j2)["dax"]}, None, {}, Protokoll())
    assert erg2 == [] and len(gesendet) == 1


def test_kein_alarm_bei_ruhigem_markt(cfg, db, gesendet):
    db.speichere_kurse("dax", xetra_kerzen(werktage("2026-11-02", "2026-12-16"), vol=0.0005, seed=2))
    j = _t("2026-12-16 12:07")
    db.speichere_pruefung("dax", _t("2026-12-16 11:07"), 20000)
    lage = alle_lagen(cfg, db, j)["dax"]
    # Prüfung manipuliert -> wir nutzen eine frische Referenz
    db.con.execute("DELETE FROM pruefungen")
    lage = alle_lagen(cfg, db, j)["dax"]
    assert ablauf.alarm_schritt(cfg, db, j, {"dax": lage}, None, {}, Protokoll()) == []
    assert gesendet == []


def test_geschlossener_markt_wird_nicht_geprueft(cfg, db, ruhiger_dax, gesendet):
    j = _t("2026-12-16 22:07")
    db.speichere_pruefung("dax", _t("2026-12-16 21:07"), ruhiger_dax)
    lage = alle_lagen(cfg, db, j)["dax"]
    assert not lage.pruefbar
    assert ablauf.alarm_schritt(cfg, db, j, {"dax": lage}, None, {}, Protokoll()) == []


# --- Schlagzeilen -----------------------------------------------------------
def test_stichwort_zuordnung():
    assert passt("DAX fällt nach schwachen Ifo-Daten", ["DAX"])
    assert not passt("Goldman Sachs senkt Prognose", ["Gold"])
    assert passt("Ölpreis steigt kräftig", ["Ölpreis"])
    assert passt("Oil prices jump", ["oil"])       # klein geschrieben = Groß/Klein egal
    assert passt("Fed erhöht die Zinsen", ["Fed"])
    assert not passt("fed up with markets", ["Fed"])  # groß geschrieben = genau so


def test_schlagzeilen_filter_alt_und_doppelt(cfg):
    j = pd.Timestamp("2026-12-16 12:00", tz="UTC")

    def lader(url, quelle):
        if "news.google" in url:
            return [Schlagzeile("DAX rutscht ab", "Reuters", j - pd.Timedelta(hours=1), "")]
        return [
            Schlagzeile("DAX rutscht ab", "tagesschau", j - pd.Timedelta(hours=1), ""),
            Schlagzeile("DAX: alte Meldung", "tagesschau", j - pd.Timedelta(days=2), ""),
            Schlagzeile("Bitcoin steigt", "CoinDesk", j - pd.Timedelta(hours=2), ""),
        ]

    erg = schlagzeilen_fuer(cfg, [cfg.markt("dax")], j, lader=lader)
    titel_liste = [s.titel for s in erg["dax"]]
    assert titel_liste == ["DAX rutscht ab"]


def test_titel_formate(cfg, db, ruhiger_dax):
    from markt_monitor.alarme.regeln import regel_b, regel_e

    lage = alle_lagen(cfg, db, _t("2026-12-16 12:07"))["dax"]
    assert titel(lage, [regel_b(-0.031, 2, 1, None)]) == "⚠️ DAX −3,1 % seit Vortag"
    assert titel(lage, [regel_e(0.018, 15, 1.5, 6)]) == "⚠️ DAX öffnet +1,8 % ggü. Schlusskurs"
