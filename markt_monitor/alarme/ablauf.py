"""Alarm-Prüfung im stündlichen Lauf: Regeln anwenden, bremsen, Nachricht bauen, senden, speichern."""
from __future__ import annotations

import json
import logging

import numpy as np
import pandas as pd

from ..benachrichtigung.senden import Nachricht, sende
from ..benachrichtigung.text import nachrichtentext, titel
from ..config import Konfiguration, Markt
from ..daten.speicher import Datenbank, aus_ts, ts
from ..lage import Lage, intraday_renditen
from ..raster import Raster, korrelationen
from .drossel import darf_senden
from .regeln import Entkopplungsmodell, Treffer, regel_a, regel_b, regel_c, regel_d, regel_e, schaetze_entkopplungsmodell
from ..zeit import STUNDE

log = logging.getLogger(__name__)


def uebliche_schwankung(db: Datenbank, m: Markt, jetzt: pd.Timestamp, tage: float) -> float | None:
    """Standardabweichung der Stundenänderungen innerhalb der Handelszeit (ohne Übernacht-Lücken)."""
    k = db.kurse(m.id, seit=jetzt - pd.Timedelta(days=tage))
    k = k[k.index + STUNDE <= jetzt]
    r = intraday_renditen(k).dropna()
    return float(r.std()) if len(r) >= 20 else None


def entkopplungsmodelle(cfg: Konfiguration, raster: Raster | None) -> dict[str, Entkopplungsmodell]:
    if raster is None:
        return {}
    tage = float(cfg.alarme["entkopplung_tage"])
    ab = raster.zeiten[-1] - pd.Timedelta(days=tage)
    r = raster.rendite[raster.rendite.index > ab].where(~raster.erste_stunde[raster.rendite.index > ab])
    korr = r.corr(min_periods=20)
    modelle = {}
    haupt = raster.vergleichsmaerkte     # bei wenigen Werten alle anderen, sonst nur die großen Märkte
    for m in r.columns:
        partner = [k for k in haupt if k != m and pd.notna(korr.loc[m, k]) and abs(korr.loc[m, k]) >= 0.15]
        if not partner:
            continue
        mod = schaetze_entkopplungsmodell(r[m].to_numpy(), r[partner].to_numpy(), partner)
        if mod is not None:
            modelle[m] = mod
    return modelle


def pruefe_markt(
    cfg: Konfiguration,
    db: Datenbank,
    lage: Lage,
    lagen: dict[str, Lage],
    modell_d: Entkopplungsmodell | None,
    sigma_c: float | None,
) -> list[Treffer]:
    m = lage.markt
    w = lambda k: float(cfg.alarm_wert(m, k))  # noqa: E731
    treffer: list[Treffer] = []
    t = regel_a(lage.aenderung_1h, w("stunde_prozent"), lage.referenz_1h_text or "in 1 Std.")
    if t:
        treffer.append(t)
    if lage.aenderung_tag is not None:
        richtung = 1 if lage.aenderung_tag > 0 else -1
        bisher = db.con.execute(
            "SELECT stufe FROM alarm_stufen WHERE markt=? AND tag=? AND richtung=?", (m.id, lage.tag, richtung)
        ).fetchone()
        t = regel_b(
            lage.aenderung_tag, w("tag_prozent"), w("tag_stufe_prozent"), bisher[0] if bisher else None,
            "in 24 Std." if m.rund_um_die_uhr else "seit dem letzten Schlusskurs",
        )
        if t:
            treffer.append(t)
    t = regel_c(lage.aenderung_1h, sigma_c, w("ueberraschung_sigma"))
    if t:
        treffer.append(t)
    partner = {k: (l.aenderung_1h if l.pruefbar else None) for k, l in lagen.items() if k != m.id}
    t = regel_d(lage.aenderung_1h, partner, modell_d, w("entkopplung_sigma"), w("entkopplung_min_r2"),
                {k: l.markt.name for k, l in lagen.items()})
    if t:
        treffer.append(t)
    t = regel_e(lage.luecke, lage.luecke_pause_h, w("luecke_prozent"), w("luecke_min_pause_stunden"))
    if t:
        treffer.append(t)
    return treffer


def letzter_alarm(db: Datenbank, markt: str) -> tuple[pd.Timestamp, float] | None:
    r = db.con.execute(
        "SELECT zeit, staerke FROM alarme WHERE markt=? AND gesendet=1 ORDER BY zeit DESC LIMIT 1", (markt,)
    ).fetchone()
    return (aus_ts(r[0]), float(r[1])) if r else None


