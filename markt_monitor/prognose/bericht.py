"""Backtest-Ergebnisse als Text (python -m markt_monitor backtest)."""
from __future__ import annotations

from ..config import Konfiguration
from ..daten.speicher import Datenbank
from ..zeit import datum_text, zahl
from .auswertung import MODELLE, backtest_tabelle, kennzahlen
from .guete import URTEIL_TEXT


def _q(n: int, q: float | None) -> str:
    return "    –    " if not n or q is None else f"{zahl(100 * q, 1):>5} % ({n})"


def backtest_text(cfg: Konfiguration, db: Datenbank) -> str:
    bt = backtest_tabelle(db)
    if bt.empty:
        return "Noch kein Backtest vorhanden. Erst 'python -m markt_monitor train' ausführen."
    schwelle = float(cfg.prognose["seitwaerts_anteil"])
    zeilen = [f"Walk-forward-Backtest {datum_text(bt['zeit'].min())} bis {datum_text(bt['zeit'].max())} "
              f"(wöchentlich neu trainiert, nur damals bekannte Daten)", ""]
    kopf = f"{'Markt':<12}{'n':>6}  {'Richtung richtig':>17}  {'Trend richtig':>15}  " + \
        "".join(f"{n.split(' (')[0][:14]:>16}" for n in MODELLE.values()) + f"  {'80%-Spanne':>10}  {'b1-Spanne':>9}  Urteil"
    zeilen.append("Ø Fehler je Modell in % (kleiner = besser):")
    zeilen.append(kopf)
    gruppen = [(m.name, bt[bt["markt"] == m.id]) for m in cfg.hauptmaerkte]
    if cfg.firmen:
        gruppen.append(("ALLE MÄRKTE", bt[bt["markt"].isin([m.id for m in cfg.hauptmaerkte])]))
        gruppen += [(m.name, bt[bt["markt"] == m.id]) for m in cfg.firmen]
        gruppen.append(("ALLE FIRMEN", bt[bt["markt"].isin([m.id for m in cfg.firmen])]))
    gruppen.append(("ALLE", bt))
    for name, d in gruppen:
        if d.empty:
            continue
        k = kennzahlen(d, schwelle)
        zeilen.append(
            f"{name[:11]:<12}{k.n:>6}  {_q(k.richtung_n, k.richtung_quote):>17}  {_q(k.trend_n, k.trend_quote):>15}  "
            + "".join(f"{zahl(100 * k.fehler[s], 4):>16}" for s in MODELLE)
            + f"  {zahl(100 * (k.abdeckung or 0), 1):>8} %  {zahl(100 * (k.abdeckung_b1 or 0), 1):>7} %  {URTEIL_TEXT[k.urteil]} (t = {zahl(k.t_wert, 1)})"
        )
    zeilen += ["", "Richtung richtig = Trefferquote der Prognosen „steigt“/„fällt“ (in Klammern: Anzahl), 50 % = Münzwurf.",
               "Urteil vergleicht den Ø Fehler der Gesamtprognose mit „Kurs bleibt gleich“ (gepaarter t-Test)."]
    return "\n".join(zeilen)
