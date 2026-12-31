"""Erzeugt das statische Dashboard (Ordner site/), das GitHub Pages veröffentlicht.

Python sammelt alle Zahlen in einem JSON-Block; die Seite selbst baut daraus
Übersicht, Charts und Tabellen (dashboard/vorlage.html).
"""
from __future__ import annotations

import json
import logging
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
from jinja2 import Environment, FileSystemLoader

from ..config import PROJEKT, Konfiguration
from ..daten.speicher import Datenbank, aus_ts
from ..lage import Lage
from ..raster import ALLE_VERGLEICHEN_BIS
from ..zeit import BERLIN, STUNDE, prozent, preis, zeit_text, zahl

log = logging.getLogger(__name__)
HIER = Path(__file__).resolve().parent
HINWEIS = "Schätzung, keine Anlageberatung"


def berlin_ms(t) -> int:
    """Zeit als 'deutsche Uhrzeit' in Millisekunden – die Seite zeigt sie unverändert an
    (so stimmt die Anzeige auch, wenn das Handy in einer anderen Zeitzone ist)."""
    b = pd.Timestamp(t).tz_convert(BERLIN).tz_localize(None)
    return int(b.value // 1_000_000)


def _sauber(x):
    """JSON-tauglich machen (NaN -> None, numpy -> Python)."""
    if isinstance(x, dict):
        return {k: _sauber(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_sauber(v) for v in x]
    if isinstance(x, (np.floating, float)):
        return None if not math.isfinite(float(x)) else float(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    return x


def ampel(cfg: Konfiguration, lage: Lage, alarm_kuerzlich: bool) -> tuple[str, str]:
    """(Klasse, Text) für die Ampel."""
    if alarm_kuerzlich:
        return "rot", "Alarm"
    if lage.status in ("keine Daten", "keine aktuellen Daten"):
        return "grau", lage.status
    if not lage.offen:
        return "grau", lage.status
    st = float(cfg.alarm_wert(lage.markt, "stunde_prozent")) / 100
    tg = float(cfg.alarm_wert(lage.markt, "tag_prozent")) / 100
    h = abs(lage.aenderung_1h or 0.0)
    d = abs(lage.aenderung_tag or 0.0)
    if h >= 0.5 * st or d >= 0.5 * tg:
        return "gelb", "auffällig"
    return "gruen", "ruhig"


WAEHRUNG = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "GBp": "Pence", "CAD": "CA$"}


def _preis_text(m, wert) -> str:
    text = preis(wert, m.nachkommastellen)
    if m.waehrung and text != "–":
        text += " " + WAEHRUNG.get(m.waehrung, m.waehrung)
    return text


def _richtung(x: float | None) -> int:
    if x is None or not math.isfinite(x) or abs(x) < 5e-5:
        return 0
    return 1 if x > 0 else -1


def markt_daten(cfg: Konfiguration, db: Datenbank, lage: Lage, jetzt: pd.Timestamp, alarm_kuerzlich: bool) -> dict:
    m = lage.markt
    kurse = db.kurse(m.id, seit=jetzt - pd.Timedelta(days=31))
    punkte = []
    vorher = None
    for t, c in kurse["close"].items():
        if vorher is not None and t - vorher > pd.Timedelta(hours=2):
            # Handelspause: Linie unterbrechen statt über die Nacht zu verbinden
            punkte.append([berlin_ms(vorher + 2 * STUNDE), None])
        punkte.append([berlin_ms(min(t + STUNDE, jetzt)), round(float(c), max(m.nachkommastellen, 2) + 2)])
        vorher = t
    klasse, ampeltext = ampel(cfg, lage, alarm_kuerzlich)
    return {
        "id": m.id,
        "name": m.name,
        "typ": m.typ,
        "firma": m.ist_firma,
        "ticker": m.ticker,
        "status": lage.status,
        "offen": lage.offen,
        "ampel": klasse,
        "ampel_text": ampeltext,
        "preis": _preis_text(m, lage.preis),
        "kurszeit": zeit_text(lage.kurszeit) if lage.kurszeit is not None else "–",
        "aenderung_1h": prozent(lage.aenderung_1h, 2) if lage.aenderung_1h is not None else "–",
        "richtung_1h": _richtung(lage.aenderung_1h),
        "aenderung_1h_text": lage.referenz_1h_text,
        "aenderung_tag": prozent(lage.aenderung_tag, 2) if lage.aenderung_tag is not None else "–",
        "richtung_tag": _richtung(lage.aenderung_tag),
        "tag_text": "seit 24 Std." if m.rund_um_die_uhr else "seit Vortag",
        "tag_kurz": "24 Std." if m.rund_um_die_uhr else "Vortag",
        "naechste_oeffnung": zeit_text(lage.naechste_oeffnung, mit_wochentag=True) if lage.naechste_oeffnung is not None else "",
        "hinweis": lage.hinweis,
        "nachkommastellen": m.nachkommastellen,
        "serie": punkte,
        "jetzt_ms": berlin_ms(jetzt),
        "prognose": None,
    }


def korrelation_daten(cfg: Konfiguration, korr: pd.DataFrame | None) -> dict | None:
    if korr is None or korr.empty:
        return None
    auswahl = cfg.maerkte if len(cfg.maerkte) <= ALLE_VERGLEICHEN_BIS else cfg.hauptmaerkte   # bei vielen: nur große Märkte
    ids = [m.id for m in auswahl if m.id in korr.columns]
    korr = korr.loc[ids, ids]
    namen = [cfg.markt(i).name for i in korr.columns]
    werte = []
    for yi, a in enumerate(korr.index):
        for xi, b in enumerate(korr.columns):
            v = korr.loc[a, b]
            werte.append([xi, yi, None if pd.isna(v) else round(float(v), 2)])
    return {"namen": namen, "werte": werte, "tage": 90}


def firmen_info(cfg: Konfiguration) -> dict:
    """Kurztext der Alarm-Schwellen für Firmen (für die Unterzeile im Bereich "Firmen")."""
    if not cfg.firmen:
        return {}
    def schwellen(m):
        w = lambda k: zahl(float(cfg.alarm_wert(m, k)), 1).replace(",0", "")  # noqa: E731
        return f"{w('stunde_prozent')} % in 1 Std., {w('tag_prozent')} % seit Vortag oder einer Eröffnungslücke von {w('luecke_prozent')} %"
    texte = {schwellen(m) for m in cfg.firmen}
    return {"schwellen": texte.pop() if len(texte) == 1 else ""}


def baue_dashboard(
    cfg: Konfiguration,
    db: Datenbank,
    jetzt: pd.Timestamp,
    lagen: dict[str, Lage],
    korr: pd.DataFrame | None = None,
    zusatz: dict | None = None,
    ziel: Path | None = None,
) -> Path:
    """Schreibt site/index.html (+ statische Dateien). `zusatz` ergänzt Bereiche aus Etappe 2/3."""
    ziel = ziel or (PROJEKT / "site")
    ziel.mkdir(parents=True, exist_ok=True)

    alarme7 = db.tabelle(
        "SELECT zeit, markt, regeln, titel, text, prioritaet, gesendet FROM alarme WHERE zeit >= ? ORDER BY zeit DESC",
        (int((jetzt - pd.Timedelta(days=7)).timestamp()),),
    )
    alarme7 = alarme7[alarme7["markt"].isin(cfg.ids)]       # entfernte Märkte nicht mehr zeigen
    kuerzlich = set(
        alarme7[alarme7["zeit"] >= int((jetzt - pd.Timedelta(hours=3)).timestamp())]["markt"].tolist()
    )
    maerkte = [markt_daten(cfg, db, lagen[m.id], jetzt, m.id in kuerzlich) for m in cfg.maerkte if m.id in lagen]
    namen = {m.id: m.name for m in cfg.maerkte}
    alarmliste = [
        {
            "zeit": zeit_text(aus_ts(r.zeit), mit_wochentag=True),
            "markt": namen.get(r.markt, r.markt),
            "markt_id": r.markt,
            "titel": r.titel,
            "text": r.text,
            "hoch": r.prioritaet == "hoch",
            "gesendet": bool(r.gesendet),
        }
        for r in alarme7.itertuples()
    ]
    laeufe = db.letzte_laeufe(12)
    laufliste = [
        {
            "zeit": zeit_text(aus_ts(r.zeit)),
            "art": r.art,
            "ok": bool(r.ok),
            "dauer": zahl(r.dauer, 0) + " s" if r.dauer is not None else "",
            "meldungen": json.loads(r.meldungen or "[]"),
        }
        for r in laeufe.itertuples()
    ]
    daten = {
        "stand": zeit_text(jetzt, mit_wochentag=True),
        "hinweis": HINWEIS,
        "maerkte": maerkte,
        "alarme": alarmliste,
        "korrelation": korrelation_daten(cfg, korr),
        "laeufe": laufliste,
        "guete": None,
        "musterdepot": None,
        "vorlauf": None,
        "repo_url": _repo_url(),
        "firmen_info": firmen_info(cfg),
    }
    if zusatz:
        for k, v in zusatz.items():
            if k == "prognosen":
                for md in daten["maerkte"]:
                    md["prognose"] = v.get(md["id"])
            elif k == "prognose_gruende":
                for md in daten["maerkte"]:
                    md["prognose_grund"] = v.get(md["id"]) or ""
            else:
                daten[k] = v
    json_text = json.dumps(_sauber(daten), ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    env = Environment(loader=FileSystemLoader(str(HIER)), autoescape=True)
    html = env.get_template("vorlage.html").render(daten_json=json_text, stand=daten["stand"], hinweis=HINWEIS)
    (ziel / "index.html").write_text(html, encoding="utf-8")
    statisch = ziel / "statisch"
    statisch.mkdir(exist_ok=True)
    for f in (HIER / "statisch").iterdir():
        if f.is_file():
            shutil.copy2(f, statisch / f.name)
    (ziel / ".nojekyll").write_text("")
    log.info("Dashboard geschrieben: %s", ziel / "index.html")
    return ziel / "index.html"


def _repo_url() -> str:
    import os

    repo = os.environ.get("GITHUB_REPOSITORY", "")
    return f"https://github.com/{repo}" if repo else ""
