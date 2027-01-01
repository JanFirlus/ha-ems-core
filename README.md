# EMS Core – Home Assistant Integration

Custom Component für Home Assistant, die sich mit einer [EMS-Core](https://github.com/JanFirlus/ems-stack)-Instanz
verbindet und zeigt, was das EMS tut und warum.

**Das EMS steuert, Home Assistant schaut zu und gibt höchstens Vorgaben.**
Wallboxen, Speicher, Wärmepumpen und Zähler hängen nur am EMS. Binde
dieselben Geräte nicht zusätzlich direkt in Home Assistant ein, sonst
schreiben zwei Systeme auf dieselbe Wallbox und Lastmanagement und §14a
lassen sich nicht mehr garantieren.

- **Lesen:** Energiefluss mit Zählerständen fürs Energie-Dashboard, Ladepunkte
  und Fahrzeuge mit Energie, Kosten und Begründung, Wärmepumpen, Strompreis, §14a.
- **Vorgaben:** Lademodus, Priorität, „Günstig laden: fertig bis“, Vorrang nach
  Ladeziel, Abfahrt mit Ziel-SoC, Regeln unter „Günstige Zeiten“ an/aus (z. B.
  Notladung). Jede Vorgabe geht an die EMS-API und wird dort mit denselben
  Rechten geprüft wie im Dashboard. Wie dann geladen oder geschaltet wird,
  entscheidet das EMS. Home Assistant schreibt nie direkt auf ein Gerät.
- Das EMS funktioniert ohne Home Assistant genauso.

## Installation

### Über HACS (custom repository)

1. HACS → Integrationen → ⋮ → Benutzerdefinierte Repositories.
2. Dieses Repo als "Integration" hinzufügen.
3. "EMS Core" installieren, Home Assistant neu starten.

### Manuell

`custom_components/ems_core/` in das `config/custom_components/`-Verzeichnis
deiner Home-Assistant-Instanz kopieren, danach Home Assistant neu starten.

## Einrichtung

Einstellungen → Geräte & Dienste → Integration hinzufügen → "EMS Core" suchen.

Benötigt:
- **EMS-Core-URL**, z.B. `http://192.168.10.7:8090` (ohne `/docs`, nur die Basis-URL)
- **Benutzername** + **Passwort** eines EMS-Users. Ein normaler Nutzer
  (`role: user`) reicht zum Lesen und für Abfahrten. Für die übrigen Vorgaben
  (Lademodus, Priorität, ...) braucht es einen **Admin**-Zugang; mit einem
  Nutzer-Zugang legt die Integration diese Bedienelemente gar nicht an
- bei aktiver **2FA** einmalig den Code aus der Authenticator-App (oder einen
  Wiederherstellungscode)

Die URL wird vom Home-Assistant-Server aus aufgerufen, nicht vom Handy. Ist der
Hostname dort nicht auflösbar, die IP-Adresse eintragen. Die Fehlermeldung im
Dialog nennt den Grund (Name nicht auflösbar, Verbindung abgelehnt, keine
Antwort, zu viele Fehlversuche).

Ab 0.3 speichert die Integration **kein Passwort**, sondern eine Anmeldung des
EMS (Refresh-Sitzung). Sie steht im EMS unter „Mein Konto → Angemeldete Apps“
als „Home Assistant“ und bleibt gültig, solange HA sie nutzt. Wird sie dort
widerrufen oder 2FA neu eingeschaltet, zeigt HA „Erneut anmelden“. Einträge aus
0.2 (mit Passwort) laufen weiter, bis das EMS den Login ablehnt (z. B. wegen
2FA), dann fragt HA ebenfalls nach Passwort und Code.

### Logo

Das Logo liegt in `custom_components/ems_core/brand/` (`icon.png` 256 px,
`icon@2x.png` 512 px). Home Assistant ab 2026.3 zeigt es nach einem Neustart
unter Geräte & Dienste an. Ältere Versionen ignorieren den Ordner.

## Entities

Datenquelle ist `/api/v1/integration/state` (eine Momentaufnahme, alle 30 s)
plus `/api/v1/vehicles/summary`. Fehlende Messwerte sind „unbekannt“ bzw.
„nicht verfügbar“, nie 0. Ein Fluss, den es im EMS nicht gibt (z. B. kein
Akku), bekommt keinen Sensor. Neue Ladepunkte, Fahrzeuge und Wärmepumpen
erscheinen ohne Neuladen.

**„EMS Core“ (Hub)**
- Leistung: PV-Erzeugung, Netzbezug, Netzeinspeisung, Hausverbrauch,
  Verbraucher, Akku-Leistung (+ Laden/− Entladen), Akku-Ladestand
- Zählerstände (kWh, `total_increasing`) fürs **Energie-Dashboard**: PV-Energie,
  Netzbezug, Einspeisung, Akku geladen/entladen, Verbrauch, Laden. Das EMS
  rechnet sie aus seiner eigenen Aufzeichnung (Attribut `since` = Beginn).
  Ist im EMS ein echter Netzzähler mit Zählerstand eingerichtet, gibt es
  zusätzlich „Netzbezug/Einspeisung Zählerstand“, die dann vorzuziehen sind.
- Strompreis (EUR/kWh) mit Quelle, Min/Max/Mittel der nächsten 24 h und dem
  Verlauf als Attribut `slots` (für Diagramme, nicht im Recorder), „Günstigste
  Stunde“ (Zeitpunkt)
- §14a: aktiv, Signal (keine Begrenzung/begrenzt/Rückfallwert/unbekannt) mit
  Attribut `source` (gewählte Signalquelle im EMS) und `test_active`, Limit,
  verfügbar, Grundlast-Reserve; „Hausanschluss frei“
- Schalter „§14a-Test (Simulation)“ (Admin, ems-stack ab Quellenwahl): startet
  im EMS eine Test-Begrenzung (Mindestleistung, 30 min). Der Test kann eine
  echte Begrenzung nur verschärfen, endet von selbst und steht im EMS als TEST.
  Alternativ folgt der Test im EMS einer HA-Entity (z. B. `input_boolean`),
  einstellbar unter Einstellungen → §14a / Steuerbox.
- „Messwerte veraltet“ (Diagnose, Attribut `sources`)
- Vorgaben (Admin): Schalter „Vorrang nach Ladeziel“, Auswahl Umfang

**Je Ladepunkt** (gleiches Gerät wie bisher)
- **Status** als Klartext aus dem EMS, z. B. „Lädt · Nur PV: Überschuss
  erreicht die Schwelle · Durch Hausanschluss-Limit begrenzt“. Attribute:
  Zustand, Grund, Begrenzung, geplante Herkunft (PV/Akku/Netz), Abfahrtsplan
- Ladeleistung, erkanntes Fahrzeug, Energie/Kosten gesamt, davon Netz/PV,
  aktueller und letzter Ladevorgang, `binary_sensor` Lädt und angesteckt
- Vorgaben (Admin): Lademodus (Auswahl), Priorität (kleiner = wichtiger, gilt
  auch für §14a), „Günstig laden fertig bis“ (Uhrzeit)
- Schalter **Laden pausiert** (jeder Zugang, EMS ab ems-stack #98): Ein =
  pausiert bis zum Abstecken, Vorrang vor Modus, Abfahrt, Stromanbieter und PV;
  Aus = fortsetzen. Attribute: seit, von wem, bis wann

**Je Fahrzeug**
- Ladeleistung, Ladepunkt, Ladestand (wenn bekannt), Energie/Kosten, Netz/PV,
  aktueller und letzter Ladevorgang, `binary_sensor` Lädt
- Nächste Abfahrt (Zeitpunkt, Ziel-SoC als Attribut) und „Ziel-SoC nächste
  Abfahrt“ zum Ändern, wenn im EMS die Funktion Abfahrtszeiten an ist
- Ab 0.8 (EMS mit Fahrzeug-Block in `/integration/state`): **Fahrzeugstatus**
  (Klartext, was gerade passiert), **Ladeplan** als Satz, z. B. „Abfahrt:
  wartet, 80 % bis morgen 07:00, Start morgen 02:00“, mit Attributen Quelle
  (Abfahrt/Günstig laden/Stromanbieter), Ziel-SoC, Bedarf, Dauer, spätester Ladebeginn
  und den geplanten Ladefenstern; „Geplanter Ladestart“ und „Ladeplan fertig
  bis“ (Zeitpunkte), `binary_sensor` Angesteckt
- Mit Hersteller-Zugang im EMS zusätzlich Reichweite, Kilometerstand
  (`total_increasing`), Ladelimit im Auto und Restladezeit. Das EMS fragt dafür
  nichts extra beim Hersteller ab, es sind die Werte seines letzten Abrufs
- Aktion `ems_core.set_departure`: einmalige Abfahrt mit Ziel-SoC anlegen

**Je Wärmepumpe / Heizstab** (gleiches Gerät wie bisher)
- Leistung, Wärmeleistung, Leistungszahl, Arbeitszahl heute/7 Tage, Energie
  heute, Heizbedarf, Preissteuerung (z. B. „läuft verstärkt (SG-Ready 3)“ mit
  Begründung). Nur, was die Anlage wirklich liefert.
- Vorgabe (Admin): Schalter „Preissteuerung“, beim Speicher „Notladung aus dem Netz“

„Energie gesamt“ je Ladepunkt/Fahrzeug passt ebenfalls ins Energie-Dashboard
(z. B. als eigener Verbraucher). Die Kosten rechnet das EMS: Netzanteil zum
Netzpreis zur Ladezeit, PV-Anteil zur entgangenen Einspeisevergütung.

### Option „Rohwerte je EMS-Gerät“ (erweitert)

Einstellungen → Geräte & Dienste → EMS Core → Konfigurieren. Legt zusätzlich je
EMS-Gerät einen Diagnose-Sensor mit dem Rohwert (alle Felder als Attribute),
Online und bei Akkus eine Voll/Leer-Schätzung an, wie bis 0.3 mit „Alle
EMS-Geräte melden“.

### Update von 0.3

- Energiefluss und §14a behalten ihre Entity-IDs und den Verlauf, auch wenn die
  alte Option aus war (sie kommen jetzt immer).
- War „Alle EMS-Geräte melden“ an, ist danach „Rohwerte je EMS-Gerät“ an:
  nichts verschwindet.
- War sie aus und gibt es noch alte Entities je Gerät, meldet Home Assistant
  unter **Einstellungen → Reparaturen** „Alte EMS-Geräte-Entities“. Erst
  „Absenden“ dort entfernt sie. Gelöscht wird nichts von selbst.
- Für Status, Energiefluss, Wärmepumpen und Vorgaben braucht es ein EMS mit
  `/api/v1/integration/state`. Mit älterem EMS laufen Ladepunkte/Fahrzeuge
  wie bisher weiter, im Log steht ein Hinweis.

Poll-Intervall: 30s (fest).

## ESPHome-Display

Im Ordner [`esphome/`](esphome/README.md) liegt eine fertige ESPHome-Konfiguration
für ein Touch-Display an der Wand (Vorlage: Elecrow CrowPanel 5.0", 800×480).
Es zeigt Übersicht, Laden (mit Lademodus und Pause), Heizung, Hausgeräte und
Strompreis wie die EMS-Weboberfläche und holt die Daten **direkt beim EMS**.

Angemeldet wird es über diese Integration: das Display ruft beim ersten Start
die Aktion `ems_core.display_login` auf, Home Assistant legt im EMS mit seinem
Zugang eine eigene Anmeldung für das Display an (ohne Passwort) und schickt
Adresse und Token zurück. Im EMS steht das Display danach unter „Mein Konto →
Angemeldete Apps“ und lässt sich dort einzeln widerrufen. Dafür muss in Home
Assistant beim ESPHome-Gerät „Aktionen ausführen“ erlaubt sein. Anleitung:
[esphome/README.md](esphome/README.md).

Ohne Home Assistant geht es auch: Vorlage `ems-display-standalone.yaml`, das
Display zeigt einen Code, den man im EMS unter „Mein Konto → Gerät koppeln“
bestätigt.

**Home-Panel (10" oder 5"):** Vorlage `home-panel.yaml` für das CrowPanel
Advanced 10.1" ESP32-P4 (1024×600), `home-panel-5.yaml` für die 5"-CrowPanels. Startseite mit den Räumen aus Home Assistant
(Bereiche) und ihren Geräten zum Bedienen (Licht, Steckdosen, Rollläden,
Thermostate, Szenen …), dazu alle EMS-Seiten. Die Räume liefert die Aktion
`ems_core.panel_state` (ab 0.13), geschaltet wird über `ems_core.panel_action`;
welche Entitäten erscheinen, steuern Bereiche und das Label „Panel“.

Auf Wunsch zeigt das Display auch eine Seite **Shift2Family** (Schichten und
Termine der Familie aus der gleichnamigen Integration). Sie ist beim Flashen
wählbar und standardmäßig aus, siehe [`esphome/README.md`](esphome/README.md).

### Sprachbefehle (Assist)

Ab 0.10 versteht Home Assistant Assist deutsche EMS-Befehle, im Chat der App
oder über einen Sprach-Satelliten wie das CrowPanel Advance: „Ladeziel auf 80
Prozent“, „Lademodus auf Nur PV“, „Laden pausieren“/„fortsetzen“, „Wie voll ist
das Auto?“, „Was macht die Wallbox?“, „Wie viel Sonne haben wir?“, „Was kostet
der Strom?“. Das Ladeziel ändert den Ziel-SoC der nächsten Abfahrt, ohne
Abfahrt das Ladelimit im Auto. Rechte wie bei jeder anderen Vorgabe.

### Gesprächsagent „EMS“

Ab 0.12 bringt die Integration den Gesprächsagenten **„EMS“** mit
(Einstellungen → Sprachassistenten → Assistent → Gesprächsagent). Jeder Satz
geht dann ans EMS (`POST /api/v1/integration/voice/text`): Befehle führt das
EMS aus, alle anderen Fragen beantwortet sein KI-Assistent. Spracherkennung und
Sprachausgabe bleiben in Home Assistant (z. B. Whisper und Piper).

## Stromfluss-Karte

Die Integration bringt eine eigene Lovelace-Karte mit, die zeigt, was das
EMS-Web unter „Übersicht → Jetzt“ und „Energie → Energiefluss“ zeigt:

- **Jetzt:** PV, Netz, Haus, Akku mit laufenden Flusslinien und einem Satz,
  was gerade passiert („Überschuss: 640 W gehen ins Netz“). Live aus der
  Momentaufnahme der Integration (alle 30 s), ohne Entity-IDs.
- **Bilanz:** Tag/Monat/Jahr mit ‹ › blättern, Energiefluss als Sankey (PV,
  Akku, Netzbezug → Haus, Wärmepumpe, Warmwasser, Laden, Akku, Einspeisung),
  Autarkie, Eigenverbrauch, Netzkosten. Daten 1:1 aus `/api/v1/energy/summary`.
- Fehlende Messwerte stehen als „–“ und unter dem Diagramm als „Kein Messwert:
  …“, nie als 0. Lücken in der Aufzeichnung zeigt die Karte als „Unvollständig:
  X % aufgezeichnet“. Veraltete Werte oder ein nicht erreichbares EMS blenden
  das Diagramm ab.

Nach Update und Neustart: Dashboard bearbeiten → Karte hinzufügen → „EMS
Stromfluss“. Eine Ressource muss nicht angelegt werden. YAML:

```yaml
type: custom:ems-energy-flow-card
title: Stromfluss        # optional
show_live: true          # optional
show_balance: true       # optional
period: day              # optional: day | month | year
entry_id: ...            # nur bei mehreren EMS-Instanzen
```

Erscheint die Karte nach dem Update nicht in der Auswahl, einmal den
Browser-Cache leeren bzw. die Companion-App neu laden.

Beide Karten haben ab 0.8.1 einen visuellen Editor und passen ihr Layout der
Breite an: breit (PC) stehen „Jetzt“ und Bilanz bzw. mehrere Fahrzeuge
nebeneinander, schmal (Handy) untereinander.

**Karte über den ganzen Bildschirm:** Die Breite gibt das Dashboard vor, nicht
die Karte.

- *Abschnitte-Ansicht:* Abschnitt bearbeiten → Darstellung → **Breite** hoch
  (z. B. 3 oder 4). Die Karten sind standardmäßig „Karte in voller Breite“
  und wachsen mit. Wie viele Abschnitte nebeneinander passen, legt die Ansicht
  fest (Ansicht bearbeiten → max. Abschnitte).
- *Panel-Ansicht:* Ansicht bearbeiten → Ansichtstyp **Panel (einzelne
  Karte)**. Mehrere Karten in einen vertikalen Stapel packen.
- Die klassische *Masonry-Ansicht* hat feste Spalten, dort bleibt die Karte
  eine Spalte breit.

## Fahrzeugkarte

Ab 0.8 bringt die Integration eine zweite Karte mit, „EMS Fahrzeuge“ (Typ
`custom:ems-vehicle-card`), ebenfalls ohne Ressource. Je Fahrzeug:

- Ladestand als Balken mit Markierung für das Ziel (Ladeplan, sonst nächste
  Abfahrt, sonst Ladelimit im Auto), Reichweite, Restladezeit
- was gerade passiert: „Lädt an Garage mit 7,2 kW“, „Wartet an Garage“,
  „Pausiert“, „Nicht angesteckt“
- **Ladeplan** als Zeitstrahl von jetzt bis zur Fertig-Uhrzeit: geplante
  Ladefenster (lila), spätester Ladebeginn (gestrichelt), fertig bis (grün), Strompreis
  im Hintergrund (je dunkler, desto teurer), darunter Bedarf, Dauer und die
  Begründung des EMS
- nächste Abfahrt mit Ziel-SoC und laufender Ladevorgang (kWh, Kosten, PV-Anteil)
- **Ladeempfehlung** des EMS (wie im Tab Laden), farbig nach Dringlichkeit, und
  Angaben zum Auto: woher der Ladestand kommt, Kilometerstand, Verbrauch
  (gemessen/laut Auto), Reichweite voll geladen, wie lange der Akku bei
  üblichem Fahren reicht. Nur was das EMS kennt, fehlende Werte fallen weg.
  Ohne Reichweite vom Auto steht die Schätzung des EMS als „ca. … km“ da
  (ab ems-stack mit Ladeempfehlung, PR 148/149)

Ein älteres EMS ohne Fahrzeug-Block zeigt Ladestand, Ladepunkt, Abfahrt und
Ladevorgang, aber keinen Ladeplan. YAML:

```yaml
type: custom:ems-vehicle-card
title: Fahrzeuge         # optional
vehicle: Elroq           # optional: Name oder ID, auch als Liste; ohne = alle
show_plan: true          # optional
show_price: true         # optional: Preis im Zeitstrahl
show_advice: true        # optional: Ladeempfehlung und Angaben zum Auto
hide_disabled: true      # optional: im EMS deaktivierte Fahrzeuge ausblenden
entry_id: ...            # nur bei mehreren EMS-Instanzen
```

## Bekannte Einschränkungen

- Mit „Rohwerte je EMS-Gerät“: neue Geräte, die im EMS **nach** dem
  Einrichten angelegt werden, tauchen erst nach einem Neuladen auf.
- Bekommt der HA-Zugang im EMS nachträglich Admin-Rechte, erscheinen die
  Vorgaben beim nächsten Abruf. Werden sie entzogen, bleiben die Bedienelemente
  stehen, das EMS lehnt Änderungen aber ab (Fehlermeldung mit Grund).
- Die Zählerstände beginnen mit der Aufzeichnung des EMS. Ein Nachtragen aus
  der Historie im EMS (Backfill) erscheint in HA als Sprung in der aktuellen
  Stunde; Korrekturen nach unten hält der Sensor zurück, bis der Stand wieder
  steigt.
- Das EMS-Access-Token läuft nach 30 Minuten ab (Server-Default); die
  Integration holt sich über ihre Sitzung automatisch ein neues, ohne Passwort
  und ohne 2FA-Code.

## Tests

```
pip install -r requirements_test.txt
pytest
```
