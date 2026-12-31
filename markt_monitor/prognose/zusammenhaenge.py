"""Vorlaufeffekte: Läuft ein Markt einem anderen zeitlich voraus? – statistisch geprüft.

Geprüft wird jede Kombination "A bewegt sich -> B folgt":
- Abstand 1, 2, 3 Std.: Sagt die Stundenänderung von A die NÄCHSTE Stunde von B voraus?
- "seit Schluss": Sagt das, was A getan hat, während B geschlossen war, die
  Eröffnung von B voraus? (z. B. Wall Street am Abend -> DAX am nächsten Morgen)

Test: Korrelation nach Pearson mit p-Wert. Weil sehr viele Kombinationen
geprüft werden, würden rein zufällig einige "auffallen". Deshalb gilt die
strenge Bonferroni-Korrektur: signifikant nur, wenn p < 0,05 / Anzahl Tests.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ..config import Konfiguration
from ..raster import frischer
from ..zeit import zahl
from .merkmale import Grundlagen, ziel_normiert

MIN_PUNKTE = 200


def _test(x: pd.Series, y: pd.Series):
    ok = x.notna() & y.notna() & np.isfinite(x) & np.isfinite(y)
    n = int(ok.sum())
    if n < MIN_PUNKTE or x[ok].std() == 0 or y[ok].std() == 0:
        return None
    r, p = stats.pearsonr(x[ok].to_numpy(), y[ok].to_numpy())
    return float(r), float(p), n


def vorlauf_tests(g: Grundlagen) -> pd.DataFrame:
    raster = g.raster
    maerkte = raster.vergleichsmaerkte   # bei wenigen Werten alle, sonst nur die großen Märkte
    ergebnisse = []
    sauber = {k: g.z[k].where(raster.neu[k] & ~raster.erste_stunde[k]) for k in maerkte}
    for b in maerkte:
        y = ziel_normiert(g, b)
        # Eröffnungen von B: erste Stunde nach einer Handelspause
        erste = raster.erste_stunde[b]
        hat_eroeffnungen = bool(erste.sum() >= MIN_PUNKTE)
        if hat_eroeffnungen:
            neu_b = raster.neu[b]
            letzte_neu_zeit = pd.Series(np.where(neu_b, np.arange(len(neu_b)), np.nan), index=raster.zeiten).ffill().shift(1)
            pos = np.flatnonzero(erste.to_numpy())
            # A darf nur bis zur Eröffnung von B zählen: B's erste Kerze beginnt eine Stunde
            # (plus ggf. 30 Min. Versatz) vor ihrem Bekanntwerden
            ende_versatz = 1 + int(np.ceil(raster.stand_minuten.get(b, 0) / 60))
            vorher = letzte_neu_zeit.iloc[pos].to_numpy()
            y_er = (raster.rendite[b].iloc[pos] / g.vol[b].shift(1).iloc[pos]).clip(-12, 12)
        for a in maerkte:
            if a == b:
                continue
            v = frischer(raster, a, b)
            for abstand in (1, 2, 3):
                x = sauber[a].shift(abstand - 1 + v)
                t = _test(x, y)
                if t:
                    ergebnisse.append((a, b, f"{abstand} Std.", abstand, *t))
            if hat_eroeffnungen:
                gueltig = np.isfinite(vorher)
                p_idx = pos[gueltig]
                v_idx = vorher[gueltig].astype(int)
                logp_a = g.logp[a].to_numpy()
                e_idx = p_idx - ende_versatz
                x = (logp_a[e_idx] - logp_a[v_idx]) / g.vol[a].to_numpy()[e_idx]
                t = _test(pd.Series(x), pd.Series(y_er.to_numpy()[gueltig]))
                if t:
                    ergebnisse.append((a, b, "seit Schluss", 0, *t))
    df = pd.DataFrame(ergebnisse, columns=["fuehrend", "folgend", "abstand", "stunden", "r", "p", "n"])
    if df.empty:
        return df
    df["tests"] = len(df)
    df["signifikant"] = df["p"] < 0.05 / len(df)
    return df.sort_values("r", key=lambda s: -s.abs()).reset_index(drop=True)


def p_text(p: float) -> str:
    return "< 0,0001" if p < 0.0001 else zahl(p, 4)


def vorlauf_dashboard(cfg: Konfiguration, df: pd.DataFrame, max_zeilen: int = 15) -> dict:
    namen = {m.id: m.name for m in cfg.maerkte}
    if df.empty:
        return {"texte": ["Zu wenige Daten für die Prüfung."], "spalten": [], "zeilen": []}
    sig = df[df["signifikant"]]
    tests = int(df["tests"].iloc[0])
    schwelle = 0.05 / tests
    texte = [
        f"Geprüft wurden {tests} Kombinationen (jeder Markt gegen jeden, Abstand 1–3 Stunden sowie "
        f"„seit Schluss“ = was ein Markt tat, während der andere geschlossen war). Signifikant ist ein Effekt nur, "
        f"wenn der p-Wert kleiner als {zahl(schwelle * 100, 3)} % ist (Bonferroni-Korrektur: 5 % geteilt durch die Zahl der Tests), "
        f"damit nicht zufällige Treffer als Zusammenhang erscheinen.",
        f"Ergebnis: {len(sig)} von {tests} Kombinationen sind signifikant"
        + (f", davon {int((sig['abstand'] != 'seit Schluss').sum())} mit echtem Stunden-Vorlauf." if len(sig) else "."),
        "Korrelation: +1 = B folgt A immer in die gleiche Richtung, −1 = immer entgegengesetzt, 0 = kein Zusammenhang. "
        "Werte unter 0,1 sind auch bei Signifikanz kaum zum Handeln brauchbar.",
    ]
    zeilen = []
    for _, z in sig.head(max_zeilen).iterrows():
        zeilen.append([
            f"{namen.get(z['fuehrend'], z['fuehrend'])} → {namen.get(z['folgend'], z['folgend'])}",
            zahl(z["r"], 2, vorzeichen=True),
            "Eröffnung nach Pause" if z["abstand"] == "seit Schluss" else z["abstand"] + " später",
            zahl(z["n"], 0),
            p_text(z["p"]),
        ])
    if len(sig) and not (sig["abstand"] != "seit Schluss").any():
        texte.append("Echte Stunden-Vorläufe (ein Markt bewegt sich, ein anderer folgt in der nächsten Stunde) gibt es nicht – "
                     "nur Eröffnungen nach einer Pause folgen dem, was andere Märkte inzwischen getan haben. Das passt dazu, "
                     "dass sich die Richtung der nächsten Stunde nicht vorhersagen lässt.")
    return {"texte": texte,
            "spalten": ["A → B (B folgt A)", "Korrelation", "Wann folgt B?", "Datenpunkte", "p-Wert"],
            "zeilen": zeilen}
