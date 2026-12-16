"""Aktuelle Wirtschafts-Schlagzeilen aus kostenlosen RSS-Feeds, per Stichwort den Märkten zugeordnet.

Hinweis: Reuters bietet seit 2020 keine öffentlichen RSS-Feeds mehr. Reuters-Meldungen
kommen deshalb über die Google-News-Suche je Markt (die auch Reuters-Artikel enthält).
"""
from __future__ import annotations

import calendar
import logging
import re
from dataclasses import dataclass
from urllib.parse import quote_plus

import pandas as pd
import requests

from ..config import Konfiguration, Markt

log = logging.getLogger(__name__)
KOPF = {"User-Agent": "Mozilla/5.0 (Markt-Monitor; privates RSS-Lesen)"}

# Ergebnis des letzten Abrufs je Feed ("ok" oder Fehlertext) – für die Probe-Nachricht
FEED_STATUS: dict[str, str] = {}


@dataclass
class Schlagzeile:
    titel: str
    quelle: str
    zeit: pd.Timestamp | None
    link: str


def _lade_feed(url: str, quelle: str, timeout: float = 12.0) -> list[Schlagzeile]:
    import feedparser

    r = requests.get(url, headers=KOPF, timeout=timeout)
    r.raise_for_status()
    feed = feedparser.parse(r.content)
    ergebnis = []
    for e in feed.entries[:80]:
        titel = re.sub(r"\s+", " ", (e.get("title") or "")).strip()
        if not titel:
            continue
        zeit = None
        st = e.get("published_parsed") or e.get("updated_parsed")
        if st:
            zeit = pd.Timestamp(calendar.timegm(st), unit="s", tz="UTC")
        q = quelle
        src = e.get("source")
        if isinstance(src, dict) and src.get("title"):
            q = src["title"]
            # Google News hängt " - Quelle" an den Titel an
            titel = re.sub(r"\s+-\s+" + re.escape(src["title"]) + r"$", "", titel)
        ergebnis.append(Schlagzeile(titel=titel, quelle=q, zeit=zeit, link=e.get("link", "")))
    return ergebnis


def google_news_url(suche: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(suche)}+when:1d&hl=de&gl=DE&ceid=DE:de"


def passt(titel: str, stichworte: list[str]) -> bool:
    """Kleingeschriebene Stichworte: ohne Rücksicht auf Groß/Klein; sonst genau so geschrieben."""
    for s in stichworte:
        flags = re.IGNORECASE if s == s.lower() else 0
        if re.search(r"(?<![\w])" + re.escape(s) + r"(?![\w])", titel, flags):
            return True
    return False


def schlagzeilen_fuer(
    cfg: Konfiguration,
    maerkte: list[Markt],
    jetzt: pd.Timestamp,
    lader=None,
) -> dict[str, list[Schlagzeile]]:
    """Liefert je Markt die passendsten aktuellen Schlagzeilen (neueste zuerst)."""
    lader = lader or _lade_feed
    n_cfg = cfg.nachrichten
    if not n_cfg.get("aktiv", True) or not maerkte:
        return {}
    grenze = jetzt - pd.Timedelta(hours=float(n_cfg["max_alter_stunden"]))
    allgemein: list[Schlagzeile] = []
    for f in n_cfg.get("feeds") or []:
        try:
            neu = lader(f["url"], f.get("name", ""))
            allgemein.extend(neu)
            FEED_STATUS[f.get("name", f["url"])] = f"ok ({len(neu)} Meldungen)"
        except Exception as e:
            FEED_STATUS[f.get("name", f["url"])] = f"Fehler: {type(e).__name__}"
            log.warning("Feed %s nicht erreichbar: %s", f.get("name"), e)

    ergebnis: dict[str, list[Schlagzeile]] = {}
    for m in maerkte:
        kandidaten = [s for s in allgemein if passt(s.titel, m.stichworte)]
        if n_cfg.get("google_news", True):
            try:
                neu = lader(google_news_url(m.suche), "Google News")
                kandidaten.extend(neu)
                FEED_STATUS[f"Google News ({m.name})"] = f"ok ({len(neu)} Meldungen)"
            except Exception as e:
                FEED_STATUS[f"Google News ({m.name})"] = f"Fehler: {type(e).__name__}"
                log.warning("Google News für %s nicht erreichbar: %s", m.name, e)
        gesehen, auswahl = set(), []
        for s in sorted(kandidaten, key=lambda s: s.zeit or pd.Timestamp(0, tz="UTC"), reverse=True):
            if s.zeit is not None and s.zeit < grenze:
                continue
            schluessel = re.sub(r"\W+", "", s.titel.lower())[:60]
            if schluessel in gesehen:
                continue
            gesehen.add(schluessel)
            auswahl.append(s)
        ergebnis[m.id] = auswahl[: int(n_cfg["max_schlagzeilen"])]
    return ergebnis
