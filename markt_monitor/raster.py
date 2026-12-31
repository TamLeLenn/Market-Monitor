"""Gemeinsames Stundenraster aller Märkte – ohne Blick in die Zukunft.

Problem: Die Stundenkerzen der Märkte beginnen zu unterschiedlichen Zeiten
(US-Börsen um :30, Europa/Asien um :00), und geschlossene Märkte haben gar
keine Kerzen. Lösung: Für jede volle Stunde H (UTC) wird je Markt der letzte
Kurs genommen, der zu H schon feststand. Eine Kerze gilt erst ab
"Kerzenbeginn + 1 Std." als bekannt (das ist nie früher als ihr echtes Ende).
So kann keine Rechnung versehentlich einen späteren Kurs sehen.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import Konfiguration
from .daten.speicher import Datenbank
from .kalender import _ns, kalender
from .zeit import STUNDE

PAUSE_FUER_LUECKE = pd.Timedelta(hours=2)  # längere Kerzen-Abstände gelten als Handelspause
ALLE_VERGLEICHEN_BIS = 10                   # bis zu so vielen Werten zeigen Übersichten alle (auch Firmen)


@dataclass
class Raster:
    zeiten: pd.DatetimeIndex
    preis: pd.DataFrame            # bekannter Kurs zur Zeit H
    neu: pd.DataFrame              # in (H-1, H] ist mindestens eine neue Kerze bekannt geworden
    erste_stunde: pd.DataFrame     # darunter war die erste Kerze nach einer Handelspause
    prognose_moeglich: pd.DataFrame  # zu H darf eine Prognose für H -> H+1 erstellt werden
    rendite: pd.DataFrame          # log-Rendite H-1 -> H (NaN, wenn keine neue Kerze)
    vol: pd.DataFrame              # übliche Stundenschwankung bis einschließlich H (ohne Lücken)
    # Wie viele Minuten vor H stammt der bekannte Kurs? (US-Kerzen enden um :30 -> 30, sonst 0)
    stand_minuten: dict = field(default_factory=dict)
    # Die großen Märkte (ohne Firmen). Nur sie dienen als Eingabe für andere Märkte. None = alle.
    haupt: list | None = None

    @property
    def maerkte(self) -> list[str]:
        return list(self.preis.columns)

    @property
    def hauptmaerkte(self) -> list[str]:
        return [m for m in self.preis.columns if self.haupt is None or m in self.haupt]

    @property
    def vergleichsmaerkte(self) -> list[str]:
        """Für Übersichten (Korrelation, Vorlaufeffekte): bei wenigen Werten alle, sonst nur die großen Märkte."""
        return self.maerkte if len(self.maerkte) <= ALLE_VERGLEICHEN_BIS else self.hauptmaerkte

    def ziel(self) -> pd.DataFrame:
        """Tatsächliche log-Rendite H -> H+1 (nur wo eine Prognose sinnvoll war und Daten kamen)."""
        y = np.log(self.preis).shift(-1) - np.log(self.preis)
        gueltig = self.prognose_moeglich & self.neu.shift(-1, fill_value=False) & ~self.erste_stunde.shift(-1, fill_value=False)
        return y.where(gueltig)


def baue_raster(
    kurse: dict[str, pd.DataFrame],
    kalender_codes: dict[str, str],
    bis: pd.Timestamp,
    vol_tage: int = 30,
) -> Raster:
    nicht_leer = {m: df for m, df in kurse.items() if df is not None and not df.empty}
    if not nicht_leer:
        raise ValueError("Keine Kursdaten vorhanden.")
    start = min(df.index[0] for df in nicht_leer.values()).ceil("h") + STUNDE
    ende = bis.floor("h")
    zeiten = pd.date_range(start, ende, freq="h", tz="UTC")
    z_ns = _ns(zeiten)

    preis, neu, erste, moeglich, stand = {}, {}, {}, {}, {}
    for m in kurse:
        df = nicht_leer.get(m)
        kal = kalender(kalender_codes[m], bis)
        moeglich[m] = kal.prognose_moeglich_array(z_ns)
        if df is None:
            preis[m] = pd.Series(np.nan, index=zeiten)
            neu[m] = np.zeros(len(zeiten), dtype=bool)
            erste[m] = np.zeros(len(zeiten), dtype=bool)
            stand[m] = 0
            continue
        df = df[~df.index.duplicated(keep="last")].sort_index()
        stand[m] = int((60 - pd.Series(df.index.minute).mode().iloc[0]) % 60)
        bekannt_ab = df.index + STUNDE
        s = pd.Series(df["close"].to_numpy(dtype=float), index=bekannt_ab)
        preis[m] = s.reindex(zeiten, method="ffill")
        abstand = df.index.to_series().diff()
        ist_erste = (abstand > PAUSE_FUER_LUECKE).to_numpy() if not kal.durchgehend else np.zeros(len(df), bool)
        # kumulierte Zähler -> "kam in (H-1, H] etwas Neues?"
        anz = pd.Series(np.arange(1, len(df) + 1), index=bekannt_ab).reindex(zeiten, method="ffill").fillna(0)
        anz_erste = pd.Series(np.cumsum(ist_erste), index=bekannt_ab).reindex(zeiten, method="ffill").fillna(0)
        neu[m] = (anz.diff().fillna(anz.iloc[0]) > 0).to_numpy()
        erste[m] = (anz_erste.diff().fillna(0) > 0).to_numpy()

    preis_df = pd.DataFrame(preis, index=zeiten)
    neu_df = pd.DataFrame(neu, index=zeiten)
    erste_df = pd.DataFrame(erste, index=zeiten)
    moeglich_df = pd.DataFrame(moeglich, index=zeiten)
    rendite = np.log(preis_df).diff().where(neu_df)
    vol = rendite.where(~erste_df).rolling(f"{vol_tage}D", min_periods=50).std()
    return Raster(zeiten, preis_df, neu_df, erste_df, moeglich_df, rendite, vol, stand)


def frischer(raster: Raster, a: str, b: str) -> int:
    """1, wenn der bekannte Kurs von a zur Zeit H JÜNGER ist als der von b.

    Dann würde a's letzte Stunde schon einen Teil der kommenden Stunde von b
    enthalten (scheinbarer, nicht handelbarer Vorlauf). Solche Werte werden für b
    um eine Stunde zurückgesetzt.
    """
    return int(raster.stand_minuten.get(a, 0) < raster.stand_minuten.get(b, 0))


def raster_aus_db(cfg: Konfiguration, db: Datenbank, bis: pd.Timestamp, seit: pd.Timestamp | None = None) -> Raster:
    kurse = {m.id: db.kurse(m.id, seit=seit) for m in cfg.maerkte}
    r = baue_raster(kurse, {m.id: m.kalender for m in cfg.maerkte}, bis)
    r.haupt = [m.id for m in cfg.hauptmaerkte]
    return r


def korrelationen(raster: Raster, tage: int = 90) -> pd.DataFrame:
    """Korrelation der Stundenrenditen über die letzten `tage` (nur gemeinsame Stunden, ohne Lücken)."""
    ab = raster.zeiten[-1] - pd.Timedelta(days=tage)
    r = raster.rendite[raster.rendite.index > ab].where(~raster.erste_stunde)
    return r.corr(min_periods=20)
