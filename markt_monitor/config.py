"""Liest config.yaml und prüft sie auf typische Fehler.

Fehlermeldungen sind bewusst auf Deutsch und möglichst konkret, damit man
einen Tippfehler in der Konfiguration schnell findet.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJEKT = Path(__file__).resolve().parent.parent

MARKT_TYPEN = ("index", "etf", "aktie", "devisen", "rohstoff", "krypto")
KANAELE = ("ntfy", "telegram", "beide")

# Firmen: Börsenkalender und Währung aus der Endung des Yahoo-Kürzels (z. B. RHM.DE -> Xetra, Euro)
ENDUNGEN = {
    "": ("XNYS", "USD"), "DE": ("XETR", "EUR"), "F": ("XFRA", "EUR"), "L": ("XLON", "GBp"),
    "PA": ("XPAR", "EUR"), "AS": ("XAMS", "EUR"), "MI": ("XMIL", "EUR"), "MC": ("XMAD", "EUR"),
    "BR": ("XBRU", "EUR"), "VI": ("XWBO", "EUR"), "HE": ("XHEL", "EUR"), "SW": ("XSWX", "CHF"),
    "ST": ("XSTO", "SEK"), "CO": ("XCSE", "DKK"), "OL": ("XOSL", "NOK"), "T": ("XTKS", "JPY"),
    "HK": ("XHKG", "HKD"), "TO": ("XTSE", "CAD"),
}


class KonfigFehler(Exception):
    """Fehler in config.yaml."""


@dataclass
class Markt:
    id: str
    name: str
    ticker: str
    typ: str
    kalender: str
    stichworte: list[str] = field(default_factory=list)
    suche: str = ""
    nachkommastellen: int = 2
    alarme: dict[str, Any] = field(default_factory=dict)
    gruppe: str = "markt"          # "markt" = große Märkte, "firma" = einzelne Aktie aus "firmen:"
    waehrung: str = ""             # nur zur Anzeige (Firmen), z. B. USD oder EUR

    @property
    def rund_um_die_uhr(self) -> bool:
        return self.kalender == "24/7"

    @property
    def ist_firma(self) -> bool:
        return self.gruppe == "firma"


@dataclass
class Konfiguration:
    maerkte: list[Markt]
    alarme: dict[str, Any]
    datenqualitaet: dict[str, Any]
    daten: dict[str, Any]
    benachrichtigung: dict[str, Any]
    nachrichten: dict[str, Any]
    prognose: dict[str, Any]
    musterdepot: dict[str, Any]
    pfad: Path = PROJEKT / "config.yaml"

    # -- Hilfen -----------------------------------------------------------
    @property
    def ids(self) -> set[str]:
        return {m.id for m in self.maerkte}

    @property
    def hauptmaerkte(self) -> list[Markt]:
        return [m for m in self.maerkte if not m.ist_firma]

    @property
    def firmen(self) -> list[Markt]:
        return [m for m in self.maerkte if m.ist_firma]

    def markt(self, markt_id: str) -> Markt:
        for m in self.maerkte:
            if m.id == markt_id:
                return m
        raise KeyError(markt_id)

    def alarm_wert(self, markt: Markt, schluessel: str) -> Any:
        """Schwelle für einen Markt: eigene Einstellung, sonst die allgemeine."""
        if schluessel in markt.alarme:
            return markt.alarme[schluessel]
        return self.alarme[schluessel]

    def max_sprung(self, markt: Markt) -> float:
        return float(self.datenqualitaet["max_sprung_prozent"][markt.typ]) / 100.0

    def kosten(self, markt: Markt) -> float:
        return float(self.musterdepot["kosten_prozent"][markt.typ]) / 100.0

    @property
    def datenbank_pfad(self) -> Path:
        p = Path(os.environ.get("MARKT_MONITOR_DB", self.daten["datenbank"]))
        return p if p.is_absolute() else PROJEKT / p

    @property
    def dashboard_url(self) -> str:
        url = (self.benachrichtigung.get("dashboard_url") or "").strip()
        if url:
            return url
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" in repo:
            besitzer, name = repo.split("/", 1)
            if name.lower() == f"{besitzer.lower()}.github.io":
                return f"https://{besitzer.lower()}.github.io/"
            return f"https://{besitzer.lower()}.github.io/{name}/"
        return ""


_ALARM_STANDARD = {
    "stunde_prozent": 2.0,
    "tag_prozent": 2.0,
    "tag_stufe_prozent": 1.0,
    "ueberraschung_sigma": 4.0,
    "ueberraschung_tage": 30,
    "entkopplung_sigma": 3.0,
    "entkopplung_tage": 30,
    "entkopplung_min_r2": 0.10,
    "luecke_prozent": 1.5,
    "luecke_min_pause_stunden": 6,
    "sperre_stunden": 3,
    "sperre_ausnahme_prozentpunkte": 1.0,
    "hohe_prioritaet": ["c", "d"],
}

# Einzelne Aktien schwanken stärker als ganze Märkte -> eigene (höhere) Schwellen
_FIRMEN_ALARM_STANDARD = {
    "stunde_prozent": 3.0,
    "tag_prozent": 4.0,
    "luecke_prozent": 3.0,
}

_STANDARD = {
    "datenqualitaet": {
        "max_sprung_prozent": {"index": 20, "etf": 20, "aktie": 40, "devisen": 10, "rohstoff": 30, "krypto": 30},
        "max_alter_stunden": 3,
    },
    "daten": {
        "datenbank": "daten/markt.db",
        "historie_tage": 730,
        "wiederholungen": 3,
        "wartezeit_sekunden": [5, 15, 45],
    },
    "benachrichtigung": {"kanal": "ntfy", "ntfy_server": "https://ntfy.sh", "dashboard_url": ""},
    "nachrichten": {
        "aktiv": True,
        "max_alter_stunden": 12,
        "max_schlagzeilen": 3,
        "google_news": True,
        "feeds": [],
        "claude": {"aktiv": False, "modell": "claude-opus-5-5"},
    },
    "prognose": {
        "musterlaenge_stunden": 8,
        "nachbarn": 20,
        "seitwaerts_anteil": 0.25,
        "spanne": 0.80,
        "backtest_tage": 365,
        "training_alle_tage": 7,
    },
    "musterdepot": {
        "einsatz_pro_signal_eur": 1000,
        "kosten_prozent": {"index": 0.04, "etf": 0.10, "aktie": 0.10, "devisen": 0.02, "rohstoff": 0.06, "krypto": 0.15},
        "wochenbericht_push": True,
    },
}


def _zusammenfuehren(standard: dict, eigen: dict | None) -> dict:
    ergebnis = dict(standard)
    for k, v in (eigen or {}).items():
        if isinstance(v, dict) and isinstance(standard.get(k), dict):
            ergebnis[k] = _zusammenfuehren(standard[k], v)
        else:
            ergebnis[k] = v
    return ergebnis


def lade_konfiguration(pfad: str | Path | None = None) -> Konfiguration:
    pfad = Path(pfad or os.environ.get("MARKT_MONITOR_CONFIG", PROJEKT / "config.yaml"))
    if not pfad.exists():
        raise KonfigFehler(f"Konfigurationsdatei nicht gefunden: {pfad}")
    try:
        roh = yaml.safe_load(pfad.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise KonfigFehler(
            f"config.yaml ist nicht lesbar (oft: Tabulator statt Leerzeichen oder "
            f"fehlender Doppelpunkt). Details: {e}"
        ) from e
    if not isinstance(roh, dict):
        raise KonfigFehler("config.yaml muss aus Abschnitten wie 'maerkte:' und 'alarme:' bestehen.")

    maerkte = _lies_maerkte(roh.get("maerkte"))
    firmen_alarme = dict(_FIRMEN_ALARM_STANDARD)
    firmen_alarme.update(roh.get("firmen_alarme") or {})
    unbekannt = set(firmen_alarme) - set(_ALARM_STANDARD)
    if unbekannt:
        raise KonfigFehler(f"firmen_alarme: unbekannte Einstellung(en) {sorted(unbekannt)}. "
                           f"Erlaubt sind: {sorted(_ALARM_STANDARD)}")
    maerkte += _lies_firmen(roh.get("firmen"), {m.id for m in maerkte}, firmen_alarme)
    alarme = _zusammenfuehren(_ALARM_STANDARD, roh.get("alarme"))
    _pruefe_alarme(alarme, "alarme")
    for m in maerkte:
        unbekannt = set(m.alarme) - set(_ALARM_STANDARD)
        if unbekannt:
            raise KonfigFehler(
                f"Markt '{m.id}': unbekannte Alarm-Einstellung(en) {sorted(unbekannt)}. "
                f"Erlaubt sind: {sorted(_ALARM_STANDARD)}"
            )
        _pruefe_alarme({**alarme, **m.alarme}, f"Markt '{m.id}' → alarme")

    abschnitte = {k: _zusammenfuehren(v, roh.get(k)) for k, v in _STANDARD.items()}
    kanal = abschnitte["benachrichtigung"]["kanal"]
    if kanal not in KANAELE:
        raise KonfigFehler(f"benachrichtigung → kanal muss einer von {KANAELE} sein, nicht '{kanal}'.")
    for typ in MARKT_TYPEN:
        if typ not in abschnitte["datenqualitaet"]["max_sprung_prozent"]:
            raise KonfigFehler(f"datenqualitaet → max_sprung_prozent: Wert für '{typ}' fehlt.")
        if typ not in abschnitte["musterdepot"]["kosten_prozent"]:
            raise KonfigFehler(f"musterdepot → kosten_prozent: Wert für '{typ}' fehlt.")

    return Konfiguration(maerkte=maerkte, alarme=alarme, pfad=pfad, **abschnitte)


def _lies_maerkte(eintraege: Any) -> list[Markt]:
    if not isinstance(eintraege, list) or not eintraege:
        raise KonfigFehler("Abschnitt 'maerkte:' fehlt oder ist leer.")
    maerkte: list[Markt] = []
    gesehen: set[str] = set()
    for nr, e in enumerate(eintraege, start=1):
        if not isinstance(e, dict):
            raise KonfigFehler(f"Markt Nr. {nr}: Eintrag muss mit '- id: …' beginnen.")
        for pflicht in ("id", "name", "ticker", "typ", "kalender"):
            if not e.get(pflicht):
                raise KonfigFehler(f"Markt Nr. {nr} ({e.get('name', '?')}): '{pflicht}' fehlt.")
        mid = str(e["id"])
        if not re.fullmatch(r"[a-z0-9_]+", mid):
            raise KonfigFehler(f"Markt-id '{mid}': nur Kleinbuchstaben, Ziffern und _ erlaubt.")
        if mid in gesehen:
            raise KonfigFehler(f"Markt-id '{mid}' kommt doppelt vor.")
        gesehen.add(mid)
        if e["typ"] not in MARKT_TYPEN:
            raise KonfigFehler(f"Markt '{mid}': typ muss einer von {MARKT_TYPEN} sein, nicht '{e['typ']}'.")
        maerkte.append(
            Markt(
                id=mid,
                name=str(e["name"]),
                ticker=str(e["ticker"]),
                typ=str(e["typ"]),
                kalender=str(e["kalender"]),
                stichworte=[str(s) for s in (e.get("stichworte") or [])],
                suche=str(e.get("suche") or e["name"]),
                nachkommastellen=int(e.get("nachkommastellen", 2)),
                alarme=dict(e.get("alarme") or {}),
                waehrung=str(e.get("waehrung") or ""),
            )
        )
    return maerkte


def _kennung(name: str) -> str:
    """'Rheinmetall' -> 'rheinmetall', 'Coca-Cola' -> 'coca_cola', 'Münchener Rück' -> 'muenchener_rueck'."""
    t = name.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("&", "_und_")):
        t = t.replace(a, b)
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return t or "firma"


def _lies_firmen(eintraege: Any, belegt: set[str], firmen_alarme: dict) -> list[Markt]:
    """Abschnitt 'firmen:' – je Firma genügen Name und Yahoo-Kürzel, der Rest wird ergänzt."""
    if eintraege is None:
        return []
    if not isinstance(eintraege, list):
        raise KonfigFehler("Abschnitt 'firmen:' muss eine Liste sein (jede Firma beginnt mit '- name: …').")
    firmen: list[Markt] = []
    for nr, e in enumerate(eintraege, start=1):
        if not isinstance(e, dict):
            raise KonfigFehler(f"Firma Nr. {nr}: Eintrag muss mit '- name: …' beginnen.")
        for pflicht in ("name", "ticker"):
            if not e.get(pflicht):
                raise KonfigFehler(f"Firma Nr. {nr} ({e.get('name', '?')}): '{pflicht}' fehlt.")
        name, ticker = str(e["name"]).strip(), str(e["ticker"]).strip().upper()
        mid = str(e.get("id") or _kennung(name))
        if not re.fullmatch(r"[a-z0-9_]+", mid):
            raise KonfigFehler(f"Firma '{name}': id '{mid}' – nur Kleinbuchstaben, Ziffern und _ erlaubt.")
        if mid in belegt:
            raise KonfigFehler(f"Firma '{name}': Die Kennung '{mid}' ist schon vergeben. "
                               f"Bitte bei dieser Firma eine eigene 'id:' angeben (z. B. {mid}_aktie).")
        belegt.add(mid)
        endung = ticker.rsplit(".", 1)[1] if "." in ticker else ""
        kalender, waehrung = ENDUNGEN.get(endung, (None, ""))
        kalender = str(e.get("kalender") or kalender or "")
        if not kalender:
            raise KonfigFehler(f"Firma '{name}': Börse zum Kürzel '{ticker}' unbekannt. "
                               f"Bitte 'kalender:' angeben (z. B. XETR, XNYS, XLON).")
        stichworte = [str(s) for s in (e.get("stichworte") or [])] or [name.lower()]
        alarme = {**firmen_alarme, **dict(e.get("alarme") or {})}
        firmen.append(Markt(
            id=mid, name=name, ticker=ticker, typ="aktie", kalender=kalender, stichworte=stichworte,
            suche=str(e.get("suche") or f"{name} Aktie"), nachkommastellen=int(e.get("nachkommastellen", 2)),
            alarme=alarme, gruppe="firma", waehrung=str(e.get("waehrung") or waehrung),
        ))
    return firmen


def _pruefe_alarme(a: dict, wo: str) -> None:
    for k, v in a.items():
        if k == "hohe_prioritaet":
            if not isinstance(v, list) or not set(v) <= set("abcde"):
                raise KonfigFehler(f"{wo} → hohe_prioritaet: Liste aus a, b, c, d, e erwartet.")
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
            raise KonfigFehler(f"{wo} → {k}: positive Zahl erwartet (mit Dezimalpunkt), nicht '{v}'.")
