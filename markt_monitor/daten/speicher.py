"""SQLite-Datenbank: eine einzige Datei (daten/markt.db).

Zeiten werden als Unix-Sekunden (UTC) gespeichert.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS kurse (
    markt TEXT NOT NULL,
    zeit INTEGER NOT NULL,          -- Beginn der Stundenkerze (UTC)
    open REAL, high REAL, low REAL,
    close REAL NOT NULL,
    volume REAL,
    verdaechtig INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (markt, zeit)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS pruefungen (
    markt TEXT NOT NULL,
    zeit INTEGER NOT NULL,          -- Zeitpunkt der Prüfung
    preis REAL NOT NULL,
    PRIMARY KEY (markt, zeit)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS alarme (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    zeit INTEGER NOT NULL,
    markt TEXT NOT NULL,
    regeln TEXT NOT NULL,           -- z. B. "a,c"
    titel TEXT NOT NULL,
    text TEXT NOT NULL,
    prioritaet TEXT NOT NULL,
    staerke REAL NOT NULL,          -- Stärke der Bewegung (Anteil, z. B. 0.024)
    richtung INTEGER NOT NULL,      -- +1 / -1
    gesendet INTEGER NOT NULL,      -- 1 = an mindestens einen Kanal zugestellt
    details TEXT                    -- JSON
);

CREATE TABLE IF NOT EXISTS alarm_stufen (
    markt TEXT NOT NULL,
    tag TEXT NOT NULL,              -- Handelstag
    richtung INTEGER NOT NULL,
    stufe REAL NOT NULL,            -- höchste bereits gemeldete Tagesbewegung in %
    PRIMARY KEY (markt, tag, richtung)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS prognosen (
    zeit INTEGER NOT NULL,          -- Rasterzeit H: Prognose für H -> H+1 Std.
    markt TEXT NOT NULL,
    erstellt INTEGER NOT NULL,      -- Zeitpunkt des Laufs
    basispreis REAL,                -- Kurs zur Rasterzeit H
    livepreis REAL,                 -- letzter Kurs beim Lauf (Einstieg Musterdepot)
    vol REAL,                       -- übliche Stundenschwankung (log-Rendite)
    e_ensemble REAL, e_analog REAL, e_gbm REAL, e_basis1 REAL, e_basis2 REAL,
    unten REAL, oben REAL,          -- 80-%-Spanne (log-Rendite)
    unten_b1 REAL, oben_b1 REAL,    -- Spanne der Basis "Kurs bleibt gleich"
    richtung TEXT, sicherheit REAL,
    begruendung TEXT,
    analogien TEXT,                 -- JSON
    ist REAL,                       -- tatsächliche log-Rendite H -> H+1
    ausstiegspreis REAL,            -- Kurs beim nächsten Lauf (Ausstieg Musterdepot)
    ausgewertet INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (zeit, markt)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS backtest (
    zeit INTEGER NOT NULL,
    markt TEXT NOT NULL,
    vol REAL,
    e_ensemble REAL, e_analog REAL, e_gbm REAL, e_basis1 REAL, e_basis2 REAL,
    unten REAL, oben REAL, unten_b1 REAL, oben_b1 REAL,
    richtung TEXT, sicherheit REAL,
    ist REAL,
    PRIMARY KEY (zeit, markt)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS modelle (
    markt TEXT NOT NULL,
    art TEXT NOT NULL,
    inhalt BLOB NOT NULL,
    trainiert INTEGER NOT NULL,
    PRIMARY KEY (markt, art)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS musterdepot (
    woche TEXT NOT NULL,            -- Montag der Woche, z. B. 2026-12-14
    quelle TEXT NOT NULL,           -- live | backtest
    markt TEXT NOT NULL,
    variante TEXT NOT NULL,         -- kaufen | kaufen_leer | trend | halten
    trades INTEGER NOT NULL,
    treffer INTEGER NOT NULL,
    einsatz REAL NOT NULL,
    gewinn_brutto REAL NOT NULL,
    gewinn_netto REAL NOT NULL,
    PRIMARY KEY (woche, quelle, markt, variante)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS laeufe (
    zeit INTEGER PRIMARY KEY,
    art TEXT NOT NULL,
    ok INTEGER NOT NULL,
    dauer REAL,
    meldungen TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    schluessel TEXT PRIMARY KEY,
    wert TEXT
);
"""


def ts(t) -> int:
    return int(pd.Timestamp(t).timestamp())


def aus_ts(x) -> pd.Timestamp:
    return pd.Timestamp(int(x), unit="s", tz="UTC")


