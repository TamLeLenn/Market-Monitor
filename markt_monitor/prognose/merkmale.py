"""Merkmale (Eingaben) für die Prognose – nur aus Daten, die zur Zeit H bekannt waren.

Säule a – eigene Entwicklung: Renditen über 1/3/6/24 Std., Abstand zu gleitenden
           Durchschnitten (Momentum), aktuelle Schwankung, Uhrzeit, Wochentag.
Säule b – andere Märkte: deren letzte Stundenrenditen (auch 1–2 Std. verzögert),
           6- und 24-Std.-Renditen, gleitende Korrelation mit dem Zielmarkt.
Säule c – Muster für die Analog-Suche: die letzten L Stunden aller Märkte, normiert.

"Andere Märkte" sind immer nur die großen Märkte (DAX, S&P 500, …), nie die
Firmen: Eine Firma lernt also z. B. aus dem S&P 500, aber die Prognose des
S&P 500 ändert sich nicht, wenn Firmen hinzukommen oder wegfallen.

Alle Renditen werden durch die übliche Stundenschwankung des jeweiligen Marktes
geteilt ("normiert"), damit ruhige und unruhige Phasen vergleichbar sind.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..raster import Raster, frischer
from ..zeit import BERLIN

KAPPE = 8.0


@dataclass
class Grundlagen:
    raster: Raster
    r0: pd.DataFrame        # log-Renditen, 0 wenn keine neue Kerze
    vol: pd.DataFrame       # übliche Stundenschwankung (vorwärts aufgefüllt)
    vol_ziel: pd.DataFrame  # erwartete Schwankung der NÄCHSTEN Stunde (berücksichtigt die Uhrzeit)
    logp: pd.DataFrame
    z: pd.DataFrame         # normierte Stundenrendite
    korr: dict              # (m, k) -> gleitende 30-Tage-Korrelation (k = großer Markt)
    start: pd.Timestamp     # ab hier haben alle großen Märkte Daten + Schwankung
    haupt: list             # große Märkte (Eingaben für alle)

    def start_fuer(self, m: str) -> pd.Timestamp:
        """Ab hier hat Markt m (und alle großen Märkte) Daten + Schwankung – z. B. bei einem jungen Börsengang später."""
        eigen = self.vol[m].first_valid_index()
        return self.start if eigen is None else max(self.start, eigen)


def grundlagen(raster: Raster) -> Grundlagen:
    r0 = raster.rendite.fillna(0.0)
    vol = raster.vol.ffill()
    vol = vol.where(vol > 1e-6)
    logp = np.log(raster.preis)
    z = (r0 / vol).clip(-KAPPE, KAPPE).fillna(0.0)
    korr = {}
    maerkte = list(raster.preis.columns)
    haupt = raster.hauptmaerkte
    r = raster.rendite.where(~raster.erste_stunde)
    for i, a in enumerate(maerkte):
        for b in maerkte[i + 1:]:
            if a not in haupt and b not in haupt:
                continue                       # Firma mit Firma wird nie gebraucht
            beide = r[a].notna() & r[b].notna()
            c = r[a].where(beide).rolling("30D", min_periods=20).corr(r[b].where(beide))
            c = c.clip(-1, 1).ffill()
            korr[(a, b)] = korr[(b, a)] = c
    erste_gueltige = [vol[m].first_valid_index() for m in haupt]
    start = max(t for t in erste_gueltige if t is not None)
    vol_ziel = vol * tageszeit_faktor(raster, vol)
    return Grundlagen(raster, r0, vol, vol_ziel, logp, z, korr, start, haupt)


def tageszeit_faktor(raster: Raster, vol: pd.DataFrame, tage: int = 60, vorwissen: float = 10.0) -> pd.DataFrame:
    """Wie unruhig ist die kommende Stunde (H -> H+1) typischerweise, verglichen mit dem Durchschnitt?

    Beispiel DAX: Um 15:30 Uhr (Eröffnung in New York) schwankt er deutlich stärker
    als mittags. Gerechnet wird je Uhrzeit (UTC) aus den letzten `tage` Werten –
    nur aus Stunden, die zur Zeit H schon vorbei waren. Wenige Daten -> Faktor nahe 1.
    """
    zeiten = raster.zeiten
    stunde_jetzt = zeiten.hour.to_numpy()
    ziel_stunde = (stunde_jetzt + 1) % 24
    faktoren = {}
    for m in raster.preis.columns:
        r = raster.rendite[m].where(~raster.erste_stunde[m])
        z2 = ((r / vol[m].shift(1)) ** 2).clip(upper=KAPPE ** 2)
        tabelle = np.full((len(zeiten), 24), np.nan)
        for h in range(24):
            s = z2[(stunde_jetzt == h)].dropna()
            if s.empty:
                continue
            summe = s.rolling(tage, min_periods=1).sum()
            anzahl = s.rolling(tage, min_periods=1).count()
            wert = np.sqrt((summe + vorwissen) / (anzahl + vorwissen))
            tabelle[:, h] = wert.reindex(zeiten).ffill().to_numpy()
        f = tabelle[np.arange(len(zeiten)), ziel_stunde]
        faktoren[m] = np.where(np.isfinite(f), f, 1.0)
    return pd.DataFrame(faktoren, index=zeiten).clip(0.4, 3.0)


def _norm_rendite(g: Grundlagen, m: str, stunden: int) -> pd.Series:
    return ((g.logp[m] - g.logp[m].shift(stunden)) / (g.vol[m] * np.sqrt(stunden))).clip(-KAPPE, KAPPE)


def merkmale(g: Grundlagen, m: str) -> pd.DataFrame:
    """Merkmals-Tabelle für Zielmarkt m (Zeile = Rasterzeit H)."""
    f: dict[str, pd.Series] = {}
    v = g.vol[m]
    # --- Säule a: eigene Entwicklung ---
    f["eigen_r1"] = g.z[m]
    f["eigen_r1_vorher"] = g.z[m].shift(1)
    for k in (3, 6, 24):
        f[f"eigen_r{k}"] = _norm_rendite(g, m, k)
    for n in (8, 24, 72):
        f[f"eigen_abstand_ma{n}"] = ((g.logp[m] - g.logp[m].rolling(n, min_periods=1).mean()) / v).clip(-15, 15)
    kurz = g.raster.rendite[m].rolling(24, min_periods=4).std()
    f["eigen_vol_verhaeltnis"] = (kurz / v).clip(0, 6)
    f["eigen_vol_niveau"] = np.log(v)
    f["eigen_tageszeit_faktor"] = g.vol_ziel[m] / v
    zeiten_b = g.raster.zeiten.tz_convert(BERLIN)
    f["zeit_stunde"] = pd.Series(zeiten_b.hour, index=g.raster.zeiten)
    f["zeit_wochentag"] = pd.Series(zeiten_b.dayofweek, index=g.raster.zeiten)
    erste = g.raster.erste_stunde[m]
    gruppe = erste.cumsum()
    f["zeit_seit_beginn"] = gruppe.groupby(gruppe).cumcount().clip(0, 48).astype(float)
    # --- Säule b: andere (große) Märkte ---
    for k in g.haupt:
        if k == m:
            continue
        v = frischer(g.raster, k, m)   # nur Kurse verwenden, die VOR dem letzten Kurs von m feststanden
        f[f"{k}_r1"] = g.z[k].shift(v)
        f[f"{k}_r1_l1"] = g.z[k].shift(1 + v)
        f[f"{k}_r1_l2"] = g.z[k].shift(2 + v)
        f[f"{k}_r6"] = _norm_rendite(g, k, 6).shift(v)
        f[f"{k}_r24"] = _norm_rendite(g, k, 24).shift(v)
        f[f"{k}_korr"] = g.korr[(m, k)].shift(v)
    return pd.DataFrame(f, index=g.raster.zeiten)


def ziel_normiert(g: Grundlagen, m: str) -> pd.Series:
    """Tatsächliche Rendite H -> H+1, geteilt durch die für diese Stunde erwartete Schwankung."""
    return (g.raster.ziel()[m] / g.vol_ziel[m]).clip(-KAPPE, KAPPE)


def muster(g: Grundlagen, m: str, laenge: int, gewicht_eigen: float = 1.5) -> np.ndarray:
    """Muster für die Analog-Suche: die letzten `laenge` normierten Stundenrenditen aller Märkte.

    Der Zielmarkt selbst zählt etwas stärker (gewicht_eigen). Firmen sehen nur sich selbst
    und die großen Märkte.
    """
    teile = []
    for k in [k for k in g.z.columns if k in g.haupt or k == m]:
        w = gewicht_eigen if k == m else 1.0
        v = frischer(g.raster, k, m)
        for l in range(laenge):
            teile.append((g.z[k].shift(l + v).fillna(0.0).clip(-5, 5) * w).to_numpy())
    return np.column_stack(teile).astype(np.float32)
