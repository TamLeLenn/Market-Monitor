"""Aufbau der Push-Nachricht für einen Alarm."""
from __future__ import annotations

import pandas as pd

from ..alarme.regeln import Treffer
from ..lage import Lage
from ..nachrichten.rss import Schlagzeile
from ..raster import ALLE_VERGLEICHEN_BIS
from ..zeit import preis, prozent, zeit_text

HINWEIS = "Schätzung, keine Anlageberatung."

# Reihenfolge, nach der der Titel gewählt wird
TITEL_VORRANG = ["a", "e", "b", "c", "d"]


def titel(lage: Lage, treffer: list[Treffer]) -> str:
    regeln = {t.regel: t for t in treffer}
    name = lage.markt.name
    for r in TITEL_VORRANG:
        if r not in regeln:
            continue
        t = regeln[r]
        if r == "a":
            return f"⚠️ {name} {prozent(t.wert)} in 1 Std."
        if r == "e":
            return f"⚠️ {name} öffnet {prozent(t.wert)} ggü. Schlusskurs"
        if r == "b":
            bezug = "in 24 Std." if lage.markt.rund_um_die_uhr else "seit Vortag"
            return f"⚠️ {name} {prozent(t.wert)} {bezug}"
        if r == "c":
            return f"⚠️ {name} {prozent(t.wert)} in 1 Std. (ungewöhnlich stark)"
        if r == "d":
            return f"⚠️ {name} {prozent(t.wert)} in 1 Std. – gegen den Trend"
    return f"⚠️ {name}"


def verwandte_zeile(lage: Lage, lagen: dict[str, Lage], korr: pd.DataFrame | None, anzahl: int = 4) -> str:
    """Wie bewegen sich die Märkte, die normalerweise mit diesem zusammenhängen?"""
    mid = lage.markt.id
    andere = [k for k in lagen if k != mid]
    if len(lagen) > ALLE_VERGLEICHEN_BIS:                      # bei vielen Werten: nur mit den großen Märkten vergleichen
        andere = [k for k in andere if not lagen[k].markt.ist_firma]
    if korr is not None and mid in korr.columns:
        andere.sort(key=lambda k: -abs(korr.loc[mid, k]) if k in korr.columns and pd.notna(korr.loc[mid, k]) else 0)
    teile = []
    for k in andere[:anzahl]:
        l2 = lagen[k]
        if l2.aenderung_1h is not None:
            wert = prozent(l2.aenderung_1h)
        elif not l2.offen:
            wert = "geschlossen"
        else:
            wert = "–"
        kor = ""
        if korr is not None and mid in korr.columns and k in korr.columns and pd.notna(korr.loc[mid, k]):
            kor = " (Korr. " + f"{korr.loc[mid, k]:+.2f}".replace(".", ",").replace("-", "−") + ")"
        teile.append(f"{l2.markt.name} {wert}{kor}")
    return " · ".join(teile)


def nachrichtentext(
    lage: Lage,
    treffer: list[Treffer],
    lagen: dict[str, Lage],
    korr: pd.DataFrame | None,
    schlagzeilen: list[Schlagzeile],
    prognose: dict | None,
    dashboard_url: str,
    claude_text: str | None = None,
    probe: bool = False,
    prognose_grund: str | None = None,
) -> str:
    m = lage.markt
    z: list[str] = []
    if probe:
        z.append("🧪 PROBE-NACHRICHT – kein echter Alarm. So sieht ein Alarm aus:")
        z.append("")
    z.append("Was passiert ist:")
    for t in treffer:
        z.append(f"• {t.name} (Regel {t.regel}): {t.beschreibung}")
    kurs = f"Aktueller Kurs: {preis(lage.preis, m.nachkommastellen)}"
    if lage.kurszeit is not None:
        kurs += f" (Stand {zeit_text(lage.kurszeit, mit_datum=False)})"
    if lage.aenderung_tag is not None and not any(t.regel == "b" for t in treffer):
        kurs += f" · {'24 Std.' if m.rund_um_die_uhr else 'seit Vortag'} {prozent(lage.aenderung_tag)}"
    z.append(kurs)
    z.append("")
    z.append("Verwandte Märkte (1 Std.):")
    z.append(verwandte_zeile(lage, lagen, korr) or "–")
    z.append("")
    z.append("Möglicher Auslöser:")
    if claude_text:
        z.append(f"{claude_text} (Einschätzung von Claude, KI)")
    if schlagzeilen:
        for s in schlagzeilen:
            zeit = f", {zeit_text(s.zeit, mit_datum=False)}" if s.zeit is not None else ""
            z.append(f"• „{s.titel}“ ({s.quelle}{zeit})")
    elif not claude_text:
        z.append("• Keine passende aktuelle Schlagzeile gefunden.")
    z.append("")
    if prognose:
        z.append(
            f"Prognose bis {prognose['ziel_zeit']}: {prognose['richtung']} ({prognose['erwartet']}), "
            f"80-%-Spanne {prognose['spanne']}, Sicherheit {prognose['sicherheit']}"
        )
        if prognose.get("begruendung"):
            z.append(prognose["begruendung"])
        if prognose.get("modell_hinweis"):
            z.append(prognose["modell_hinweis"])
    elif prognose_grund:
        z.append(prognose_grund)          # z. B. „Keine Prognose für die erste Handelsstunde …“
    else:
        z.append("Prognose: für diesen Markt gerade keine (geschlossen oder Modell noch nicht trainiert).")
    z.append("")
    z.append(HINWEIS)
    if dashboard_url:
        z.append(f"Dashboard: {dashboard_url}")
    return "\n".join(z)