class Datenbank:
    def __init__(self, pfad: str | Path):
        self.pfad = Path(pfad)
        if str(pfad) != ":memory:":
            self.pfad.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(pfad))
        self.con.execute("PRAGMA journal_mode=DELETE")
        self.con.executescript(SCHEMA)
        self.con.commit()

    def schliessen(self) -> None:
        self.con.commit()
        self.con.close()

    # -- Kurse --------------------------------------------------------------
    def speichere_kurse(self, markt: str, df: pd.DataFrame) -> int:
        """Speichert/überschreibt Stundenkerzen. df: Index = Kerzenbeginn (UTC)."""
        if df is None or df.empty:
            return 0
        zeilen = [
            (
                markt,
                ts(i),
                _f(r.get("open")),
                _f(r.get("high")),
                _f(r.get("low")),
                float(r["close"]),
                _f(r.get("volume")),
                int(r.get("verdaechtig", 0) or 0),
            )
            for i, r in df.iterrows()
        ]
        self.con.executemany(
            "INSERT OR REPLACE INTO kurse VALUES (?,?,?,?,?,?,?,?)",
            zeilen,
        )
        self.con.commit()
        return len(zeilen)

    def loesche_kurse(self, markt: str, zeiten: list) -> None:
        self.con.executemany("DELETE FROM kurse WHERE markt=? AND zeit=?", [(markt, ts(z)) for z in zeiten])
        self.con.commit()

    def kurse(self, markt: str, seit: pd.Timestamp | None = None, mit_verdaechtigen: bool = False) -> pd.DataFrame:
        sql = "SELECT zeit, open, high, low, close, volume, verdaechtig FROM kurse WHERE markt=?"
        args: list = [markt]
        if seit is not None:
            sql += " AND zeit >= ?"
            args.append(ts(seit))
        if not mit_verdaechtigen:
            sql += " AND verdaechtig = 0"
        sql += " ORDER BY zeit"
        df = pd.read_sql_query(sql, self.con, params=args)
        df.index = pd.to_datetime(df.pop("zeit"), unit="s", utc=True)
        df.index.name = "zeit"
        return df

    def letzte_kurszeit(self, markt: str) -> pd.Timestamp | None:
        r = self.con.execute("SELECT MAX(zeit) FROM kurse WHERE markt=?", (markt,)).fetchone()
        return aus_ts(r[0]) if r and r[0] is not None else None

    def anzahl_kurse(self) -> int:
        return int(self.con.execute("SELECT COUNT(*) FROM kurse").fetchone()[0])

    # -- Prüfungen -----------------------------------------------------------
    def speichere_pruefung(self, markt: str, zeit: pd.Timestamp, preis: float) -> None:
        self.con.execute("INSERT OR REPLACE INTO pruefungen VALUES (?,?,?)", (markt, ts(zeit), float(preis)))
        self.con.commit()

    def letzte_pruefung(self, markt: str, vor: pd.Timestamp) -> tuple[pd.Timestamp, float] | None:
        r = self.con.execute(
            "SELECT zeit, preis FROM pruefungen WHERE markt=? AND zeit < ? ORDER BY zeit DESC LIMIT 1",
            (markt, ts(vor)),
        ).fetchone()
        return (aus_ts(r[0]), float(r[1])) if r else None

    # -- Meta / Läufe ----------------------------------------------------------
    def meta(self, schluessel: str, standard=None):
        r = self.con.execute("SELECT wert FROM meta WHERE schluessel=?", (schluessel,)).fetchone()
        return json.loads(r[0]) if r else standard

    def setze_meta(self, schluessel: str, wert) -> None:
        self.con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (schluessel, json.dumps(wert, default=str)))
        self.con.commit()

    def speichere_lauf(self, zeit: pd.Timestamp, art: str, ok: bool, dauer: float, meldungen: list[str]) -> None:
        self.con.execute(
            "INSERT OR REPLACE INTO laeufe VALUES (?,?,?,?,?)",
            (ts(zeit), art, int(ok), float(dauer), json.dumps(meldungen, ensure_ascii=False)),
        )
        self.con.commit()

    def letzte_laeufe(self, anzahl: int = 24) -> pd.DataFrame:
        return pd.read_sql_query(
            "SELECT * FROM laeufe ORDER BY zeit DESC LIMIT ?", self.con, params=[anzahl]
        )

    def tabelle(self, sql: str, args: tuple | list = ()) -> pd.DataFrame:
        return pd.read_sql_query(sql, self.con, params=list(args))


def _f(x):
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None
