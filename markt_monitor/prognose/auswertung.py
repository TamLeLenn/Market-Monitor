"""Wie gut waren die Prognosen? – Kennzahlen für Backtest und Live-Betrieb.

- Richtung richtig: Von allen Prognosen "steigt" bzw. "fällt": Wie oft ging
  der Kurs tatsächlich in diese Richtung? (Münzwurf = 50 %)
- Ø Fehler: durchschnittlicher Abstand zwischen erwarteter und tatsächlicher
  Änderung in Prozentpunkten. Vergleich: "Kurs bleibt gleich" (Fehler = |Änderung|).
- In 80-%-Spanne: Wie oft lag der tatsächliche Kurs in der angegebenen Spanne?
  Sollte bei etwa 80 % liegen – deutlich mehr = Spanne zu breit, weniger = zu schmal.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..daten.speicher import Datenbank, aus_ts, ts
from ..raster import Raster
from ..zeit import STUNDE

MODELLE = {
    "e_ensemble": "Gesamtprognose",
    "e_analog": "Modell A (ähnliche Situationen)",
    "e_gbm": "Modell B (LightGBM)",
    "e_basis2": "Trend setzt sich fort",
    "e_basis1": "Kurs bleibt gleich",
}


@dataclass
class Kennzahlen:
    n: int
    richtung_n: int
    richtung_quote: float | None
    trend_n: int
    trend_quote: float | None
    fehler: dict                 # Ø absoluter Fehler je Modell (log-Rendite ≈ Anteil)
    abdeckung: float | None
    abdeckung_b1: float | None
    urteil: str                  # besser | schlechter | gleich
    t_wert: float


def _richtung_aus_erwartung(e: pd.Series, vol: pd.Series, schwelle: float) -> pd.Series:
    return pd.Series(np.where(e >= schwelle * vol, "steigt", np.where(e <= -schwelle * vol, "fällt", "seitwärts")),
                     index=e.index)


def _treffer(richtung: pd.Series, ist: pd.Series) -> tuple[int, float | None]:
    mit = richtung.isin(["steigt", "fällt"])
    n = int(mit.sum())
    if n == 0:
        return 0, None
    ok = ((richtung == "steigt") & (ist > 0)) | ((richtung == "fällt") & (ist < 0))
    return n, float(ok[mit].mean())


def kennzahlen(df: pd.DataFrame, schwelle: float = 0.25) -> Kennzahlen:
    d = df.dropna(subset=["ist"])
    ist = d["ist"]
    n = len(d)
    fehler = {k: float((ist - d[k].fillna(0.0)).abs().mean()) if n else float("nan") for k in MODELLE}
    rn, rq = _treffer(d["richtung"], ist)
    tn, tq = _treffer(_richtung_aus_erwartung(d["e_basis2"].fillna(0.0), d["vol"], schwelle), ist)
    abd = float(((ist >= d["unten"]) & (ist <= d["oben"])).mean()) if n else None
    abd1 = float(((ist >= d["unten_b1"]) & (ist <= d["oben_b1"])).mean()) if n else None
    # Gepaarter Vergleich mit "Kurs bleibt gleich": ist der Unterschied echt oder Zufall?
    diff = (ist - d["e_ensemble"].fillna(0.0)).abs() - ist.abs()
    t = 0.0
    if n >= 30 and diff.std() > 0:
        t = float(diff.mean() / (diff.std() / np.sqrt(n)))
    urteil = "gleich"
    if n >= 30:
        verhaeltnis = fehler["e_ensemble"] / fehler["e_basis1"] if fehler["e_basis1"] > 0 else 1.0
        if t < -2 and verhaeltnis < 0.995:
            urteil = "besser"
        elif t > 2 and verhaeltnis > 1.005:
            urteil = "schlechter"
    return Kennzahlen(n, rn, rq, tn, tq, fehler, abd, abd1, urteil, t)


# ---------------------------------------------------------------- Live-Prognosen auswerten

def werte_live_aus(db: Datenbank, raster: Raster, livepreise: dict[str, float], spaetestens_stunden: int = 6) -> int:
    """Trägt bei früheren Live-Prognosen das tatsächliche Ergebnis ein.

    ist            = tatsächliche Änderung H -> H+1 (gleiche Definition wie im Backtest)
    ausstiegspreis = Kurs beim nächsten Lauf (für das Musterdepot)
    """
    jetzt_h = raster.zeiten[-1]
    ziel = raster.ziel()
    offen = db.tabelle("SELECT zeit, markt, ausstiegspreis FROM prognosen WHERE ausgewertet = 0")
    fertig = 0
    for z in offen.itertuples():
        h = aus_ts(z.zeit)
        if h + STUNDE > jetzt_h or z.markt not in ziel.columns:
            continue
        ausstieg = z.ausstiegspreis
        if ausstieg is None or (isinstance(ausstieg, float) and np.isnan(ausstieg)):
            if h + STUNDE == jetzt_h and livepreise.get(z.markt):
                ausstieg = float(livepreise[z.markt])
            elif h + STUNDE in raster.preis.index:
                ausstieg = float(raster.preis.at[h + STUNDE, z.markt])
        ist = ziel.at[h, z.markt] if h in ziel.index else np.nan
        if np.isfinite(ist):
            db.con.execute("UPDATE prognosen SET ist = ?, ausstiegspreis = ?, ausgewertet = 1 WHERE zeit = ? AND markt = ?",
                           (float(ist), ausstieg, z.zeit, z.markt))
            fertig += 1
        elif h + pd.Timedelta(hours=spaetestens_stunden) <= jetzt_h:
            # keine neuen Kurse gekommen (z. B. Datenlücke) -> nicht wertbar
            db.con.execute("UPDATE prognosen SET ausstiegspreis = ?, ausgewertet = 1 WHERE zeit = ? AND markt = ?",
                           (ausstieg, z.zeit, z.markt))
        else:
            db.con.execute("UPDATE prognosen SET ausstiegspreis = ? WHERE zeit = ? AND markt = ?",
                           (ausstieg, z.zeit, z.markt))
    db.con.commit()
    return fertig


def live_tabelle(db: Datenbank) -> pd.DataFrame:
    df = db.tabelle("SELECT * FROM prognosen WHERE ausgewertet = 1 AND ist IS NOT NULL ORDER BY zeit")
    if not df.empty:
        df["zeit"] = pd.to_datetime(df["zeit"], unit="s", utc=True)
    return df


def backtest_tabelle(db: Datenbank) -> pd.DataFrame:
    df = db.tabelle("SELECT * FROM backtest ORDER BY zeit")
    if not df.empty:
        df["zeit"] = pd.to_datetime(df["zeit"], unit="s", utc=True)
    return df


def speichere_backtest(db: Datenbank, bt: pd.DataFrame) -> None:
    db.con.execute("DELETE FROM backtest")
    if not bt.empty:
        d = bt.copy()
        d["zeit"] = [ts(t) for t in d["zeit"]]
        spalten = ["zeit", "markt", "vol", "e_ensemble", "e_analog", "e_gbm", "e_basis1", "e_basis2",
                   "unten", "oben", "unten_b1", "oben_b1", "richtung", "sicherheit", "ist"]
        werte = [tuple(None if (isinstance(v, float) and not np.isfinite(v)) else v for v in zeile)
                 for zeile in d[spalten].itertuples(index=False, name=None)]
        db.con.executemany(f"INSERT OR REPLACE INTO backtest ({', '.join(spalten)}) VALUES ({', '.join('?' * len(spalten))})", werte)
    db.con.commit()
