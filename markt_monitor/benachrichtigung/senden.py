"""Push-Nachrichten über ntfy (Standard) und/oder Telegram.

Geheimnisse kommen ausschließlich aus Umgebungsvariablen (GitHub-Secrets):
  NTFY_TOPIC            langer Zufallsname deines ntfy-Themas
  NTFY_TOKEN            (optional) Zugangs-Token, falls du ein geschütztes Thema nutzt
  TELEGRAM_BOT_TOKEN    Token deines Telegram-Bots
  TELEGRAM_CHAT_ID      deine Chat-ID
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

import requests

from ..config import Konfiguration

log = logging.getLogger(__name__)

NTFY_MAX_BYTES = 3900          # ntfy macht längere Texte zu Anhängen
TELEGRAM_MAX_ZEICHEN = 4000


@dataclass
class Nachricht:
    titel: str
    text: str
    hoch: bool = False          # hohe Dringlichkeit
    tags: list[str] = field(default_factory=list)
    link: str = ""


@dataclass
class Zustellung:
    erfolgreich: list[str] = field(default_factory=list)
    fehler: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.erfolgreich)


def _kuerzen_bytes(text: str, max_bytes: int) -> str:
    b = text.encode("utf-8")
    if len(b) <= max_bytes:
        return text
    return b[: max_bytes - 20].decode("utf-8", errors="ignore").rstrip() + "\n… (gekürzt)"


def sende_ntfy(cfg: Konfiguration, n: Nachricht, sitzung=requests) -> None:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        raise RuntimeError("Secret NTFY_TOPIC fehlt")
    server = (cfg.benachrichtigung.get("ntfy_server") or "https://ntfy.sh").rstrip("/")
    daten = {
        "topic": topic,
        "title": n.titel,
        "message": _kuerzen_bytes(n.text, NTFY_MAX_BYTES),
        "priority": 4 if n.hoch else 3,
    }
    if n.tags:
        daten["tags"] = n.tags
    if n.link:
        daten["click"] = n.link
    kopf = {}
    if os.environ.get("NTFY_TOKEN"):
        kopf["Authorization"] = f"Bearer {os.environ['NTFY_TOKEN']}"
    r = sitzung.post(server, json=daten, headers=kopf, timeout=20)
    if r.status_code >= 400:
        raise RuntimeError(f"ntfy antwortete mit {r.status_code}: {r.text[:200]}")


def sende_telegram(cfg: Konfiguration, n: Nachricht, sitzung=requests) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        raise RuntimeError("Secrets TELEGRAM_BOT_TOKEN und/oder TELEGRAM_CHAT_ID fehlen")
    text = f"{'🔴 ' if n.hoch else ''}{n.titel}\n\n{n.text}"
    if len(text) > TELEGRAM_MAX_ZEICHEN:
        text = text[: TELEGRAM_MAX_ZEICHEN - 15] + "\n… (gekürzt)"
    r = sitzung.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat, "text": text, "disable_web_page_preview": True,
              "disable_notification": False},
        timeout=20,
    )
    if r.status_code >= 400:
        # Token nie ins Protokoll schreiben
        raise RuntimeError(f"Telegram antwortete mit {r.status_code}: {r.text[:200]}")


def sende(cfg: Konfiguration, n: Nachricht, versuche: int = 3) -> Zustellung:
    """Sendet über die in config.yaml gewählten Kanäle; Fehler werden gesammelt, nie geworfen."""
    import time

    kanal = cfg.benachrichtigung.get("kanal", "ntfy")
    wege = []
    if kanal in ("ntfy", "beide"):
        wege.append(("ntfy", sende_ntfy))
    if kanal in ("telegram", "beide"):
        wege.append(("telegram", sende_telegram))
    erg = Zustellung()
    for name, funktion in wege:
        for i in range(versuche):
            try:
                funktion(cfg, n)
                erg.erfolgreich.append(name)
                break
            except RuntimeError as e:
                if "fehlt" in str(e):  # fehlendes Secret: Wiederholen bringt nichts
                    erg.fehler[name] = str(e)
                    break
                erg.fehler[name] = str(e)
            except requests.RequestException as e:
                erg.fehler[name] = f"Verbindungsfehler: {type(e).__name__}"
            if i < versuche - 1:
                time.sleep(2 * (i + 1))
        if name in erg.erfolgreich:
            erg.fehler.pop(name, None)
    for name, f in erg.fehler.items():
        log.warning("Push über %s fehlgeschlagen: %s", name, f)
    return erg
