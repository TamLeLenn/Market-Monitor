"""Gemeinsame Hilfen für die Tests: echte config.yaml, Datenbank im Arbeitsspeicher, künstliche Kurse."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from markt_monitor.config import lade_konfiguration  # noqa: E402
from markt_monitor.daten.speicher import Datenbank  # noqa: E402


# Die Tests nutzen eine feste Test-Konfiguration (alle früheren Märkte und einige Firmen),
# damit sie nicht davon abhängen, was gerade in der echten config.yaml eingetragen ist.
TEST_CONFIG = Path(__file__).resolve().parent / "testdaten" / "config.yaml"


@pytest.fixture
def cfg():
    return lade_konfiguration(TEST_CONFIG)


@pytest.fixture
def db():
    d = Datenbank(":memory:")
    yield d
    d.schliessen()


def xetra_kerzen(tage: list[str], preise: list[list[float]] | None = None, start: float = 20000.0,
                 seed: int = 1, vol: float = 0.002) -> pd.DataFrame:
    """Stundenkerzen wie beim DAX: 08:00–16:00 UTC (9 Kerzen pro Tag, letzte nur 30 Min.)."""
    rng = np.random.default_rng(seed)
    zeilen, idx = [], []
    p = start
    for i, tag in enumerate(tage):
        for h in range(9):
            t = pd.Timestamp(f"{tag} {8 + h:02d}:00", tz="UTC")
            o = p
            if preise is not None:
                p = preise[i][h]
            else:
                p = p * (1 + rng.normal(0, vol))
            zeilen.append({"open": o, "high": max(o, p), "low": min(o, p), "close": p, "volume": 1.0, "verdaechtig": 0})
            idx.append(t)
    return pd.DataFrame(zeilen, index=pd.DatetimeIndex(idx))


def werktage(von: str, bis: str) -> list[str]:
    tage = pd.bdate_range(von, bis)
    return [d.strftime("%Y-%m-%d") for d in tage]
