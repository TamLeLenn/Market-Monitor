"""Stündliche Live-Prognose für jeden offenen Markt.

Ablauf je Lauf:
1. Frühere Prognosen auswerten (was ist tatsächlich passiert?).
2. Falls noch keine Modelle existieren (erster Start) oder sie zu alt sind: trainieren.
3. Für jeden offenen Markt: Modell A + B + Trend -> Gesamtprognose, Spanne,
   Sicherheit, Begründung, 3 ähnlichste Situationen. Speichern.
4. Daten für die Dashboard-Abschnitte "Wie gut ist die Prognose?",
   "Musterdepot" und "Vorlaufeffekte" zusammenstellen.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from ..config import Konfiguration
from ..daten.speicher import Datenbank, aus_ts, ts
from ..lage import Lage
from ..raster import Raster
from ..zeit import STUNDE, berlin, datum_text, preis, prozent, zahl, zeit_text
from . import gbm
from .analog import analog_tabelle, analog_vorhersage
from .auswertung import werte_live_aus
from .basis import Z80, basis_trend
from .ensemble import MIN_FAELLE, EnsembleParameter, kombiniere, richtung, sicherheit
from .guete import guete_dashboard
from .merkmale import Grundlagen, grundlagen, merkmale
from .musterdepot import aktualisiere_musterdepot, depot_dashboard

MAX_MODELL_ALTER = pd.Timedelta(days=9)


# ---------------------------------------------------------------- Modelle laden/speichern

def speichere_modelle(db: Datenbank, modelle: dict, parameter: dict[str, EnsembleParameter], jetzt: pd.Timestamp) -> None:
    # Ein Training umfasst immer alle Märkte: alte Einträge (z. B. entfernter Märkte) vorher löschen,
    # sonst gälten die Modelle wegen deren altem Datum als veraltet.
    db.con.execute("DELETE FROM modelle")
    for m, booster in modelle.items():
        db.con.execute("INSERT OR REPLACE INTO modelle (markt, art, inhalt, trainiert) VALUES (?, 'gbm', ?, ?)",
                       (m, gbm.als_text(booster).encode("utf-8"), ts(jetzt)))
    for m, p in parameter.items():
        db.con.execute("INSERT OR REPLACE INTO modelle (markt, art, inhalt, trainiert) VALUES (?, 'ensemble', ?, ?)",
                       (m, p.als_json().encode("utf-8"), ts(jetzt)))
    db.con.commit()


def lade_modelle(db: Datenbank) -> tuple[dict, dict, pd.Timestamp | None]:
    df = db.tabelle("SELECT markt, art, inhalt, trainiert FROM modelle")
    modelle, parameter = {}, {}
    for z in df.itertuples():
        text = bytes(z.inhalt).decode("utf-8")
        if z.art == "gbm":
            modelle[z.markt] = gbm.aus_text(text)
        elif z.art == "ensemble":
            parameter[z.markt] = EnsembleParameter.aus_json(text)
    trainiert = aus_ts(df["trainiert"].min()) if not df.empty else None
    return modelle, parameter, trainiert


# ---------------------------------------------------------------- Texte

MERKMAL_NAMEN = {
    "eigen_r1": "die letzte Stunde", "eigen_r1_vorher": "die vorletzte Stunde",
    "eigen_r3": "die letzten 3 Stunden", "eigen_r6": "die letzten 6 Stunden", "eigen_r24": "die letzten 24 Stunden",
    "eigen_abstand_ma8": "der Abstand zum 8-Std.-Durchschnitt", "eigen_abstand_ma24": "der Abstand zum 24-Std.-Durchschnitt",
    "eigen_abstand_ma72": "der Abstand zum 72-Std.-Durchschnitt", "eigen_vol_verhaeltnis": "die aktuelle Unruhe",
    "eigen_vol_niveau": "das Schwankungsniveau", "eigen_tageszeit_faktor": "die Tageszeit",
    "zeit_stunde": "die Uhrzeit", "zeit_wochentag": "der Wochentag", "zeit_seit_beginn": "die Zeit seit Handelsbeginn",
}


def merkmal_name(cfg: Konfiguration, spalte: str) -> str:
    if spalte in MERKMAL_NAMEN:
        return MERKMAL_NAMEN[spalte]
    mid, _, art = spalte.partition("_")
    try:
        name = cfg.markt(mid).name
    except KeyError:
        return spalte
    return {
        "r1": f"{name} in der letzten Stunde", "r1_l1": f"{name} vor 2 Stunden", "r1_l2": f"{name} vor 3 Stunden",
        "r6": f"{name} über 6 Stunden", "r24": f"{name} über 24 Stunden", "korr": f"der Gleichlauf mit {name}",
    }.get(art, spalte)


def _anteil(x: float, stellen: int = 2) -> str:
    return prozent(math.expm1(x), stellen)


# ---------------------------------------------------------------- Prognose eines Marktes

def prognose_markt(cfg: Konfiguration, g: Grundlagen, m: str, lage: Lage | None, modell, p: EnsembleParameter,
                   jetzt: pd.Timestamp) -> tuple[dict, dict]:
    """Rückgabe: (Datenbank-Zeile, Dashboard-Daten)."""
    pc = cfg.prognose
    markt = cfg.markt(m)
    st = 3 if float(g.vol_ziel[m].iloc[-1]) < 0.002 else 2     # ruhige Märkte (z. B. Devisen) mit 3 Nachkommastellen
    r = g.raster
    i = len(r.zeiten) - 1
    h = r.zeiten[i]
    vol = float(g.vol_ziel[m].iloc[i])
    basispreis = float(r.preis[m].iloc[i])
    livepreis = float(lage.preis) if lage is not None and lage.preis else basispreis

    # Modell B
    X = merkmale(g, m).iloc[[i]]
    e_gbm_n = float(gbm.vorhersage(modell, X)[0]) if modell is not None else float("nan")
    treiber = None
    if modell is not None:
        b = gbm.beitraege(modell, X)
        top = b.abs().idxmax()
        treiber = (merkmal_name(cfg, top), float(b[top]))
    # Modell A
    tab = analog_tabelle(g, m, int(pc["musterlaenge_stunden"]))
    erw, hoch, runter, nachbarn = analog_vorhersage(tab, np.array([i]), k=int(pc["nachbarn"]))
    e_ana_n = float(erw[0])
    # Trend
    e_trend = float(basis_trend(g, m).iloc[i])
    e_trend_n = e_trend / vol if vol > 0 and np.isfinite(e_trend) else float("nan")

    s = float(kombiniere(p, [e_ana_n], [e_gbm_n], [e_trend_n])[0])
    ri = str(richtung([s], p.seitwaerts)[0])
    si = float(sicherheit(p, [s])[0])
    unten_n, oben_n = s + p.q_unten, s + p.q_oben

    # Ähnlichste Situationen
    analogien, analog_daten = [], []
    for j in nachbarn[0][:3]:
        if j < 0:
            continue
        t = r.zeiten[j]
        danach = tab.ist[j]
        analogien.append(f"{zeit_text(t, mit_wochentag=True)} – danach {_anteil(danach, st)}")
        analog_daten.append({"zeit": ts(t), "danach": float(danach)})

    # Begründung (1–2 Sätze)
    n_ana = int(hoch[0] + runter[0])
    saetze = []
    gefunden = nachbarn[0][nachbarn[0] >= 0]
    if len(gefunden):
        mittel = float(np.nanmean(tab.ist[gefunden]))
        if hoch[0] >= runter[0]:
            satz = f"In {hoch[0]} von {len(gefunden)} ähnlichen Situationen stieg der Kurs in der Stunde danach, in {runter[0]} fiel er"
        else:
            satz = f"In {runter[0]} von {len(gefunden)} ähnlichen Situationen fiel der Kurs in der Stunde danach, in {hoch[0]} stieg er"
        saetze.append(f"{satz} (im Schnitt {_anteil(mittel, st)}).")
    if ri == "seitwärts":
        saetze.append("Weil die Modelle im Rückblick die Richtung nicht zuverlässig getroffen haben, erwartet die "
                      f"Gesamtprognose keine nennenswerte Bewegung – üblich sind derzeit etwa ±{zahl(100 * vol, st)} % pro Stunde.")
    else:
        satz = f"Die Gesamtprognose erwartet „{ri}“ ({_anteil(s * vol, st)})"
        if treiber:
            satz += f"; den größten Einfluss in Modell B hat {treiber[0]}"
        saetze.append(satz + ".")
    teile = []
    if np.isfinite(e_ana_n):
        teile.append(f"ähnliche Situationen {_anteil(e_ana_n * vol, st)}")
    if np.isfinite(e_gbm_n):
        t = f"LightGBM {_anteil(e_gbm_n * vol, st)}"
        if treiber:
            t += f" (wichtigster Faktor: {treiber[0]})"
        teile.append(t)
    if np.isfinite(e_trend):
        teile.append(f"Trend {_anteil(e_trend, st)}")
    w = p.gewichte
    hinweis = ("Einzelmodelle: " + " · ".join(teile) + ". " if teile else "") + \
        (f"Gewicht im Gesamtmodell (aus dem Rückblick gelernt): A {zahl(100 * w['analog'], 0)} %, "
         f"B {zahl(100 * w['gbm'], 0)} %, Trend {zahl(100 * w['trend'], 0)} %. ")
    if ri == "seitwärts":
        hinweis += "Sicherheit bei „seitwärts“ = wie oft der Kurs in solchen Fällen innerhalb der üblichen Stundenschwankung blieb."
    else:
        hinweis += "Sicherheit = wie oft die Richtung in früheren Fällen mit ähnlich starkem Signal stimmte."

    stellen = markt.nachkommastellen
    k_unten = livepreis * math.exp(unten_n * vol)
    k_oben = livepreis * math.exp(oben_n * vol)
    k_mitte = livepreis * math.exp(s * vol)
    from ..dashboard.bauen import berlin_ms
    ziel_zeit = h + STUNDE
    dashboard = {
        "ziel_zeit": berlin(ziel_zeit).strftime("%H:%M Uhr"),
        "richtung": ri,
        "richtung_zahl": 1 if ri == "steigt" else (-1 if ri == "fällt" else 0),
        "erwartet": _anteil(s * vol, st),
        "spanne": f"{_anteil(unten_n * vol, st)} bis {_anteil(oben_n * vol, st)}",
        "spanne_kurs": f"{preis(k_unten, stellen)} – {preis(k_oben, stellen)}",
        "sicherheit": zahl(100 * si, 0) + " %",
        "begruendung": " ".join(saetze),
        "analogien": analogien,
        "modell_hinweis": hinweis,
        "band": {"t0": berlin_ms(min(jetzt, ziel_zeit)), "t1": berlin_ms(ziel_zeit), "p0": round(livepreis, stellen + 2),
                 "unten": round(k_unten, stellen + 2), "oben": round(k_oben, stellen + 2), "mitte": round(k_mitte, stellen + 2)},
    }
    zeile = {
        "zeit": ts(h), "markt": m, "erstellt": ts(jetzt), "basispreis": basispreis, "livepreis": livepreis, "vol": vol,
        "e_ensemble": s * vol, "e_analog": e_ana_n * vol if np.isfinite(e_ana_n) else None,
        "e_gbm": e_gbm_n * vol if np.isfinite(e_gbm_n) else None, "e_basis1": 0.0,
        "e_basis2": e_trend if np.isfinite(e_trend) else None,
        "unten": unten_n * vol, "oben": oben_n * vol, "unten_b1": -Z80 * vol, "oben_b1": Z80 * vol,
        "richtung": ri, "sicherheit": si, "begruendung": dashboard["begruendung"],
        "analogien": json.dumps(analog_daten),
    }
    return zeile, dashboard


def speichere_prognose(db: Datenbank, zeile: dict) -> None:
    spalten = list(zeile)
    db.con.execute(f"INSERT OR REPLACE INTO prognosen ({', '.join(spalten)}) VALUES ({', '.join('?' * len(spalten))})",
                   [zeile[s] for s in spalten])
    db.con.commit()


def grund_ohne_prognose(cfg: Konfiguration, g: Grundlagen, m: str, lage: Lage | None) -> str:
    r = g.raster
    if lage is not None and not lage.offen:
        return ""
    if lage is not None and lage.verdaechtig:
        return "Keine Prognose: Der letzte Kurs ist auffällig und wird erst geprüft."
    if lage is not None and lage.hinweis:
        return f"Keine Prognose: {lage.hinweis}"
    naechste = r.zeiten[-1] + STUNDE
    return (f"Keine Prognose für die erste Handelsstunde (zu unruhig und zu wenig Daten). "
            f"Die erste Prognose kommt beim Lauf um etwa {berlin(naechste).strftime('%H')}:10 Uhr.")


MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
          "Oktober", "November", "Dezember"]
JUNG_TAGE = 120     # grob: 8 Tage bis zur ersten Schwankung + 30 Tage Anlauf + ~300 geprüfte Stunden + 1 Woche


def grund_zu_wenig_daten(cfg: Konfiguration, g: Grundlagen, m: str) -> str:
    """Erklärung für Märkte/Firmen mit zu kurzer Kursgeschichte (z. B. frischer Börsengang)."""
    name = cfg.markt(m).name
    erste = g.raster.preis[m].first_valid_index()
    if erste is None:
        return f"Noch keine Prognose: Für {name} liegen noch keine Kurse vor."
    ab = berlin(erste + pd.Timedelta(days=JUNG_TAGE))
    return (f"Noch keine Prognose: Für {name} gibt es erst Kurse seit {datum_text(erste)}. Eine Prognose zeigt das Programm erst, "
            f"wenn es mindestens {MIN_FAELLE} eigene Vorhersagen im Rückblick ehrlich prüfen konnte – das sind rund 4 Monate "
            f"Kursgeschichte, hier also voraussichtlich ab {MONATE[ab.month - 1]} {ab.year}. Kurs, Alarme und Schlagzeilen laufen schon jetzt ganz normal.")


# ---------------------------------------------------------------- stündlicher Schritt

def prognose_schritt(cfg: Konfiguration, db: Datenbank, jetzt: pd.Timestamp, lagen: dict[str, Lage],
                     raster: Raster | None, protokoll) -> dict:
    if raster is None:
        return {}
    livepreise = {mid: l.preis for mid, l in lagen.items() if l is not None and l.preis}
    try:
        n = werte_live_aus(db, raster, livepreise)
        if n:
            protokoll.info(f"{n} frühere Prognosen ausgewertet.")
    except Exception as e:
        protokoll.fehler("Prognose-Auswertung", e)

    modelle, parameter, trainiert = lade_modelle(db)
    fehlt = [m.id for m in cfg.maerkte if m.id not in parameter]
    if fehlt or trainiert is None or jetzt - trainiert > MAX_MODELL_ALTER:
        from .training import trainiere_modelle

        grund = "erster Start" if trainiert is None else ("neue Märkte" if fehlt else "Modelle älter als 9 Tage")
        protokoll.info(f"Training gestartet ({grund}) – das dauert einige Minuten.")
        trainiere_modelle(cfg, db, raster, jetzt, protokoll)
        modelle, parameter, trainiert = lade_modelle(db)

    g = grundlagen(raster)
    h = raster.zeiten[-1]
    prognosen, gruende = {}, {}
    for markt in cfg.maerkte:
        m = markt.id
        lage = lagen.get(m)
        try:
            frisch = bool(raster.neu[m].iloc[-3:].any())     # in den letzten 3 Std. kamen neue Kurse
            darf = bool(raster.prognose_moeglich[m].iloc[-1]) and np.isfinite(g.vol_ziel[m].iloc[-1]) and frisch \
                and (lage is None or (lage.offen and not lage.verdaechtig))
            if m not in parameter:
                gruende[m] = "Für diesen Markt gibt es noch kein trainiertes Modell (zu wenige Daten)."
                continue
            if parameter[m].n < MIN_FAELLE:
                gruende[m] = grund_zu_wenig_daten(cfg, g, m)
                continue
            if not darf:
                gruende[m] = grund_ohne_prognose(cfg, g, m, lage)
                continue
            zeile, anzeige = prognose_markt(cfg, g, m, lage, modelle.get(m), parameter[m], jetzt)
            speichere_prognose(db, zeile)
            prognosen[m] = anzeige
        except Exception as e:
            protokoll.fehler(f"Prognose {markt.name}", e)
    if prognosen:
        protokoll.info(f"Prognosen erstellt für: {', '.join(cfg.markt(m).name for m in prognosen)} (Stand {zeit_text(h)}).")

    zusatz = {"prognosen": prognosen, "prognose_gruende": gruende}
    try:
        aktualisiere_musterdepot(cfg, db, raster)
    except Exception as e:
        protokoll.fehler("Musterdepot", e)
    zusatz.update(anzeige_zusatz(cfg, db, jetzt, protokoll))
    return zusatz


def anzeige_zusatz(cfg: Konfiguration, db: Datenbank, jetzt: pd.Timestamp, protokoll=None) -> dict:
    """Dashboard-Abschnitte aus der Datenbank: Güte, Musterdepot, Vorlaufeffekte."""
    zusatz = {}
    for schluessel, funktion in (("musterdepot", lambda: depot_dashboard(cfg, db, jetzt)),
                                 ("guete", lambda: guete_dashboard(cfg, db))):
        try:
            zusatz[schluessel] = funktion()
        except Exception as e:
            if protokoll:
                protokoll.fehler(f"Dashboard-Abschnitt {schluessel}", e)
    vorlauf = db.meta("vorlauf")
    if vorlauf:
        zusatz["vorlauf"] = vorlauf
    return zusatz
