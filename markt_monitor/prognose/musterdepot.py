"""Musterdepot: Was wäre passiert, wenn man allen Vorschlägen gefolgt wäre?

Regeln (bewusst einfach und streng):
- Jeder Vorschlag = 1.000 € (einstellbar) für genau eine Stunde.
- "kaufen": bei "steigt" kaufen, eine Stunde später verkaufen.
- "kaufen + leerverkaufen": zusätzlich bei "fällt" auf fallende Kurse setzen.
- Einstieg live: Kurs zum Zeitpunkt der Prognose; Ausstieg: Kurs beim nächsten Lauf.
  Im Backtest: Stundenkurse aus dem Raster.
- Kosten je Hin- und Rückkauf nach Markttyp (Spread/Gebühren), siehe config.yaml.
- Vergleich: "einfach halten" = 1.000 € je Markt die ganze Woche liegen lassen.
- Märkte und Firmen werden getrennt ausgewiesen (gleiche Regeln).
Steuern, Mindestgebühren und Finanzierungskosten von Leerverkäufen sind nicht enthalten.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..config import Konfiguration
from ..daten.speicher import Datenbank
from ..raster import Raster
from ..zeit import BERLIN, datum_text, zahl
from .auswertung import backtest_tabelle, live_tabelle

VARIANTEN = {
    "gesamt_kaufen": "Gesamtprognose: kaufen",
    "gesamt_beide": "Gesamtprognose: kaufen + leerverkaufen",
    "analog_kaufen": "Modell A: kaufen",
    "gbm_kaufen": "Modell B: kaufen",
    "trend_kaufen": "Trend: kaufen",
    "halten": "Einfach halten",
}
EINZEL = {"analog_kaufen": "Modell A (ähnliche Situationen)", "gbm_kaufen": "Modell B (LightGBM)",
          "trend_kaufen": "Trend setzt sich fort"}
FARBEN = {
    "halten": ("#338ced", False),
    "gesamt_kaufen": ("#e76624", False),
    "gesamt_beide": ("#e76624", True),
    "analog_kaufen": ("#00a888", False),
    "gbm_kaufen": ("#d28e05", False),
    "trend_kaufen": ("#e24d8b", False),
}


GRUPPEN = {"markt": "Märkte", "firma": "Firmen"}


def gruppe_von(cfg: Konfiguration, markt_id: str) -> str | None:
    """'markt' oder 'firma'; None für Märkte, die nicht mehr in config.yaml stehen."""
    for m in cfg.maerkte:
        if m.id == markt_id:
            return m.gruppe
    return None


def _mit_gruppe(cfg: Konfiguration, d: pd.DataFrame) -> pd.DataFrame:
    if d.empty:
        return d.assign(gruppe=pd.Series(dtype=object))
    d = d.assign(gruppe=d["markt"].map(lambda m: gruppe_von(cfg, m)))
    return d[d["gruppe"].notna()]


def woche_von(zeiten) -> pd.Series:
    b = pd.DatetimeIndex(zeiten).tz_convert(BERLIN)
    montag = (b.normalize() - pd.to_timedelta(b.dayofweek, unit="D"))
    return pd.Series(montag.strftime("%Y-%m-%d"), index=range(len(b)))


def positionen(df: pd.DataFrame, schwelle: float) -> pd.DataFrame:
    """+1 = kaufen, −1 = leerverkaufen, 0 = nichts tun – je Variante."""
    v = df["vol"]
    pos = pd.DataFrame(index=df.index)
    pos["gesamt_kaufen"] = (df["richtung"] == "steigt").astype(int)
    pos["gesamt_beide"] = pos["gesamt_kaufen"] - (df["richtung"] == "fällt").astype(int)
    pos["analog_kaufen"] = (df["e_analog"] >= schwelle * v).astype(int)
    pos["gbm_kaufen"] = (df["e_gbm"] >= schwelle * v).astype(int)
    pos["trend_kaufen"] = (df["e_basis2"] >= schwelle * v).astype(int)
    return pos


def handel(cfg: Konfiguration, df: pd.DataFrame, rendite: pd.Series, quelle: str) -> pd.DataFrame:
    """Ergebnis jedes einzelnen Trades -> Wochenbilanz je Markt und Variante."""
    if df.empty:
        return pd.DataFrame()
    einsatz = float(cfg.musterdepot["einsatz_pro_signal_eur"])
    schwelle = float(cfg.prognose["seitwaerts_anteil"])
    kosten = df["markt"].map(lambda m: cfg.kosten(cfg.markt(m)) if m in {x.id for x in cfg.maerkte} else 0.0)
    pos = positionen(df, schwelle)
    woche = woche_von(df["zeit"]).to_numpy()
    teile = []
    for var in pos.columns:
        p = pos[var].to_numpy()
        aktiv = p != 0
        if not aktiv.any():
            continue
        r = rendite.to_numpy()[aktiv]
        brutto = np.where(p[aktiv] > 0, einsatz * (np.exp(r) - 1.0), einsatz * (1.0 - np.exp(r)))
        teile.append(pd.DataFrame({
            "woche": woche[aktiv], "quelle": quelle, "markt": df["markt"].to_numpy()[aktiv], "variante": var,
            "trades": 1, "treffer": (brutto > 0).astype(int), "einsatz": einsatz,
            "gewinn_brutto": brutto, "gewinn_netto": brutto - einsatz * kosten.to_numpy()[aktiv],
        }))
    if not teile:
        return pd.DataFrame()
    t = pd.concat(teile)
    return t.groupby(["woche", "quelle", "markt", "variante"], as_index=False).sum(numeric_only=True)


def halten(cfg: Konfiguration, raster: Raster, wochen: list[str], quelle: str,
           maerkte: set[str] | None = None) -> pd.DataFrame:
    """Vergleich "einfach halten" – nur für Märkte/Firmen, für die es auch Vorschläge gab (maerkte)."""
    einsatz = float(cfg.musterdepot["einsatz_pro_signal_eur"])
    zeilen = []
    for w in wochen:
        a = pd.Timestamp(w, tz=BERLIN).tz_convert("UTC")
        b = a + pd.Timedelta(days=7)
        fenster = raster.preis[(raster.preis.index >= a) & (raster.preis.index <= b)]
        if len(fenster) < 2:
            continue
        for m in raster.maerkte:
            if maerkte is not None and m not in maerkte:
                continue
            s = fenster[m].dropna()
            if len(s) < 2 or s.iloc[0] <= 0:
                continue
            brutto = einsatz * (s.iloc[-1] / s.iloc[0] - 1.0)
            zeilen.append({"woche": w, "quelle": quelle, "markt": m, "variante": "halten", "trades": 1,
                           "treffer": int(brutto > 0), "einsatz": einsatz, "gewinn_brutto": brutto,
                           "gewinn_netto": brutto - einsatz * cfg.kosten(cfg.markt(m))})
    return pd.DataFrame(zeilen)


def aktualisiere_musterdepot(cfg: Konfiguration, db: Datenbank, raster: Raster | None) -> pd.DataFrame:
    """Berechnet die Wochenbilanzen neu (Backtest + live) und speichert sie."""
    teile = []
    bt = backtest_tabelle(db)
    if not bt.empty:
        bt = bt[bt["markt"].isin(cfg.ids)]
        bt = bt.dropna(subset=["ist"]).reset_index(drop=True)
        t = handel(cfg, bt, bt["ist"], "backtest")
        teile.append(t)
        if raster is not None:
            teile.append(halten(cfg, raster, sorted(woche_von(bt["zeit"]).unique()), "backtest", set(bt["markt"])))
    live = live_tabelle(db)
    if not live.empty:
        live = live[live["markt"].isin(cfg.ids)].reset_index(drop=True)
    if not live.empty:
        r = np.log(live["ausstiegspreis"] / live["livepreis"])
        r = r.where(np.isfinite(r) & live["livepreis"].gt(0) & live["ausstiegspreis"].gt(0), live["ist"])
        teile.append(handel(cfg, live, r, "live"))
        if raster is not None:
            teile.append(halten(cfg, raster, sorted(woche_von(live["zeit"]).unique()), "live", set(live["markt"])))
    teile = [t for t in teile if t is not None and not t.empty]
    gesamt = pd.concat(teile, ignore_index=True) if teile else pd.DataFrame()
    db.con.execute("DELETE FROM musterdepot")
    if not gesamt.empty:
        spalten = ["woche", "quelle", "markt", "variante", "trades", "treffer", "einsatz", "gewinn_brutto", "gewinn_netto"]
        db.con.executemany(
            f"INSERT OR REPLACE INTO musterdepot ({', '.join(spalten)}) VALUES ({', '.join('?' * len(spalten))})",
            [(z[0], z[1], z[2], z[3], int(z[4]), int(z[5]), float(z[6]), float(z[7]), float(z[8]))
             for z in gesamt[spalten].itertuples(index=False, name=None)])
    db.con.commit()
    return gesamt


# ---------------------------------------------------------------- Anzeige

def euro(x: float) -> str:
    return zahl(x, 2, vorzeichen=True) + " €"


def _tabelle(d: pd.DataFrame) -> list[list[str]]:
    zeilen = []
    for var, name in VARIANTEN.items():
        s = d[d["variante"] == var]
        trades = int(s["trades"].sum())
        if trades == 0:
            zeilen.append([name, "±0,00 €", "0", "–", "±0,00 €"])
            continue
        zeilen.append([name, euro(s["gewinn_netto"].sum()), zahl(trades, 0),
                       zahl(100 * s["treffer"].sum() / trades, 0) + " %", euro(s["gewinn_brutto"].sum())])
    return zeilen


def _wochen_text(w: str) -> str:
    a = pd.Timestamp(w)
    return f"KW {a.isocalendar().week} ({a.strftime('%d.%m.')}–{(a + pd.Timedelta(days=6)).strftime('%d.%m.%Y')})"


def _rueckblick_satz(bt: pd.DataFrame, gruppe: str, einsatz: float) -> str:
    g = bt[bt["variante"] == "gesamt_kaufen"]
    h = bt[bt["variante"] == "halten"]
    n_g = int(g["trades"].sum())
    wer = "je Markt" if gruppe == "markt" else "je Firma"
    vorne = f"{GRUPPEN[gruppe]} – Rückblick: "
    if n_g == 0:
        satz = (vorne + "Die Gesamtprognose hat im Testzeitraum praktisch nie „steigt“ gesagt – sie traut den "
                "Einzelmodellen zu Recht nicht (siehe „Wie gut ist die Prognose?“). Daher gab es keine Käufe. ")
    else:
        satz = (vorne + f"Hätte man jeden Kaufvorschlag der Gesamtprognose befolgt ({zahl(einsatz, 0)} € je Vorschlag, je eine Stunde), "
                f"{'wäre das 1 Kauf' if n_g == 1 else 'wären das ' + zahl(n_g, 0) + ' Käufe'} mit {euro(g['gewinn_netto'].sum())} nach Kosten gewesen. ")
    return satz + f"Einfach halten ({zahl(einsatz, 0)} € {wer}) hätte {euro(h['gewinn_netto'].sum())} gebracht."


def depot_dashboard(cfg: Konfiguration, db: Datenbank, jetzt: pd.Timestamp) -> dict | None:
    d = _mit_gruppe(cfg, db.tabelle("SELECT * FROM musterdepot"))
    if d.empty:
        return None
    einsatz = float(cfg.musterdepot["einsatz_pro_signal_eur"])
    spalten = ["Strategie", "Ergebnis nach Kosten", "Trades", "davon im Plus", "vor Kosten"]
    gruppen = [g for g in GRUPPEN if g in set(d["gruppe"])]
    mehrere = len(gruppen) > 1
    tabellen, texte = [], []

    def tabellen_fuer(titel: str, teil: pd.DataFrame) -> None:
        for gr in gruppen:
            t = teil[teil["gruppe"] == gr]
            if t.empty:
                continue
            tabellen.append({"titel": (f"{GRUPPEN[gr]}: " if mehrere else "") + titel, "spalten": spalten,
                             "zeilen": _tabelle(t), "gruppe": gr})

    aktuelle_woche = woche_von([jetzt]).iloc[0]
    live = d[d["quelle"] == "live"]
    if not live.empty:
        fertig = sorted(w for w in live["woche"].unique() if w < aktuelle_woche)
        if fertig:
            w = fertig[-1]
            tabellen_fuer("Live – letzte abgeschlossene Woche: " + _wochen_text(w), live[live["woche"] == w])
        if aktuelle_woche in set(live["woche"]):
            tabellen_fuer("Live – laufende Woche (bis jetzt)", live[live["woche"] == aktuelle_woche])
        if len(live["woche"].unique()) > 1:
            tabellen_fuer(f"Live – seit Start ({datum_text(pd.Timestamp(min(live['woche'])))})", live)
    bt = d[d["quelle"] == "backtest"]
    if not bt.empty:
        wochen = sorted(bt["woche"].unique())
        tabellen_fuer(f"Rückblick (Backtest): {len(wochen)} Wochen ab {datum_text(pd.Timestamp(wochen[0]))}", bt)
        for gr in gruppen:
            t = bt[bt["gruppe"] == gr]
            if not t.empty:
                texte.append(_rueckblick_satz(t, gr, einsatz))
        einzel = []
        for var in ("analog_kaufen", "gbm_kaufen", "trend_kaufen"):
            s = bt[bt["variante"] == var]
            if s["trades"].sum():
                einzel.append(f"{EINZEL[var]}: {euro(s['gewinn_netto'].sum())} bei {zahl(s['trades'].sum(), 0)} {'Kauf' if s['trades'].sum() == 1 else 'Käufen'}")
        if einzel:
            texte.append("Wer stattdessen jedem Kaufsignal eines Einzelmodells gefolgt wäre"
                         + (" (Märkte und Firmen zusammen)" if mehrere else "") + ": " + "; ".join(einzel) + " (nach Kosten).")
    # Verlauf: kumuliertes Ergebnis nach Kosten je Woche (Backtest, danach live)
    verlauf = None
    alle = pd.concat([bt, live[~live["woche"].isin(set(bt["woche"]))] if not live.empty else live])
    if not alle.empty:
        wochen = sorted(alle["woche"].unique())
        x = [int(pd.Timestamp(w).value // 10**6) for w in wochen]
        serien = []
        for var in ("halten", "gesamt_kaufen", "gesamt_beide", "analog_kaufen", "gbm_kaufen", "trend_kaufen"):
            s = alle[alle["variante"] == var].groupby("woche")["gewinn_netto"].sum().reindex(wochen).fillna(0.0).cumsum()
            farbe, gestrichelt = FARBEN[var]
            serien.append({"name": VARIANTEN[var], "werte": [round(float(v), 2) for v in s],
                           "farbe": farbe, "gestrichelt": gestrichelt})
        wer = "alle Märkte und Firmen zusammen" if mehrere else "alle Märkte zusammen"
        verlauf = {"titel": f"Kumuliertes Ergebnis nach Kosten in € (je Woche, {wer})",
                   "x": x, "serien": serien, "referenz": 0, "referenz_name": "±0 €", "stellen": 0}
    typnamen = {"index": "Indizes", "etf": "ETFs", "aktie": "Aktien/Firmen", "devisen": "Devisen", "rohstoff": "Rohstoffe", "krypto": "Krypto"}
    kosten = ", ".join(f"{typnamen.get(t, t)} {zahl(v, 2)} %" for t, v in cfg.musterdepot["kosten_prozent"].items())
    hinweise = [
        "Strategien: „Gesamtprognose: kaufen“ = bei jeder Prognose „steigt“ kaufen; „+ leerverkaufen“ = zusätzlich bei „fällt“ auf fallende Kurse setzen; "
        "„Modell A/B/Trend: kaufen“ = jedem Kaufsignal eines Einzelmodells folgen (erwartete Änderung mindestens ¼ der üblichen Stundenschwankung).",
        f"Regeln: {zahl(einsatz, 0)} € je Vorschlag für genau eine Stunde. Einstieg zum Kurs bei der Prognose, Ausstieg zum Kurs eine Stunde später. "
        f"Kosten je Kauf + Verkauf: {kosten}. Steuern, Mindestgebühren und Leihgebühren für Leerverkäufe sind nicht enthalten.",
        f"„Einfach halten“ legt je Markt bzw. je Firma {zahl(einsatz, 0)} € für die ganze Woche an (Montag bis Sonntag) – das ist der Vergleich, den jede Strategie schlagen müsste.",
        "Das Musterdepot ist eine Rechnung, kein echtes Depot. Schätzung, keine Anlageberatung.",
    ]
    if any(m.ist_firma for m in cfg.maerkte):
        hinweise.insert(2, "Märkte und Firmen werden getrennt ausgewiesen, aber nach denselben Regeln gerechnet. "
                           "Eine Firma zählt hier erst mit (auch bei „einfach halten“), wenn es für sie Prognosen gibt.")
    return {"texte": texte, "tabellen": tabellen, "verlauf": verlauf, "hinweise": hinweise}


def _bericht_zeilen(woche: pd.DataFrame, gruppe: str) -> list[str]:
    zeilen = []
    for var in ("gesamt_kaufen", "gesamt_beide", "analog_kaufen", "gbm_kaufen", "trend_kaufen", "halten"):
        s = woche[woche["variante"] == var]
        n = int(s["trades"].sum())
        name = VARIANTEN[var]
        if n == 0:
            zeilen.append(f"• {name}: keine Käufe")
        elif var == "halten":
            wer = ("Markt" if n == 1 else "Märkte") if gruppe == "markt" else ("Firma" if n == 1 else "Firmen")
            zeilen.append(f"• {name}: {euro(s['gewinn_netto'].sum())} ({n} {wer}, davon {int(s['treffer'].sum())} im Plus)")
        else:
            zeilen.append(f"• {name}: {euro(s['gewinn_netto'].sum())} ({n} {'Trade' if n == 1 else 'Trades'}, "
                          f"{zahl(100 * s['treffer'].sum() / n, 0)} % im Plus)")
    return zeilen


def wochenbericht_text(cfg: Konfiguration, db: Datenbank, jetzt: pd.Timestamp) -> tuple[str, str] | None:
    """Titel + Text für den wöchentlichen Push (Sonntag) – über die gerade zu Ende gehende Woche.

    Märkte und Firmen stehen als eigene Blöcke darin; der Titel nennt die Summe.
    """
    d = _mit_gruppe(cfg, db.tabelle("SELECT * FROM musterdepot WHERE quelle = 'live'"))
    w = woche_von([jetzt]).iloc[0]
    woche = d[d["woche"] == w] if not d.empty else d
    quelle = "live"
    if woche.empty:
        bt = _mit_gruppe(cfg, db.tabelle("SELECT * FROM musterdepot WHERE quelle = 'backtest'"))
        if bt.empty:
            return None
        w = sorted(bt["woche"].unique())[-1]
        woche = bt[bt["woche"] == w]
        quelle = "Backtest"
    firmen_da = any(m.ist_firma for m in cfg.maerkte)
    bloecke = []
    for gr in GRUPPEN:
        teil = woche[woche["gruppe"] == gr]
        if gr == "firma" and not firmen_da:
            continue
        kopf = f"{GRUPPEN[gr]}:" if firmen_da else ""
        if gr == "firma" and teil.empty:
            bloecke.append(f"{kopf}\n• noch keine Daten in dieser Woche")
            continue
        bloecke.append("\n".join(([kopf] if kopf else []) + _bericht_zeilen(teil, gr)))
    g = woche[woche["variante"] == "gesamt_kaufen"]
    kw = _wochen_text(w).split(" (")[0]
    if int(g["trades"].sum()) == 0:
        titel = f"📊 Musterdepot {kw}: keine Kaufvorschläge"
    else:
        titel = f"📊 Musterdepot {kw}: {euro(g['gewinn_netto'].sum())} mit allen Kaufvorschlägen"
    text = (f"Was wäre diese Woche passiert, wenn man allen Vorschlägen gefolgt wäre? ({quelle}, nach Kosten, "
            f"{zahl(float(cfg.musterdepot['einsatz_pro_signal_eur']), 0)} € je Vorschlag)\n\n" + "\n\n".join(bloecke) +
            "\n\nSchätzung, keine Anlageberatung.")
    return titel, text
