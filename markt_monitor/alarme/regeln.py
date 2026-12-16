"""Die fünf Alarm-Regeln a–e als einfache, einzeln testbare Funktionen.

Alle Änderungen sind Anteile (0.024 = 2,4 %), Schwellen aus config.yaml in Prozent.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..zeit import prozent, zahl

REGEL_NAMEN = {
    "a": "Starke Bewegung",
    "b": "Starke Tagesbewegung",
    "c": "Überraschende Bewegung",
    "d": "Ungewöhnliche Entkopplung",
    "e": "Eröffnungslücke",
}


@dataclass
class Treffer:
    regel: str
    beschreibung: str
    wert: float                     # die maßgebliche Kursänderung
    zusatz: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return REGEL_NAMEN[self.regel]


def _ok(x) -> bool:
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


# --- a) Starke Bewegung -----------------------------------------------------
def regel_a(aenderung_1h: float | None, schwelle_prozent: float, bezug_text: str = "in 1 Std.") -> Treffer | None:
    if not _ok(aenderung_1h) or abs(aenderung_1h) * 100 < schwelle_prozent:
        return None
    return Treffer("a", f"{prozent(aenderung_1h)} {bezug_text} (Schwelle {zahl(schwelle_prozent, 1)} %)", aenderung_1h)


# --- b) Starke Tagesbewegung, gestuft ---------------------------------------
def tagesstufe(aenderung_tag: float, schwelle_prozent: float, stufe_prozent: float) -> float | None:
    """Erreichte Stufe in Prozent: Schwelle, Schwelle+1, Schwelle+2 … (None = unter der Schwelle)."""
    p = abs(aenderung_tag) * 100
    if p < schwelle_prozent:
        return None
    if stufe_prozent <= 0:
        return schwelle_prozent
    k = math.floor((p - schwelle_prozent) / stufe_prozent + 1e-9)
    return round(schwelle_prozent + k * stufe_prozent, 6)


def regel_b(
    aenderung_tag: float | None,
    schwelle_prozent: float,
    stufe_prozent: float,
    bisherige_stufe: float | None,
    bezug_text: str = "seit dem letzten Schlusskurs",
) -> Treffer | None:
    """Einmal pro Markt, Tag und Richtung – danach erst wieder bei der nächsten vollen Stufe."""
    if not _ok(aenderung_tag):
        return None
    stufe = tagesstufe(aenderung_tag, schwelle_prozent, stufe_prozent)
    if stufe is None or (bisherige_stufe is not None and stufe <= bisherige_stufe + 1e-9):
        return None
    zusatz_text = "" if bisherige_stufe is None else f", nächste Stufe nach {zahl(bisherige_stufe, 0)} %"
    return Treffer(
        "b",
        f"{prozent(aenderung_tag)} {bezug_text} (Stufe {zahl(stufe, 0)} %{zusatz_text})",
        aenderung_tag,
        {"stufe": stufe, "richtung": 1 if aenderung_tag > 0 else -1},
    )


# --- c) Überraschende Bewegung ---------------------------------------------
def regel_c(aenderung_1h: float | None, uebliche_schwankung: float | None, schwelle_sigma: float) -> Treffer | None:
    if not _ok(aenderung_1h) or not _ok(uebliche_schwankung) or uebliche_schwankung <= 0:
        return None
    z = abs(aenderung_1h) / uebliche_schwankung
    if z <= schwelle_sigma:
        return None
    return Treffer(
        "c",
        f"{prozent(aenderung_1h)} in 1 Std. – {zahl(z, 1)}-mal so stark wie die übliche Stundenschwankung "
        f"(±{prozent(uebliche_schwankung, 2, vorzeichen=False)}, Schwelle {zahl(schwelle_sigma, 1)}-fach)",
        aenderung_1h,
        {"sigma": z},
    )


# --- d) Ungewöhnliche Entkopplung --------------------------------------------
@dataclass
class Entkopplungsmodell:
    """Lineare Beziehung: erwartete Stundenänderung = Summe(beta_k * Änderung_k)."""
    partner: list[str]
    beta: np.ndarray
    r2: float
    rest_sigma: float               # Standardabweichung der unerklärten Bewegung
    n: int


def schaetze_entkopplungsmodell(y: np.ndarray, x: np.ndarray, partner: list[str]) -> Entkopplungsmodell | None:
    """y: Renditen des Marktes (n), x: Renditen der Partner (n × k), fehlende Partnerwerte = 0."""
    gut = np.isfinite(y)
    y, x = y[gut], np.nan_to_num(x[gut])
    n = len(y)
    if n < 50 or x.shape[1] == 0:
        return None
    xtx = x.T @ x
    lam = 1e-6 * float(np.trace(xtx)) / x.shape[1] + 1e-18  # winzige Regularisierung für stabile Lösungen
    beta = np.linalg.solve(xtx + lam * np.eye(x.shape[1]), x.T @ y)
    rest = y - x @ beta
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - float(np.sum(rest ** 2)) / ss_tot if ss_tot > 0 else 0.0
    return Entkopplungsmodell(partner, beta, r2, float(np.std(rest, ddof=x.shape[1])), n)


def regel_d(
    aenderung_1h: float | None,
    partner_aenderungen: dict[str, float | None],
    modell: Entkopplungsmodell | None,
    schwelle_sigma: float,
    min_r2: float,
    namen: dict[str, str] | None = None,
) -> Treffer | None:
    if not _ok(aenderung_1h) or modell is None or modell.r2 < min_r2 or modell.rest_sigma <= 0:
        return None
    x = np.array([partner_aenderungen.get(p) if _ok(partner_aenderungen.get(p)) else 0.0 for p in modell.partner])
    aktiv = [p for p in modell.partner if _ok(partner_aenderungen.get(p))]
    if not aktiv:
        return None  # kein verwandter Markt handelt gerade – Regel d ist dann nicht aussagekräftig
    erwartet = float(x @ modell.beta)
    z = (aenderung_1h - erwartet) / modell.rest_sigma
    if abs(z) <= schwelle_sigma:
        return None
    namen = namen or {}
    beitraege = sorted(
        ((p, b * (partner_aenderungen.get(p) or 0.0)) for p, b in zip(modell.partner, modell.beta) if p in aktiv),
        key=lambda t: -abs(t[1]),
    )[:3]
    begruendet = ", ".join(f"{namen.get(p, p)} {prozent(partner_aenderungen[p])}" for p, _ in beitraege)
    return Treffer(
        "d",
        f"{prozent(aenderung_1h)} in 1 Std., erwartet wären {prozent(erwartet)} gewesen "
        f"(aufgrund von {begruendet}) – Abweichung {zahl(abs(z), 1)}-fach (Schwelle {zahl(schwelle_sigma, 1)})",
        aenderung_1h,
        {"erwartet": erwartet, "sigma": abs(z), "r2": modell.r2},
    )


# --- e) Eröffnungslücke ------------------------------------------------------
def regel_e(luecke: float | None, pause_stunden: float, schwelle_prozent: float, min_pause_stunden: float) -> Treffer | None:
    if not _ok(luecke) or pause_stunden < min_pause_stunden or abs(luecke) * 100 < schwelle_prozent:
        return None
    richtung = "über" if luecke > 0 else "unter"
    return Treffer(
        "e",
        f"Eröffnung {prozent(luecke)} {richtung} dem letzten Schlusskurs (Schwelle {zahl(schwelle_prozent, 1)} %)",
        luecke,
    )