def alarm_schritt(cfg: Konfiguration, db: Datenbank, jetzt: pd.Timestamp, lagen: dict[str, Lage],
                  raster: Raster | None, zusatz: dict, protokoll, senden: bool = True) -> list[dict]:
    modelle = {}
    try:
        modelle = entkopplungsmodelle(cfg, raster)
    except Exception as e:  # Regel d fällt dann aus, der Rest läuft
        protokoll.fehler("Regel d (Entkopplung)", e)

    faellig: list[tuple[Lage, list[Treffer]]] = []
    for m in cfg.maerkte:
        lage = lagen.get(m.id)
        if lage is None or not lage.pruefbar:
            continue
        try:
            sigma = uebliche_schwankung(db, m, jetzt, float(cfg.alarm_wert(m, "ueberraschung_tage")))
            treffer = pruefe_markt(cfg, db, lage, lagen, modelle.get(m.id), sigma)
        except Exception as e:
            protokoll.fehler(f"Alarm-Prüfung {m.name}", e)
            continue
        if not treffer:
            continue
        ok, grund = darf_senden(
            letzter_alarm(db, m.id), jetzt, lage.staerke,
            float(cfg.alarm_wert(m, "sperre_stunden")), float(cfg.alarm_wert(m, "sperre_ausnahme_prozentpunkte")),
        )
        regeln = ",".join(t.regel for t in treffer)
        if not ok:
            protokoll.info(f"{m.name}: Alarm (Regel {regeln}) unterdrückt – {grund}")
            continue
        faellig.append((lage, treffer))

    if not faellig:
        return []

    korr = None
    try:
        korr = korrelationen(raster) if raster is not None else None
    except Exception:
        pass
    schlagzeilen = {}
    try:
        from ..nachrichten.rss import schlagzeilen_fuer

        schlagzeilen = schlagzeilen_fuer(cfg, [l.markt for l, _ in faellig], jetzt)
    except Exception as e:
        protokoll.fehler("Schlagzeilen", e)

    ergebnisse = []
    for lage, treffer in faellig:
        m = lage.markt
        hoch = any(t.regel in cfg.alarm_wert(m, "hohe_prioritaet") for t in treffer)
        prognose = (zusatz.get("prognosen") or {}).get(m.id)
        claude_text = None
        try:
            from ..nachrichten.claude import claude_erklaerung
            from ..benachrichtigung.text import verwandte_zeile

            claude_text = claude_erklaerung(
                cfg, m.name, "\n".join(f"{t.name}: {t.beschreibung}" for t in treffer),
                verwandte_zeile(lage, lagen, korr), [s.titel for s in schlagzeilen.get(m.id, [])],
            )
        except Exception as e:
            protokoll.fehler("Claude-Erklärung", e)
        n = Nachricht(
            titel=titel(lage, treffer),
            text=nachrichtentext(lage, treffer, lagen, korr, schlagzeilen.get(m.id, []), prognose,
                                 cfg.dashboard_url, claude_text,
                                 prognose_grund=(zusatz.get("prognose_gruende") or {}).get(m.id)),
            hoch=hoch,
            tags=["chart_with_upwards_trend" if (treffer[0].wert or 0) > 0 else "chart_with_downwards_trend"],
            link=cfg.dashboard_url,
        )
        if senden:
            zust = sende(cfg, n)
            gesendet = zust.ok
            if not zust.ok:
                protokoll.meldungen.append(f"{m.name}: Push nicht zugestellt ({'; '.join(zust.fehler.values()) or 'kein Kanal'})")
        else:
            gesendet = False
            zust = None
        richtung = 1 if (treffer[0].wert or 0) > 0 else -1
        db.con.execute(
            "INSERT INTO alarme (zeit, markt, regeln, titel, text, prioritaet, staerke, richtung, gesendet, details) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ts(jetzt), m.id, ",".join(t.regel for t in treffer), n.titel, n.text, "hoch" if hoch else "normal",
             float(lage.staerke), richtung, int(gesendet),
             json.dumps({t.regel: {k: v for k, v in t.zusatz.items()} for t in treffer}, default=float)),
        )
        if gesendet:
            for t in treffer:
                if t.regel == "b":
                    db.con.execute(
                        "INSERT OR REPLACE INTO alarm_stufen VALUES (?,?,?,?)",
                        (m.id, lage.tag, t.zusatz["richtung"], t.zusatz["stufe"]),
                    )
        db.con.commit()
        protokoll.info(f"Alarm {m.name} (Regel {','.join(t.regel for t in treffer)}): "
                       + ("zugestellt" if gesendet else "nicht gesendet"))
        ergebnisse.append({"markt": m.id, "titel": n.titel, "gesendet": gesendet})
    return ergebnisse
