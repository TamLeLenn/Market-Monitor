"""Abschnitt "Wie gut ist die Prognose?" für Dashboard, Wochenbericht und Textbericht."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..config import Konfiguration
from ..daten.speicher import Datenbank
from ..zeit import datum_text, zahl
from .auswertung import MODELLE, Kennzahlen, backtest_tabelle, kennzahlen, live_tabelle

URTEIL_TEXT = {
    "besser": "besser als „bleibt gleich“",
    "schlechter": "schlechter als „bleibt gleich“",
    "gleich": "kein messbarer Unterschied",
}
SPALTEN = ["Markt (Anzahl)", "Ø Fehler Prognose", "Ø Fehler „bleibt gleich“", "In 80-%-Spanne",
           "Richtung richtig", "Trend: Richtung richtig", "Urteil"]
FARBEN = {"e_ensemble": "#e76624", "e_analog": "#00a888", "e_gbm": "#d28e05", "e_basis2": "#e24d8b"}


def _quote(n: int, q: float | None) -> str:
    return "–" if not n or q is None else f"{zahl(100 * q, 0)} % ({zahl(n, 0)})"


def _pp(x: float) -> str:
    return zahl(100 * x, 3) + " %"


def _zeile(name: str, k: Kennzahlen) -> dict:
    return {
        "zellen": [f"{name} ({zahl(k.n, 0)})", _pp(k.fehler["e_ensemble"]), _pp(k.fehler["e_basis1"]),
                   "–" if k.abdeckung is None else zahl(100 * k.abdeckung, 0) + " %",
                   _quote(k.richtung_n, k.richtung_quote), _quote(k.trend_n, k.trend_quote)],
        "urteil": k.urteil, "urteil_text": URTEIL_TEXT[k.urteil],
    }


def _modellvergleich(k: Kennzahlen, wer: str = "alle Märkte") -> str:
    teile = []
    for spalte, name in MODELLE.items():
        teile.append(f"{name} {_pp(k.fehler[spalte])}")
    return f"Ø Fehler aller Modelle ({wer}): " + " · ".join(teile) + "."


def guete_dashboard(cfg: Konfiguration, db: Datenbank) -> dict | None:
    bt = backtest_tabelle(db)
    live = live_tabelle(db)
    bt = bt[bt["markt"].isin(cfg.ids)] if not bt.empty else bt          # entfernte Märkte nicht mehr zeigen
    live = live[live["markt"].isin(cfg.ids)] if not live.empty else live
    if bt.empty and live.empty:
        return None
    schwelle = float(cfg.prognose["seitwaerts_anteil"])
    namen = {m.id: m.name for m in cfg.maerkte}
    zeilen, urteile = [], []
    mit_firmen = bool(cfg.firmen)
    gruppen = [("Alle Märkte", cfg.hauptmaerkte), ("Alle Firmen", cfg.firmen)]
    gesamt_bt = None
    if not bt.empty:
        for titel, liste in gruppen:
            ids = [m.id for m in liste]
            teil = bt[bt["markt"].isin(ids)]
            if teil.empty:
                continue
            for m in liste:
                d = bt[bt["markt"] == m.id]
                if d.empty:
                    continue
                k = kennzahlen(d, schwelle)
                urteile.append((m.name, k))
                zeilen.append(_zeile(m.name, k))
            zeilen.append(_zeile(f"{titel} (Rückblick)", kennzahlen(teil, schwelle)))
        gesamt_bt = kennzahlen(bt[bt["markt"].isin([m.id for m in cfg.maerkte])], schwelle)
    gesamt_live = None
    if not live.empty:
        seit = datum_text(live["zeit"].min())
        gesamt_live = kennzahlen(live, schwelle)
        for titel, liste in gruppen:
            teil = live[live["markt"].isin([m.id for m in liste])]
            if teil.empty:
                continue
            zeilen.append(_zeile(f"{titel} (live seit {seit})", kennzahlen(teil, schwelle)))
            for m in liste:
                d = live[live["markt"] == m.id]
                if len(d) >= 50:
                    zeilen.append(_zeile(f"{m.name} (live)", kennzahlen(d, schwelle)))

    # Ehrliches Fazit
    fazit = []
    if gesamt_bt is not None:
        besser = [n for n, k in urteile if k.urteil == "besser"]
        schlechter = [n for n, k in urteile if k.urteil == "schlechter"]
        zeitraum = f"{datum_text(bt['zeit'].min())} bis {datum_text(bt['zeit'].max())}"
        if besser:
            fazit.append(f"Im Rückblick ({zeitraum}) war die Gesamtprognose bei {', '.join(besser)} messbar genauer als „Kurs bleibt gleich“.")
        else:
            fazit.append(f"Ehrliches Ergebnis des Rückblicks ({zeitraum}): Bei keinem Markt war die Gesamtprognose messbar genauer als die einfache Annahme „Kurs bleibt gleich“.")
        if schlechter:
            fazit.append(f"Schlechter als „bleibt gleich“ war sie bei: {', '.join(schlechter)}.")
        anteil_richtung = gesamt_bt.richtung_n / gesamt_bt.n if gesamt_bt.n else 0
        if anteil_richtung < 0.05:
            fazit.append("Die Richtung der nächsten Stunde ist praktisch nicht vorhersagbar – deshalb lautet die Gesamtprognose fast immer „seitwärts“. "
                         "Das ist Absicht: Die Gewichte werden aus dem Rückblick gelernt, und Modelle ohne echten Nutzen bekommen Gewicht 0.")
        if gesamt_bt.abdeckung is not None:
            fazit.append(f"Verlässlich ist dagegen die Spanne: Der Kurs lag in {zahl(100 * gesamt_bt.abdeckung, 0)} % der Fälle in der 80-%-Spanne "
                         f"(Ziel: 80 %; die einfache Spanne von „bleibt gleich“ traf in {zahl(100 * (gesamt_bt.abdeckung_b1 or 0), 0)} %).")
    if gesamt_live is not None and gesamt_live.n >= 30:
        fazit.append(f"Live ({zahl(gesamt_live.n, 0)} ausgewertete Prognosen): Ø Fehler {_pp(gesamt_live.fehler['e_ensemble'])} gegenüber "
                     f"{_pp(gesamt_live.fehler['e_basis1'])} bei „bleibt gleich“, {zahl(100 * (gesamt_live.abdeckung or 0), 0)} % in der 80-%-Spanne.")
    elif gesamt_live is None or gesamt_live.n < 30:
        fazit.append("Live-Auswertung: Jede Prognose wird eine Stunde später automatisch geprüft. Aussagekräftig wird das nach einigen Tagen.")

    erklaerung = [
        "Rückblick = Walk-forward-Backtest: Das Modell wurde Woche für Woche nur mit den Daten trainiert, die damals bekannt waren, und hat dann die folgende Woche vorhergesagt.",
        "Richtung richtig: Anteil der Prognosen „steigt“/„fällt“, bei denen der Kurs wirklich so lief (in Klammern: Anzahl). 50 % = Münzwurf. "
        "„Trend“ = Vergleichsmodell „Trend setzt sich fort“.",
        "Ø Fehler: durchschnittlicher Abstand zwischen erwarteter und tatsächlicher Änderung. „Bleibt gleich“ ist der Maßstab, den jedes Modell schlagen muss. "
        "Urteil „besser“/„schlechter“ nur, wenn der Unterschied statistisch gesichert ist (gepaarter t-Test, |t| > 2) und mindestens 0,5 % beträgt.",
    ]
    basis = gesamt_bt or gesamt_live
    if basis is not None:
        erklaerung.append(_modellvergleich(basis, "alle Märkte und Firmen" if mit_firmen else "alle Märkte"))
    if mit_firmen:
        erklaerung.append("Firmen werden nach denselben Regeln geprüft wie die Märkte. Eine Firma erscheint hier erst, "
                          "wenn es genug Kursgeschichte für einen ehrlichen Rückblick gibt (bei frischen Börsengängen nach einigen Monaten).")

    # Verlauf über die Zeit: Fehler relativ zu "bleibt gleich", gleitend über 4 Wochen
    verlauf = None
    quelle = bt
    if not live.empty:
        quelle = pd.concat([bt[bt["zeit"] < live["zeit"].min()] if not bt.empty else bt, live], ignore_index=True)
    quelle = quelle.dropna(subset=["ist"])
    if len(quelle) > 200:
        b = quelle["zeit"].dt.tz_convert("Europe/Berlin").dt.tz_localize(None)
        woche = b.dt.normalize() - pd.to_timedelta(b.dt.dayofweek, unit="D")   # Montag der Woche (deutsche Zeit)
        serien = []
        x = None
        basis_fehler = quelle["ist"].abs().groupby(woche).sum().rolling(4, min_periods=2).sum()
        for spalte in ("e_ensemble", "e_analog", "e_gbm", "e_basis2"):
            f = (quelle["ist"] - quelle[spalte].fillna(0.0)).abs().groupby(woche).sum().rolling(4, min_periods=2).sum()
            rel = (f / basis_fehler - 1.0) * 100.0
            if x is None:
                x = [int(pd.Timestamp(t).value // 10**6) for t in rel.index]   # deutsche Uhrzeit wie in allen Charts
            serien.append({"name": MODELLE[spalte], "werte": [None if not np.isfinite(v) else round(float(v), 2) for v in rel],
                           "farbe": FARBEN[spalte], "gestrichelt": spalte == "e_basis2"})
        verlauf = {"titel": "Fehler im Vergleich zu „Kurs bleibt gleich“ über die Zeit (gleitend über 4 Wochen, "
                            + ("alle Märkte und Firmen). " if mit_firmen else "alle Märkte). ") +
                            "Unter der 0-Linie = genauer, darüber = ungenauer.",
                   "x": x, "serien": serien, "referenz": 0, "referenz_name": "Kurs bleibt gleich", "stellen": 1}
    return {"fazit": " ".join(fazit), "erklaerung": erklaerung, "spalten": SPALTEN, "zeilen": zeilen, "verlauf": verlauf}


def guete_kurztext(cfg: Konfiguration, db: Datenbank) -> str:
    bt = backtest_tabelle(db)
    if bt.empty:
        return "Noch kein Rückblick vorhanden."
    k = kennzahlen(bt, float(cfg.prognose["seitwaerts_anteil"]))
    return (f"Rückblick 12 Monate: Ø Fehler {_pp(k.fehler['e_ensemble'])} (bleibt gleich: {_pp(k.fehler['e_basis1'])}), "
            f"{zahl(100 * (k.abdeckung or 0), 0)} % in der 80-%-Spanne – {URTEIL_TEXT[k.urteil]}.")
