# Markt-Monitor

Überwacht stündlich die Werte aus dem eigenen Depot – zurzeit den **SPDR MSCI World Small Cap ETF**
(Xetra) und **Bitcoin** sowie die **Firmen** Nvidia, Lundin Mining und Vertiv –, schickt bei starken
Bewegungen eine Push-Nachricht aufs Handy, erstellt für jeden offenen Wert eine Prognose für die nächste
Stunde und prüft ehrlich, wie gut diese Prognosen wirklich sind. Gespeichert werden nur Kurse – keine
Stückzahlen und keine Depotwerte.

Alles läuft kostenlos auf GitHub: GitHub Actions rechnet jede Stunde, GitHub Pages zeigt das Dashboard.
Du brauchst keinen eigenen Server und keinen Computer, der durchläuft.

> **Schätzung, keine Anlageberatung.** Die Prognosen sind statistische Schätzungen. Der Rückblick-Test
> (siehe unten) zeigt: Die Richtung der nächsten Stunde lässt sich praktisch nicht vorhersagen.

---

## Inhalt

1. [Was der Markt-Monitor macht](#1-was-der-markt-monitor-macht)
2. [Einrichtung Schritt für Schritt](#2-einrichtung-schritt-für-schritt)
3. [Märkte hinzufügen oder entfernen](#3-märkte-hinzufügen-oder-entfernen) – und [Firmen](#firmen-hinzufügen-oder-entfernen)
4. [Die Alarmregeln](#4-die-alarmregeln)
5. [Die Prognose](#5-die-prognose)
6. [Wie gut ist die Prognose? – Ehrliche Ergebnisse](#6-wie-gut-ist-die-prognose--ehrliche-ergebnisse)
7. [Das Musterdepot](#7-das-musterdepot)
8. [Optionale Extras: Telegram und Claude-Erklärung](#8-optionale-extras-telegram-und-claude-erklärung)
9. [Betrieb, Datenspeicherung, Fehler](#9-betrieb-datenspeicherung-fehler)
10. [Für Neugierige: Programm lokal ausführen](#10-für-neugierige-programm-lokal-ausführen)

---

## 1. Was der Markt-Monitor macht

| Wann | Was |
|---|---|
| **Jede Stunde** (kurz nach der vollen Stunde) | neue Kurse laden, Alarmregeln prüfen, Prognosen erstellen, frühere Prognosen auswerten, Dashboard aktualisieren |
| **Sonntags** (17:37 Uhr Winterzeit / 18:37 Uhr Sommerzeit) | Rückblick-Test über 12 Monate, Modelle neu trainieren, Musterdepot-Wochenbilanz als Push |
| **Bei Störungen** | nach 3 fehlgeschlagenen Läufen hintereinander eine Push-Nachricht, nach der Erholung eine Entwarnung |

- **Handelszeiten und Feiertage** werden je Börse berücksichtigt. Ein geschlossener Markt wird weder geprüft
  noch prognostiziert und im Dashboard als „geschlossen“ angezeigt. Bitcoin handelt rund um die Uhr.
- **Fehlerhafte Kurse** (Preis 0, unplausible Sprünge, z. B. über 20 % bei einem Index) werden erkannt und
  ignoriert statt Fehlalarme auszulösen.
- **Abruf fehlgeschlagen?** Bis zu 3 neue Versuche, danach wird protokolliert und weitergemacht.
  Fällt ein Teil aus (z. B. die Nachrichten), läuft der Rest trotzdem.
- **Alle Zeiten** sind deutsche Zeit (Europe/Berlin).

Das **Dashboard** (für das Handy gemacht, dunkles Design) zeigt:
eine Ampel-Übersicht aller Märkte, je Markt einen Chart (24 Std. / 7 Tage / 30 Tage) mit Prognose-Band,
die Alarme der letzten 7 Tage, „Wie gut ist die Prognose?“, das Musterdepot, die Zusammenhänge zwischen
den Märkten und den Zeitpunkt der letzten Aktualisierung.

---

## 2. Einrichtung Schritt für Schritt

Du brauchst: ein GitHub-Konto (kostenlos) und ein Smartphone. Dauer: etwa 20 Minuten.

### Schritt 1 – GitHub-Konto

1. Öffne <https://github.com/signup> und lege ein kostenloses Konto an.
2. Bestätige deine E-Mail-Adresse.
3. Empfehlung: Unter *Settings → Password and authentication* die Zwei-Faktor-Anmeldung einschalten.

### Schritt 2 – Repository (Projektordner) anlegen

1. Oben rechts auf **+** → **New repository**.
2. *Repository name*: z. B. `Market-Monitor`
3. **Public** auswählen. (Nur bei öffentlichen Repositories sind GitHub Pages und die stündlichen Läufe
   kostenlos. Geheimnisse wie dein ntfy-Topic sind trotzdem geschützt, siehe Schritt 4.)
4. **Create repository** – und den Code dieses Projekts hineinladen.

### Schritt 3 – Den geheimen Kanalnamen festlegen und die ntfy-App einrichten

ntfy ist ein kostenloser Push-Dienst. Jeder, der den Kanalnamen („Topic“) kennt, kann die Nachrichten lesen –
deshalb nimmst du einen **langen Zufallsnamen**, z. B. `mm-` gefolgt von 30 zufälligen Buchstaben und Ziffern.
Tipp: Lass dir von deinem Passwort-Manager ein Passwort aus Buchstaben und Ziffern (ohne Sonderzeichen) erzeugen.

**iPhone:**
1. Im App Store „**ntfy**“ (von Philipp Heckel) installieren und öffnen.
2. Mitteilungen erlauben, wenn gefragt.
3. Auf **+** tippen, deinen Kanalnamen eintragen, Server unverändert lassen (`ntfy.sh`), **Subscribe**.

**Android:**
1. Im Google Play Store (oder F-Droid) „**ntfy**“ installieren und öffnen.
2. Auf **+** tippen, deinen Kanalnamen eintragen, *Use another server* **nicht** anhaken, **Subscribe**.
3. Damit die Nachrichten sofort kommen: Akku-Optimierung für ntfy ausschalten, wenn die App das vorschlägt.

### Schritt 4 – Das Geheimnis bei GitHub hinterlegen (Secret)

1. Im Repository: **Settings** → links **Secrets and variables** → **Actions**.
2. **New repository secret**.
3. *Name*: `NTFY_TOPIC` – *Secret*: dein Kanalname aus Schritt 3 (genau gleich geschrieben).
4. **Add secret**.

Secrets sind verschlüsselt, niemand außer den Abläufen in deinem Repository kann sie lesen – auch nicht bei
einem öffentlichen Repository. Sie stehen nirgends im Code.

Optional (nur wenn du die Extras nutzt, siehe Abschnitt 8): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `ANTHROPIC_API_KEY`.

### Schritt 5 – GitHub Pages (das Dashboard) einschalten

1. **Settings** → links **Pages**.
2. Unter *Build and deployment* → *Source*: **GitHub Actions** auswählen. (Mehr ist nicht zu tun.)

Das Dashboard erscheint nach dem ersten Lauf unter `https://DEINNAME.github.io/REPOSITORY-NAME/`,
also z. B. <https://tamlelenn.github.io/Market-Monitor/>.

### Schritt 6 – Erster Start

1. Reiter **Actions**. Falls ein Hinweis erscheint, dass Workflows deaktiviert sind:
   **I understand my workflows, go ahead and enable them**.
2. Links **Stündlicher Lauf** → rechts **Run workflow** → **Run workflow**.
3. Der erste Lauf dauert etwa 4–6 Minuten: Er lädt rund 2 Jahre Kursgeschichte, macht den Rückblick-Test
   und trainiert die Modelle. Danach dauert jeder Lauf nur noch 1–2 Minuten (fast alles davon ist die
   Einrichtung bei GitHub; die eigentliche Rechnung braucht wenige Sekunden).
4. Grüner Haken = alles gut. Danach läuft alles automatisch jede Stunde.

> Hinweis: GitHub startet stündliche Abläufe manchmal mit 5–30 Minuten Verspätung. Das ist normal.

### Schritt 7 – Probe-Nachricht

1. **Actions** → links **Probe-Nachricht senden** → **Run workflow**.
2. Nach etwa einer Minute kommt eine Nachricht „🧪 Probe: …“ (für den ersten Markt in `config.yaml`) mit einem Beispieltext.
   Am Ende steht ein *Technik-Check*, ob die Nachrichten-Feeds erreichbar waren.

Kommt nichts an? Prüfe, ob der Kanalname in der App und im Secret `NTFY_TOPIC` exakt gleich ist.

### Wichtig: 60-Tage-Regel von GitHub

Bei öffentlichen Repositories schaltet GitHub zeitgesteuerte Abläufe ab, wenn 60 Tage lang niemand etwas am
Repository verändert hat. Du bekommst vorher eine E-Mail von GitHub. Dann genügt ein Klick auf den Link in der
E-Mail (oder unter **Actions** beim Ablauf auf **Enable workflow**). Die beiden Abläufe schalten sich außerdem
gegenseitig wieder ein, solange einer davon noch läuft.

---

## 3. Märkte hinzufügen oder entfernen

Alle Einstellungen stehen in **`config.yaml`** – du kannst die Datei direkt auf github.com bearbeiten
(Datei öffnen → Stift-Symbol → *Commit changes*). Der nächste Lauf übernimmt die Änderung.

Beispiel – SAP-Aktie hinzufügen (unter `maerkte:` einfügen, mit Leerzeichen eingerückt, nie mit Tabulator):

```yaml
  - id: sap
    name: SAP
    ticker: "SAP.DE"
    typ: aktie
    kalender: XETR
    stichworte: [SAP, Walldorf]
```

- **ticker**: das Kürzel bei Yahoo Finance (auf finance.yahoo.com suchen).
- **typ**: `index`, `etf`, `aktie`, `devisen`, `rohstoff` oder `krypto` (bestimmt Plausibilitätsgrenzen und Handelskosten).
- **waehrung** (optional): z. B. `EUR` oder `USD` – nur für die Anzeige im Dashboard.
- **kalender**: Börse für Handelszeiten und Feiertage:

| Code | Börse | Code | Börse |
|---|---|---|---|
| `XETR` | Xetra (Deutschland) | `XNYS` | New York Stock Exchange |
| `XNAS` | Nasdaq | `XLON` | London |
| `XPAR` | Paris | `XSWX` | Schweiz |
| `XTKS` | Tokio | `XHKG` | Hongkong |
| `CMES` | US-Terminbörse (Öl, Gold …) | `FX` | Devisenmarkt (So. 23 Uhr bis Fr. 23 Uhr) |
| `24/7` | rund um die Uhr (Krypto) | | |

Entfernen: den Block des Marktes löschen. Er verschwindet beim nächsten Lauf aus Dashboard, Musterdepot und
Wochenbericht. Beim nächsten Lauf werden für einen neuen Markt automatisch 2 Jahre Kursgeschichte geladen und
die Modelle neu trainiert (dieser Lauf dauert dann einige Minuten länger).

**Wenige oder viele Werte:** Bei bis zu 10 Werten insgesamt werden in der Korrelationstabelle, bei den
Vorlaufeffekten und bei Alarmregel d alle Werte miteinander verglichen (also auch Firmen untereinander,
z. B. Vertiv mit Nvidia). Bei mehr Werten nur die Märkte untereinander, damit die Übersicht lesbar bleibt.

Auch alle **Alarmschwellen**, die **Prognose-Einstellungen** und die **Kosten im Musterdepot** stehen in
`config.yaml` und sind dort kommentiert.

### Firmen hinzufügen oder entfernen

Einzelne Aktien haben im Dashboard einen eigenen Bereich **„Firmen“** (Kacheln, Kursverlauf, Prognose) und im
Musterdepot und im Wochenbericht einen eigenen Block. Eine Firma braucht in `config.yaml` unter `firmen:` nur
zwei Zeilen – Name und Yahoo-Kürzel:

```yaml
firmen:
  - name: Nvidia
    ticker: "NVDA"
  - name: Rheinmetall
    ticker: "RHM.DE"
```

Alles andere ergänzt das Programm aus der Endung des Kürzels: ohne Endung = US-Börse (Dollar),
`.DE` = Xetra (Euro), `.TO` = Toronto (kanadische Dollar), `.L` = London, `.PA` = Paris, `.SW` = Schweiz,
`.T` = Tokio, `.HK` = Hongkong. Optional je Firma: `stichworte:` (Begriffe für passende Schlagzeilen),
`suche:` (Google-News-Suche, Standard „Name Aktie“), `kalender:` und eigene `alarme:`.

Entfernen: die zwei Zeilen der Firma löschen.

**Alarm-Schwellen für Firmen** (Abschnitt `firmen_alarme:`): Einzelne Aktien schwanken stärker als ganze Märkte,
daher gelten höhere Schwellen – **3 % in einer Stunde, 4 % seit dem letzten Schlusskurs, Eröffnungslücke ab 3 %**.
Die Regeln c (ungewöhnlich stark) und d (gegen den Trend) gelten wie bei den Märkten. Alles ist in
`config.yaml` änderbar, auch für eine einzelne Firma.

**Wichtig zur Prognose:**
- Firmen lernen aus den Märkten (zurzeit dem Small-Cap-ETF und Bitcoin), aber **nicht umgekehrt**: Die
  Prognosen der Märkte bleiben exakt gleich, egal welche Firmen eingetragen sind (ein automatischer Test prüft das).
- Eine Prognose gibt es erst, wenn mindestens 300 eigene Vorhersagen im Rückblick geprüft werden konnten. Bei einem
  frischen Börsengang dauert das etwa 4 Monate; bis dahin steht im Dashboard, ab wann ungefähr mit einer
  Prognose zu rechnen ist. Kurs, Alarme und Schlagzeilen laufen sofort.

---

## 4. Die Alarmregeln

Geprüft wird nur, wenn der Markt seit der letzten Prüfung gehandelt hat und die Daten frisch sind.

| Regel | Auslöser (Standard) | Priorität |
|---|---|---|
| **a** Stundenbewegung | ≥ 2 % seit der letzten Prüfung (Bitcoin: 3 %) | normal |
| **b** Tagesbewegung | ≥ 2 % seit dem letzten Schlusskurs (Bitcoin: 5 % in 24 Std.). Einmal pro Tag, danach erneut bei jedem weiteren vollen Prozent | normal |
| **c** Ungewöhnlich stark | Stundenbewegung > 4 × die übliche Stundenschwankung der letzten 30 Handelstage | hoch |
| **d** Gegen den Trend | Bewegung weicht um > 3 × die übliche Abweichung von dem ab, was verwandte Märkte erwarten ließen | hoch |
| **e** Eröffnungslücke | Eröffnung ≥ 1,5 % über/unter dem letzten Schlusskurs | normal |

Für **Firmen** gelten eigene Schwellen: a) ≥ 3 % in einer Stunde, b) ≥ 4 % seit dem letzten Schlusskurs,
e) Lücke ≥ 3 %. Bei Regel d wird jeder Wert mit den anderen verglichen, die normalerweise mitlaufen
(z. B. „Vertiv fällt, obwohl Nvidia und Lundin Mining steigen“).

**Bremse:** höchstens 1 Alarm pro Markt in 3 Stunden – außer die Bewegung verstärkt sich um mindestens
1 Prozentpunkt.

Die Nachricht enthält: was passiert ist (Regel, Stärke, aktueller Kurs), wie sich verwandte Märkte bewegt haben,
mögliche Auslöser (aktuelle Schlagzeilen von tagesschau, CNBC und Google News),
die aktuelle Prognose, den Hinweis „Schätzung, keine Anlageberatung“ und einen Link zum Dashboard.

---

## 5. Die Prognose

Für jeden offenen Markt (ab der zweiten Handelsstunde) wird jede Stunde vorhergesagt, wie sich der Kurs
bis zur nächsten vollen Stunde verändert.

**Eingaben** – nur Daten, die zum Zeitpunkt der Prognose bekannt waren:
- *eigene Entwicklung*: Änderungen über 1, 3, 6 und 24 Stunden, Abstand zu gleitenden Durchschnitten,
  aktuelle Unruhe, Uhrzeit, Wochentag;
- *andere Märkte*: deren letzte Stundenänderungen (auch 1–2 Stunden verzögert), 6- und 24-Std.-Änderungen,
  gleitende Korrelation;
- *ähnliche Situationen*: das Muster der letzten 8 Stunden aller Märkte.

**Modelle:**

| Modell | Idee |
|---|---|
| Basis 1 „Kurs bleibt gleich“ | erwartet 0 % – der Maßstab, den alles schlagen muss |
| Basis 2 „Trend setzt sich fort“ | erwartet den Durchschnitt der letzten 6 Stundenänderungen |
| Modell A „ähnliche Situationen“ | sucht die 20 ähnlichsten Muster der Vergangenheit und schaut, was danach passierte |
| Modell B „LightGBM“ | lernt aus allen Eingaben (Entscheidungsbäume, bewusst vorsichtig eingestellt) |
| **Gesamtprognose** | gewichtete Mischung aus A, B und Trend. Die Gewichte werden **nur aus früheren echten Vorhersagen** gelernt. Ein Modell ohne Nutzen bekommt Gewicht 0 |

**Ausgabe je Markt:** Richtung (steigt / fällt / seitwärts – „seitwärts“, wenn die erwartete Änderung kleiner
als ¼ der üblichen Stundenschwankung ist), erwartete Änderung, 80-%-Spanne (aus den tatsächlichen früheren
Fehlern, berücksichtigt die Uhrzeit), Sicherheit (wie oft die Richtung in vergleichbaren Fällen stimmte),
eine kurze Begründung und die 3 ähnlichsten Situationen aus der Vergangenheit mit Datum.

Jede Live-Prognose wird gespeichert und eine Stunde später automatisch ausgewertet.
Sonntags werden die Modelle neu trainiert.

---

## 6. Wie gut ist die Prognose? – Ehrliche Ergebnisse

**Methode (Walk-forward-Backtest):** Das Programm tut so, als hätte es das letzte Jahr schon live gearbeitet.
Jede Woche wird nur mit den Daten trainiert, die damals bekannt waren, dann wird die folgende Woche
vorhergesagt. Kein Wert aus der Zukunft fließt ein – auch nicht in Gewichte, Spannen oder Normierungen.
Ein automatischer Test prüft das: Er verändert alle Kurse nach einem Stichtag und kontrolliert, dass sich
keine einzige Prognose vor dem Stichtag ändert.

**Ergebnis** (Rückblick 31.12.2025 bis 31.12.2026, Stand der Erstellung; aktuelle Werte stehen im Dashboard):

| Wert | Prognosen | Ø Fehler Gesamtprognose | Ø Fehler „bleibt gleich“ | Kurs in 80-%-Spanne | Richtung richtig¹ | Trend: Richtung richtig | Urteil |
|---|---:|---:|---:|---:|---:|---:|---|
| MSCI World Small Cap (ETF) | 1.967 | 0,175 % | 0,175 % | 79,7 % | – (0) | 48 % | kein messbarer Unterschied |
| Bitcoin | 8.759 | 0,321 % | 0,321 % | 79,6 % | – (0) | 47 % | kein messbarer Unterschied |
| **Alle Märkte** | 10.726 | 0,294 % | 0,294 % | 79,6 % | – (0) | 47 % | kein messbarer Unterschied |
| Nvidia | 1.241 | 0,441 % | 0,441 % | 77,3 % | – (0) | 52 % | kein messbarer Unterschied |
| Lundin Mining | 1.244 | 0,590 % | 0,590 % | 80,5 % | – (0) | 52 % | kein messbarer Unterschied |
| Vertiv | 1.240 | 0,687 % | 0,685 % | 78,8 % | 50 % (2) | 49 % | kein messbarer Unterschied |
| **Alle Firmen** | 3.725 | 0,573 % | 0,572 % | 78,9 % | 50 % (2) | 51 % | kein messbarer Unterschied |

¹ Anteil richtiger Richtungen bei den Prognosen „steigt“/„fällt“, in Klammern deren Anzahl. 50 % = Münzwurf.

Ø Fehler der Einzelmodelle, Märkte: Modell A 0,304 %, Modell B 0,296 %, Trend 0,328 %, „bleibt gleich“ 0,294 %.
Firmen: Modell A 0,583 %, Modell B 0,592 %, Trend 0,620 %, „bleibt gleich“ 0,572 %.

**Was das heißt – ehrlich:**
- **Kein Modell schlägt „Kurs bleibt gleich“.** Modell A, Modell B und der Trend liegen im Rückblick alle
  etwas *daneben*. Die Richtung der nächsten Stunde ist im Rahmen der Messgenauigkeit Zufall. Die
  Gesamtprognose erkennt das und gibt den Einzelmodellen Gewicht 0 – sie sagt deshalb praktisch immer
  „seitwärts“ (im ganzen Testjahr nur 2-mal „steigt“ oder „fällt“, beide bei Vertiv).
- **Was funktioniert:** die **80-%-Spanne**. Der Kurs lag in 77–81 % der Fälle darin (Ziel 80 %), und sie ist
  schmaler als die einfache Spanne von „bleibt gleich“ (die traf in 81–85 %, war also unnötig breit), weil sie
  die Uhrzeit berücksichtigt (z. B. sind Aktien in der ersten Stunde nach Eröffnung viel unruhiger als mittags).
- Einzelne Aktien schwanken stärker: Die Ø Stundenbewegung ist bei Nvidia, Lundin Mining und Vertiv gut doppelt
  bis viermal so groß wie beim breit gestreuten Small-Cap-ETF.
- Ein scheinbarer Treffer wurde beim Bau gefunden und **beseitigt**: Bei US-Werten schien ein Modell die
  Richtung in 59 % der Fälle zu treffen. Ursache war ein Zeitversatz (US-Kerzen enden um :30, europäische um :00),
  durch den das Modell schon einen Teil der Zukunft sah – live wäre das nicht handelbar gewesen. Nach der
  Korrektur: 50 %.
- **Vorlaufeffekte:** Deutlich messbar ist nur, was bei der **Eröffnung nach einer Pause** passiert: Der ETF
  folgt morgens an der Xetra dem, was Bitcoin und die US-Aktien seit seinem Schluss getan haben, und umgekehrt
  (Korrelation 0,26–0,45). Echte Stunden-Vorläufe sind zwar statistisch nachweisbar, aber winzig
  (Korrelation unter 0,1, z. B. Nvidia → Lundin Mining eine Stunde später) und nach Kosten nicht nutzbar.

---

## 7. Das Musterdepot

„Was wäre passiert, wenn man allen Vorschlägen gefolgt wäre?“ – wöchentlich ausgewertet, live und im Rückblick.

- 1.000 € pro Vorschlag, für genau eine Stunde. Einstieg zum Kurs bei der Prognose, Ausstieg eine Stunde später.
- Kosten je Kauf + Verkauf (einstellbar): Indizes 0,04 %, ETFs 0,10 %, Aktien 0,10 %, Devisen 0,02 %,
  Rohstoffe 0,06 %, Krypto 0,15 %.
- Verglichen werden: Gesamtprognose (nur kaufen / kaufen + leerverkaufen), jedes Einzelmodell und
  „einfach halten“ (1.000 € je Markt bzw. je Firma die ganze Woche).
- Jeden Sonntag kommt eine Push-Nachricht mit der Wochenbilanz – mit je einem Block für Märkte und Firmen.

Märkte (ETF, Bitcoin) und Firmen werden getrennt ausgewiesen – im Dashboard und im Wochenbericht –, aber nach
denselben Regeln gerechnet. Eine Firma zählt erst mit, wenn es für sie Prognosen gibt. Es geht immer um
1.000 € je Vorschlag – nicht um die echten Beträge im Depot (die kennt das Programm nicht).

Rückblick 53 Wochen (Stand der Erstellung, nach Kosten):

| Strategie | Märkte | Trades | Firmen | Trades |
|---|---:|---:|---:|---:|
| Gesamtprognose: kaufen | ±0,00 € | 0 | −12,41 € | 1 |
| Gesamtprognose: kaufen + leerverkaufen | ±0,00 € | 0 | −12,63 € | 2 |
| Modell A: kaufen | −1.252,04 € | 1.024 | −123,07 € | 567 |
| Modell B: kaufen | −616,52 € | 578 | −615,83 € | 489 |
| Trend: kaufen | −3.167,00 € | 2.296 | −850,36 € | 949 |
| Einfach halten (je 1.000 €, wöchentlich) | −371,79 € | 106 | −61,87 € | 159 |

Die Gesamtprognose hat im Testjahr bei ETF und Bitcoin nie „steigt“ gesagt – also gab es dort keine Käufe.
Wer stattdessen blind einem Einzelmodell gefolgt wäre, hätte vor allem durch die Kosten Geld verloren.
„Einfach halten“ meint hier: jede Woche neu 1.000 € je Wert für genau diese Woche – das ist kein Ersatz für
eine langfristige Anlage, sondern nur der Vergleichsmaßstab.

---

## 8. Optionale Extras: Telegram und Claude-Erklärung

### Telegram statt (oder zusätzlich zu) ntfy

1. In Telegram den **@BotFather** anschreiben → `/newbot` → Namen vergeben → du bekommst einen *Token*.
2. Deinem neuen Bot eine beliebige Nachricht schreiben.
3. Deine Chat-ID herausfinden, z. B. über den Bot **@userinfobot** (zeigt deine ID an).
4. Bei GitHub zwei Secrets anlegen: `TELEGRAM_BOT_TOKEN` und `TELEGRAM_CHAT_ID`.
5. In `config.yaml`: `kanal: telegram` (oder `kanal: beide`).

### Erklärung per Claude (kostet Geld!)

Standardmäßig aus. Wenn eingeschaltet, schreibt Claude bei jedem Alarm eine kurze Einordnung aus den
Schlagzeilen. **Das kostet Geld:** grob 2–4 US-Cent pro Alarm. Dafür brauchst du ein eigenes API-Konto
auf <https://console.anthropic.com> mit Guthaben – ein Claude-Abo zählt dafür nicht.

1. Auf console.anthropic.com einen API-Schlüssel erstellen.
2. GitHub-Secret `ANTHROPIC_API_KEY` anlegen.
3. In `config.yaml` unter `nachrichten → claude`: `aktiv: true`.

Tipp: In der Anthropic-Konsole ein monatliches Ausgabelimit setzen.

---

## 9. Betrieb, Datenspeicherung, Fehler

- **Daten:** Alle Kurse, Prognosen und Alarme liegen in einer SQLite-Datei. Sie wird nach jedem Lauf
  komprimiert im eigenen Zweig **`daten`** des Repositories gespeichert (nur der jeweils neueste Stand,
  damit das Repository klein bleibt). Ein Schutz verhindert, dass eine beschädigte oder deutlich kleinere
  Datei die gute überschreibt. Zusätzlich legt das Sonntags-Training eine Sicherungskopie an
  (*Actions → Wöchentliches Training → Artifacts*, 90 Tage aufbewahrt).
- **Störungen:** Nach 3 fehlgeschlagenen Läufen in Folge kommt eine Push-Nachricht, nach der Erholung eine
  Entwarnung. Details siehe *Actions* oder Abschnitt *Technik* im Dashboard.
- **Kosten:** GitHub Actions und Pages sind für öffentliche Repositories kostenlos, ntfy ebenso.
- **Kursdaten** kommen kostenlos von Yahoo Finance (über `yfinance`). Sie können leicht verzögert sein und
  sind ohne Gewähr.

| Ablauf (Actions) | Wann | Zweck |
|---|---|---|
| Stündlicher Lauf | jede Stunde um :07 | Kurse, Alarme, Prognosen, Dashboard |
| Wöchentliches Training | sonntags 16:37 UTC | Rückblick-Test, Neutraining, Musterdepot-Bericht |
| Probe-Nachricht senden | von Hand | Push-Test |
| Tests | bei jeder Änderung | prüft Alarmregeln und Prognose-Auswertung |

---

## 10. Für Neugierige: Programm lokal ausführen

Voraussetzung: Python 3.11 oder neuer.

```bash
pip install -r requirements.txt
python -m markt_monitor run --ohne-push   # ein stündlicher Lauf ohne Push
python -m markt_monitor train --ohne-push # Rückblick-Test + Training
python -m markt_monitor backtest          # Backtest-Ergebnisse als Tabelle
python -m markt_monitor test-push         # Probe-Nachricht (braucht NTFY_TOPIC als Umgebungsvariable)
python -m markt_monitor dashboard         # nur das Dashboard neu bauen (site/index.html)
python -m pytest                          # alle Tests
```

Aufbau des Codes (`markt_monitor/`):

| Ordner/Datei | Inhalt |
|---|---|
| `daten/` | Kursabruf mit Wiederholungen, Plausibilitätsprüfung, SQLite-Datenbank |
| `kalender.py`, `lage.py`, `raster.py` | Handelszeiten, aktuelle Marktlage, gemeinsames Stundenraster ohne Blick in die Zukunft |
| `alarme/` | Alarmregeln a–e und Bremse |
| `benachrichtigung/` | ntfy, Telegram, Texte, Probe-Nachricht |
| `nachrichten/` | RSS-Schlagzeilen, optionale Claude-Erklärung |
| `prognose/` | Merkmale, Modelle, Ensemble, Backtest, Auswertung, Musterdepot, Vorlauf-Tests |
| `dashboard/` | HTML-Vorlage und Aufbau des Dashboards (Charts mit ECharts, Apache-2.0-Lizenz) |
