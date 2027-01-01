# EMS-Display mit ESPHome

Ein Touch-Display an der Wand, das zeigt, was die EMS-Weboberfläche zeigt:
**Start** (Energiefluss als Sankey, umschaltbar *Jetzt* in W und *Heute* in
kWh, Tagesbilanz, Strompreis, Außentemperatur oben neben der Uhr), **Laden**
(je Ladepunkt Status mit Begründung, Fahrzeug und Ladestand, Ladeplan,
Lademodus, Pausieren/Fortsetzen; je Fahrzeug die nächste Abfahrt, mit Tag,
Uhrzeit und Ladeziel per Plus/Minus einstellbar), **Verlauf** (PV und
Hausverbrauch je Stunde: gemessen als Balken, die um 0 Uhr eingefrorene
Tagesprognose als Linie, die aktuelle Prognose gestrichelt; oben gemessen,
Hochrechnung, Prognose und Abweichung in kWh und %; ein vergangener Tag mit
Messlücken zeigt "Teilsumme" und "Lücke 93/96" statt einer Abweichung, wie
in der Weboberfläche; 7 Tage zurück und so
weit voraus, wie die Prognose reicht), **Heizung** (Raum Ist/Soll und
Heizkurve; mit Admin-Zugang Raum-Soll, Neigung und Niveau per Plus/Minus
einstellen, z. B. bei Viessmann statt in der ViCare-App; braucht ein EMS mit
`/integration/display/heating`), **Geräte**
(Waschmaschine & Co. starten, anhalten, mit Sonne oder günstig starten
lassen, Steckdose schalten) und **Preis** (Stundenbalken der nächsten 24 h).

Braucht ein EMS mit `/api/v1/integration/display` im Format 2 (ab der Version
mit Sankey und Verlauf); ältere EMS zeigen „EMS zu alt für das Display“ bzw.
leere Seiten Verlauf/Abfahrt.

Zwei Wege zum EMS, die Oberfläche ist dieselbe:

| | mit Home Assistant | ohne Home Assistant |
|---|---|---|
| Vorlage | `ems-display.yaml`, mit Sprache `ems-display-advance.yaml` | `ems-display-standalone.yaml`, mit Sprache `ems-display-standalone-advance.yaml` |
| Anmeldung | automatisch über den EMS-Zugang in HA | 6-stelliger Code am Display, im EMS unter „Mein Konto → Gerät koppeln“ bestätigen |
| Uhrzeit | von HA | per NTP aus dem Internet |
| Sprache | Assist-Satellit (Whisper/Piper in HA), Gesprächsagent „EMS“ | Aufnahme geht ans EMS (OpenAI- oder Gemini-Schlüssel im EMS), Antwort als Text, ohne Ton |

Einstellungen des Displays (Helligkeit, Dimmen, Nachtmodus, Verbindung,
Neu anmelden/koppeln, Neustart) liegen in beiden Fällen **am Display selbst**:
Zahnrad oben rechts. Mit HA stehen sie zusätzlich beim Gerät unter
„Konfiguration“. Im EMS gibt es dafür nichts einzustellen.

Mit Home Assistant:

- Das Display holt seine Daten **direkt beim EMS** (alle 10 s), nicht über
  Home Assistant.
- Anmelden muss man es nicht: es übernimmt den **EMS-Zugang, mit dem Home
  Assistant angemeldet ist**. Home Assistant legt dafür im EMS eine eigene
  Anmeldung für das Display an. Sie steht im EMS unter „Mein Konto →
  Angemeldete Apps“ mit dem Namen des Displays und lässt sich dort einzeln
  widerrufen.
- Das Display hat genau die Rechte dieses Zugangs: mit einem Admin-Zugang
  lässt sich der Lademodus ändern, mit einem normalen Nutzer nur pausieren und
  fortsetzen.
- Läuft Home Assistant einmal nicht, zeigt das Display weiter an: die
  Anmeldung liegt im Flash des Displays.

## Hardware

Zwei Elecrow-Displays haben eine fertige Hardware-Datei, beide 800×480 mit
Touch GT911, mit oder ohne Acrylgehäuse, Strom über USB-C:

| Display | Datei in `ems-display.yaml` |
|---|---|
| **CrowPanel 5.0" HMI** (rote Platine, ESP32-S3 N4R8, TN) | `esphome/packages/crowpanel-5.yaml` |
| **CrowPanel Advance 5.0" HMI AI Display** (IPS, Mikrofon + Lautsprecher, „KI-Sprachinteraktion“, ESP32-S3 N16R8), Hardware-Version **V1.2/V1.3** | `esphome/packages/crowpanel-advance-5.yaml` |

Beim Advance steuert ein kleiner Hilfs-Controller (I2C 0x30) Helligkeit und
Touch-Reset; die Datei übernimmt das. Die Version steht auf der Platinen-
Rückseite. V1.0/V1.1 regeln die Helligkeit anders und werden nicht
unterstützt. Mikrofon und Lautsprecher nutzt die Vorlage `ems-display-advance.yaml` für die Sprachsteuerung (siehe unten).

Für die verbreiteten **ESP32-8048S0xx**-Displays (Sunton/Guition 4,3"/5"/7",
800×480, Hintergrundbeleuchtung GPIO2, Touch an GPIO19/20) gibt es
`esphome/packages/esp32-8048s0xx.yaml`: in einer Vorlage statt
`crowpanel-5.yaml` eintragen. Bei Problemen `display_pclk` (8MHz) bzw.
`psram_mode` (quad) anpassen.

Für das 10"-Home-Panel (1024×600) gibt es
`esphome/packages/crowpanel-advanced-10-p4.yaml`, siehe „Home-Panel“ unten.

Andere 800×480-Displays gehen, wenn man `packages/crowpanel-5.yaml` durch eine
eigene Hardware-Datei ersetzt. Die EMS-Teile brauchen nur ein `display` mit der
ID `main_display`, ein `touchscreen` mit der ID `touch` und ein Licht
`display_backlight`.

## Home-Panel (über Home Assistant, 10 oder 5 Zoll)

Ein zentrales Wanddisplay fürs ganze Haus: **Räume und Geräte aus Home
Assistant** bedienen und dazu alle EMS-Seiten. Vorlage
[`home-panel.yaml`](home-panel.yaml), Hardware **Elecrow CrowPanel Advanced
10.1" ESP32-P4** (1024×600 IPS, Touch, WLAN über den ESP32-C6 auf der
Platine, Strom über USB-C; mit Bildschirm 8–10 W, also ein kräftiges
Netzteil nehmen).

Dasselbe gibt es für die **5"-Displays** (800×480): Vorlage
[`home-panel-5.yaml`](home-panel-5.yaml) für das CrowPanel 5.0", fürs
CrowPanel Advance 5.0" darin `crowpanel-5.yaml` durch
`crowpanel-advance-5.yaml` ersetzen (Sprache: zusätzlich
`voice-crowpanel-advance-5.yaml`, wie in `ems-display-advance.yaml`). Auf 5"
stehen drei Kacheln je Reihe, die Raumleiste ist schmaler und das Datum neben
der Uhr fällt weg; sonst ist alles gleich.

Startseite:

- **Oben**: Uhrzeit, Datum, Energie jetzt (PV, Haus, Speicher-Ladestand, Netz;
  Einspeisung mit Minus in Gelb), Außentemperatur, Zahnrad für die
  Display-Einstellungen. Antippen der Energiewerte öffnet die EMS-Seiten.
- **Links** die Räume = Bereiche aus Home Assistant (nach Etage, dann Name)
  mit Raumtemperatur und „2 an“ (eingeschaltete Lichter/Schalter), unten
  **Energie** für die EMS-Seiten.
- **Rechts** die Kacheln des Raums:

| Kachel | Bedienung |
|---|---|
| Licht | antippen = an/aus; dimmbares Licht mit Regler unten |
| Schalter, Steckdose, Ventilator, input_boolean | antippen = an/aus |
| Rollladen/Markise | ▲ ■ ▼, oben rechts die Position |
| Thermostat (z. B. Viessmann-Heizkreis) | − / + ändert die Solltemperatur, oben rechts die Ist-Temperatur |
| Zahl (number/input_number, z. B. Heizkurve) | − / + im Schritt der Entität |
| Szene, Skript, Taste | antippen = ausführen |
| Sensor | zeigt den Wert |

−/+ sendet erst nach gut einer Sekunde ohne weiteren Druck, mehrere
Schritte gehen also als ein Befehl raus. In den EMS-Seiten führt das
**Haus-Symbol** oben links zurück; nach 5 Minuten ohne Berührung kehrt das
Panel von selbst zur **Hauptansicht** zurück (`home_return_after_s`, 0 = nie).
Welche Ansicht das ist, stellst du am Display ein: Zahnrad → **Start**
(Räume, Energie, Laden, Verlauf, Heizung, Geräte oder Preis); in Home
Assistant steht dieselbe Auswahl beim Gerät unter Konfiguration als
„Hauptansicht“. Nach einem Neustart zeigt das Panel ebenfalls diese Ansicht.

**Was auf dem Panel erscheint, stellst du in Home Assistant ein**, nicht in
der Firmware (neue Geräte erscheinen ohne neues Flashen):

- Automatisch: je Bereich alle Lichter, Schalter, Ventilatoren, Rollläden,
  Thermostate, Szenen, Skripte und input_boolean, die einem Bereich
  zugeordnet sind (direkt oder über ihr Gerät) und nicht ausgeblendet,
  deaktiviert oder Konfigurations-/Diagnose-Entitäten sind. Ein Gerät
  ausblenden: Label **„Panel aus“** an die Entität.
- Selbst auswählen: sobald eine Entität das Label **„Panel“** trägt, zeigt
  das Panel nur noch Entitäten mit diesem Label. So kommen auch Sensoren und
  Zahlenwerte aufs Panel, z. B. „Heizkurve Neigung“ und „Heizkurve Niveau“
  aus der Viessmann-Integration. Entitäten mit Label, aber ohne Bereich,
  stehen unter „Sonstiges“.
- Raumtemperatur: der Temperatursensor, den der Bereich in HA festlegt,
  sonst der erste Temperatursensor im Bereich.
- Je Raum höchstens 24 Kacheln, höchstens 24 Räume.

Das Panel holt die Räume über die Aktion `ems_core.panel_state` (alle 3 s,
solange es bedient wird, gedimmt alle 15 s) und schaltet über
`ems_core.panel_action`. Geschaltet wird nur, was das Panel auch zeigt.
Die EMS-Daten holt es wie das 5"-Display direkt beim EMS.

Einrichten wie oben unter „Einrichten (Kurzform)“, nur mit
`home-panel.yaml`. Voraussetzungen: Home Assistant mit **EMS Core ab 0.13**,
beim ESPHome-Gerät **„Aktionen ausführen“** erlaubt (sonst zeigt das Panel
„Keine Antwort von Home Assistant“). Das erste Flashen geht über USB-C am
Anschluss **UART0** (Treiber CH341, siehe Elecrow-Wiki).

Platinen-Version des 10"-Panels (Rückseite): V1.1 bis V2.0 laufen mit der Vorlage, bei
**V1.0** die WLAN-Pins in `home-panel.yaml` umstellen (`p4_c6_d0`…`d3` auf
GPIO14…17). Platinen **V2.0** haben einen ESP32-P4 der Revision 3: dort
`p4_engineering_sample: "false"` setzen (startet das Panel nicht und steht
im Log etwas von „chip revision“, ist es genau diese Einstellung).
Mikrofon und Lautsprecher des 10"-Panels nutzt die Vorlage noch nicht.

## Seite „Shift2Family“ (optional)

Ein weiterer Reiter mit den Plänen aus der App Shift2Family: je Person die
Schicht **heute** und **morgen** mit Uhrzeit, darunter alle Schichten und
Termine der **nächsten 7 Tage**, oben rechts der Stand der letzten
Übertragung. Die Seite zeigt nur an, geändert wird in der App.

Die Seite ist **standardmäßig nicht in der Firmware**. Du wählst sie beim
Flashen: in der Vorlage unter `files:` das `#` vor dieser Zeile entfernen und
neu installieren.

```yaml
      - esphome/packages/shift2family.yaml
```

Im Home-Panel zusätzlich `- esphome/packages/shift2family-home.yaml`, dann
steht „Shift2Family“ auch unter Zahnrad → **Start** zur Wahl und kann die
Hauptansicht des Displays sein.

Voraussetzungen:

- Home Assistant mit der Integration
  [Shift2Family](https://github.com/JanFirlus/ha-shift2family), und die App
  hat mindestens einmal übertragen. Shift2Family hat keinen eigenen Server,
  die Pläne liegen nur in Home Assistant. Darum gibt es die Seite bei den
  Vorlagen ohne Home Assistant nicht.
- Beim ESPHome-Gerät **„Aktionen ausführen“** erlaubt (wie fürs EMS).

Personen muss man nicht eintragen, das Display übernimmt alle aus der
Integration. Es fragt einmal pro Minute ab; Notizen und Orte der Termine
verlassen Home Assistant dabei nicht. Welcher Weg genutzt wird, entscheidet
das Display selbst:

- **Ab Integration 1.5.0**: Aktion `firlus_schichtplan.get_overview`. Mit
  Farben je Person und Eintrag, und auch für morgen und die Folgetage ist klar,
  wer frei hat. Höchstens 6 Personen.
- **Davor**: `calendar.get_events` für `calendar.familienplaner`, ohne Farben.
  Heißt der Kalender bei dir anders, `s2f_calendar` setzen. Nach einem Update
  der Integration stellt sich das Display innerhalb von etwa 10 Minuten um,
  neu flashen muss man dafür nicht.

| Anzeige | Bedeutung |
|---|---|
| Frei (grün) | Shift2Family kennt den Plan für diesen Tag, und er ist frei |
| Kein Plan für heute / morgen | Der Schichtplan ist für den Tag nicht gepflegt, also **nicht** sicher frei |
| Keine Schicht eingetragen | Nur vor Integration 1.5.0: für morgen steht keine Schicht im Plan, ob frei ist, weiß das Display nicht |
| In Home Assistant sind noch keine Pläne angekommen | Integration fehlt oder die App hat noch nichts übertragen |
| Keine Verbindung zu Home Assistant | Nach 15 min ohne Verbindung blendet das Display die Pläne aus, damit „Heute“ nicht falsch wird |

## Voraussetzungen

- EMS (ems-stack) mit der Display-Schnittstelle (`/api/v1/integration/display`)
- Home-Assistant-Integration **EMS Core ab 0.9**, eingerichtet
- ESPHome ab 2025.10 (Add-on oder Docker)
- Internetzugang beim Kompilieren: die Pakete kommen von GitHub, für die
  Sprachsteuerung auch das Wake-Word-Modell

## Einrichten (Kurzform)

1. ESPHome-Dashboard → **Neues Gerät** → Inhalt von
   [`ems-display.yaml`](ems-display.yaml) übernehmen, `name` und
   `ems_display_name` nach Wunsch anpassen.
2. Im ESPHome-Dashboard oben rechts **Secrets** öffnen und diese drei
   Einträge ergänzen (fehlt einer, bricht das Kompilieren mit
   `Secret '…' not defined` ab):

   ```yaml
   wifi_ssid: "Name deines WLANs"
   wifi_password: "WLAN-Passwort"
   ems_display_api_key: "…"
   ```

   `ems_display_api_key` ist der Schlüssel für die verschlüsselte Verbindung
   zu Home Assistant: 32 Byte Base64, also 44 Zeichen mit `=` am Ende. Erzeugen
   mit `openssl rand -base64 32`, oder den Schlüssel übernehmen, den das
   Dashboard beim Anlegen eines neuen Geräts unter `api: encryption: key:`
   vorschlägt. Home Assistant fragt ihn beim Hinzufügen des Geräts (Schritt 4)
   einmal ab.
3. Display per USB-C anschließen, **Installieren → Mit diesem Computer
   verbinden** (erstes Mal), danach geht jedes Update über WLAN.
4. Home Assistant → Einstellungen → Geräte & Dienste → ESPHome: das Display
   **hinzufügen**, dann beim Gerät **Konfigurieren** →
   **„Dem Gerät erlauben, Home-Assistant-Aktionen auszuführen“** einschalten.
5. Fertig: das Display meldet sich innerhalb einer Minute an und zeigt
   „Verbunden“ in der Kopfzeile.

## WLAN und nächtliche Updates

Das WLAN kommt aus `wifi_ssid`/`wifi_password` in der `secrets.yaml` **des
Rechners, der die Firmware baut**. Findet das Display kein WLAN, öffnet es nach
etwa einer Minute den Hotspot **„EMS-Display“**: mit dem Handy verbinden, auf
der Seite das WLAN wählen. In Home Assistant zeigen die Diagnose-Sensoren
**WLAN**, **IP-Adresse** und **WLAN-Signal** die Verbindung.

Wichtig, wenn du an zwei Stellen baust (z. B. lokal am PC und im
ESPHome-Dashboard von Home Assistant): Die Firmware selbst lädt **nie**
eigenständig Updates. Ein nächtliches Update kommt immer von Home Assistant
(Automation, Blueprint oder Integration, die ESPHome-Geräte automatisch
aktualisiert) und baut aus der YAML und den Secrets **im Dashboard**. Stehen
dort andere oder falsche WLAN-Daten, verliert das Display nach dem Update das
WLAN. Darum:

- eine einzige Quelle: die Vorlage im ESPHome-Dashboard mit den richtigen
  Secrets pflegen und nur dort bauen, oder
- das Display von der automatischen Aktualisierung ausnehmen.

Die Pakete werden mit `refresh: 1d` geladen: ein nächtlicher Build bringt also
auch neue Display-Funktionen mit, sobald die Dashboard-Konfiguration stimmt.

## Ohne Home Assistant (Kopplung per Code)

1. `ems-display-standalone.yaml` (bzw. `-advance.yaml`) nehmen, `ems_url` auf
   die Adresse des EMS setzen (z. B. `http://192.168.1.20:8090`), WLAN und
   API-Schlüssel in `secrets.yaml`. Flashen z. B. mit dem ESPHome-Dashboard
   oder `esphome run ems-display-standalone.yaml`.
2. Das Display zeigt einen 6-stelligen Code.
3. In der EMS-Weboberfläche: Benutzermenü → **Mein Konto** → **Gerät koppeln**,
   Code eingeben, bestätigen. Das Display hat danach die Rechte dieses Kontos
   (Admin mit 2FA: auch Lademodus ändern).
4. Der Code gilt 10 Minuten, danach zeigt das Display von selbst einen neuen.

Die Anmeldung steht im EMS unter „Angemeldete Apps“ und lässt sich dort
widerrufen; das Display zeigt dann wieder einen Code. Am Display unter
Zahnrad → **Neu koppeln** geht es auch von dieser Seite.

Ohne Home Assistant kann ESPHome trotzdem `api:` behalten (Logs und Updates
über das Netz); das Display braucht HA dafür nicht.

## Helligkeit und Nachtmodus

Am Display: **Zahnrad** oben rechts. Mit Home Assistant zusätzlich beim Gerät
unter **Konfiguration**:

- **Helligkeit**: bei Bedienung (10–100 %)
- **Helligkeit gedimmt** und **Dimmen nach**: ohne Berührung nach dieser Zeit
- **Nachtmodus** (an/aus), **Nachtmodus Beginn**, **Nachtmodus Ende**,
  **Helligkeit Nacht**: in dieser Zeit dimmt das Display auf den Nachtwert
  statt auf „gedimmt“ (0 % = aus). Über Mitternacht geht, z. B. 22:00–06:30.
  Antippen macht es auch nachts kurz hell.

Die Uhrzeit kommt von Home Assistant bzw. ohne HA per NTP
(`ems_time_source: sntp`). Werte bleiben nach einem Neustart erhalten; mit HA
lassen sie sich auch in Automationen setzen.

Unter dem Zahnrad steht auch, wann die Firmware gebaut wurde. So siehst du,
ob ein Update aus dem Dashboard deinen eigenen Stand überschrieben hat.

## Wie die Anmeldung funktioniert

1. Ohne gespeicherte Anmeldung ruft das Display in Home Assistant die Aktion
   `ems_core.display_login` mit seinem Namen auf.
2. Home Assistant bittet das EMS mit seinem eigenen Zugang um eine weitere
   Anmeldung für dieses Gerät (`POST /api/v1/auth/me/app-sessions`). Ein
   Passwort wird dabei nicht gebraucht und nirgends gespeichert.
3. Home Assistant schickt EMS-Adresse und Refresh-Token über die
   verschlüsselte ESPHome-Verbindung zurück. Das Display speichert beides und
   holt sich damit selbst Zugriffstoken (`/api/v1/auth/refresh`).
4. Wird die Anmeldung im EMS widerrufen (oder das Passwort des Zugangs
   geändert), fragt das Display automatisch neu bei Home Assistant an. Meldet
   sich ein Display mit demselben Namen erneut an, widerruft Home Assistant
   dessen vorige Anmeldung.

Der Knopf **„EMS neu anmelden“** am ESPHome-Gerät in Home Assistant erzwingt
eine neue Anmeldung.

## Sprachsteuerung (CrowPanel Advance)

Das Advance-Board hat Mikrofon und Lautsprecher. Mit der Vorlage
[`ems-display-advance.yaml`](ems-display-advance.yaml) wird das Display zum
Sprach-Satelliten von **Home Assistant Assist**: Wake-Word sagen („Okay Nabu“),
dann z. B.

| Sagen | Was passiert |
|---|---|
| „Ladeziel auf 80 Prozent“, „Lade den Elroq auf 90 Prozent“ | Ziel-SoC der nächsten Abfahrt im EMS; ohne Abfahrt das Ladelimit im Auto (Hersteller-Zugang, Stufen des Autos) |
| „Lademodus auf Nur PV“, „Lademodus Garage auf Sofort“ | Lademodus (Admin-Zugang nötig) |
| „Laden pausieren“, „Laden fortsetzen“ | Pause bis zum Abstecken bzw. weiter |
| „Wie voll ist das Auto?“, „Was macht die Wallbox?“ | Ladestand, Reichweite, Ladestatus mit Begründung |
| „Wie viel Sonne haben wir?“, „Was kostet der Strom?“ | PV, Hausverbrauch, Netz, Speicher; Preis und günstigste Stunde |

Fahrzeug oder Ladepunkt muss man nur nennen, wenn es mehrere gibt und nicht
klar ist, welches gemeint ist (sonst das angesteckte). Was verstanden wurde und
die Antwort blendet das Display oben ein. Am ESPHome-Gerät in HA schaltet der
Schalter **„Sprachsteuerung“** das Wake-Word aus und an.

Einrichten:

1. DIP-Schalter auf der Platine auf **„MIC & SPK“** (S1/S0 = 00).
2. Home Assistant: Einstellungen → Sprachassistenten → Assistent mit Sprache
   **Deutsch** anlegen, lokal z. B. mit den Add-ons **Whisper** (Sprache zu
   Text) und **Piper** (Text zu Sprache, Stimme z. B. „thorsten“).
3. Display mit `ems-display-advance.yaml` flashen, in HA beim Gerät den
   Assistenten aus Schritt 2 wählen.

Die Sätze bringt die Integration **EMS Core ab 0.10** mit, sie gehen auch im
Assist-Chat der HA-App.

**Antworten aus dem EMS (ab EMS Core 0.12):** Die Integration bringt den
Gesprächsagenten **„EMS“** mit. Im Assistenten (Einstellungen →
Sprachassistenten) als **Gesprächsagent** „EMS“ wählen: dann geht jeder
erkannte Satz ans EMS. Befehle führt das EMS selbst aus, alle anderen Fragen
(„Lohnt sich die Wäsche heute Mittag?“) beantwortet der KI-Assistent des EMS
mit dem dort eingestellten Anbieter. Spracherkennung und Sprachausgabe bleiben
in HA, das Display bleibt Assist-Satellit. Alles läuft wie jede andere Vorgabe über die EMS-API
mit den Rechten des HA-Zugangs. Wake-Words gibt es nur auf Englisch
(`okay_nabu`, `hey_jarvis`, `hey_mycroft`, `alexa`, Substitution `ems_wake_word`).

Erkennt Assist Unsinn (z. B. „Bye.“ oder englische Wörter, Antwort „nicht
verstanden“):

- Im **Whisper**-Add-on unter Konfiguration die Sprache fest auf `de` stellen
  (nicht „auto“) und ein größeres Modell wählen (`small-int8` oder größer,
  `tiny` erkennt Deutsch schlecht). Add-on neu starten.
- Im Assistenten unter Einstellungen → Sprachassistenten → Debug lässt sich
  die Aufnahme anhören. Klingt sie verzerrt, `ems_voice_gain` senken (Standard
  2), ist sie sehr leise, erhöhen (bis 8).
- Etwa 0,5–2 m Abstand, nach dem Wake-Word kurz warten, bis „Ich höre …“
  erscheint.

## Sprache ohne Home Assistant (CrowPanel Advance)

Vorlage [`ems-display-standalone-advance.yaml`](ems-display-standalone-advance.yaml):
Wake-Word auf dem Display, danach nimmt es auf, bis du etwa 1 s still bist
(höchstens 8 s), und schickt die Aufnahme ans EMS. Das EMS erkennt den Text,
führt Befehle aus (dieselben Sätze wie oben) oder fragt den KI-Assistenten und
schickt die Antwort als Text zurück. Das Display zeigt sie an, je nach Länge 6 bis
30 s, Tippen schließt sie. Vorgelesen wird sie nicht: Sprachausgabe gibt es nur
mit Home Assistant.

- Im EMS unter Einstellungen → KI-Assistent einen **OpenAI**- oder
  **Gemini**-Schlüssel eintragen (Anthropic hat keine Spracherkennung). Die
  Antwort im Text kommt vom eingestellten Anbieter, auch Claude.
- Die Aufnahme geht nur ans EMS; das EMS schickt sie zur Erkennung an den
  Anbieter.
- `ems_voice_gain` (Standard 4) regelt die Verstärkung, `ems_voice_max_s` die
  längste Aufnahme.

## Einstellungen (substitutions)

| Name | Standard | Bedeutung |
|---|---|---|
| `ems_display_name` | `EMS Display` | Name im EMS unter „Angemeldete Apps“; je Display eindeutig wählen |
| `ems_url` | leer | Leer = Adresse aus Home Assistant. Setzen, wenn das Display das EMS unter einer anderen Adresse erreicht. Ohne HA Pflicht |
| `ems_login` | `ha` | `ha` = Anmeldung über Home Assistant, `code` = Kopplungscode ohne HA |
| `ems_time_source` / `ems_timezone` | `homeassistant` / `Europe/Berlin` | Uhrzeit von HA oder `sntp` (Internet) |
| `ems_voice_gain` | `2` | Mikrofon-Verstärkung für die Spracherkennung (nur Advance mit Sprache) |
| `ems_poll_interval` | `10s` | Abrufintervall |
| `ems_brightness_pct` | `100` | Startwert Helligkeit (danach in HA einstellbar) |
| `ems_dim_brightness_pct` | `15` | Startwert Helligkeit gedimmt |
| `ems_dim_after_s` | `120` | Startwert „Dimmen nach“ in Sekunden |
| `ems_night_brightness_pct` | `3` | Startwert Helligkeit nachts (0 = aus) |
| `ems_night_start` / `ems_night_end` | `22:00:00` / `06:30:00` | Startwerte Nachtmodus |
| `ems_ui_width` / `ems_ui_height` | `800` / `480` | Bildschirmgröße; Home-Panel `1024` / `600` |
| `home_poll_interval` | `3` | Home-Panel: Abfrage der Räume in Sekunden (gedimmt 15 s) |
| `home_top`, `home_rail`, `home_tile_w`, `home_tile_h`, `home_chips_x`, `home_chips_w`, `home_date_x`, `home_hide_date` | Werte für 10" | Home-Panel: Maße der Kopfzeile, Raumleiste und Kacheln; `home-panel-5.yaml` setzt sie für 800×480 |
| `s2f_calendar` / `s2f_poll_interval` | `calendar.familienplaner` / `60s` | Seite Shift2Family: Kalender in Home Assistant (nur vor Integration 1.5.0) und Abfrageintervall |
| `home_return_after_s` | `300` | Home-Panel: zurück zur Hauptansicht nach so vielen Sekunden ohne Berührung (0 = nie) |

## Fehlersuche

Die Kopfzeile des Displays und der Sensor **„EMS Verbindung“** in Home
Assistant zeigen den Zustand:

| Anzeige | Ursache / Abhilfe |
|---|---|
| Warte auf Home Assistant … | Display ist nicht in HA eingebunden oder die API-Verbindung fehlt |
| Home Assistant: … not allowed … | Schritt 4 fehlt: Aktionen für das Gerät erlauben |
| Keine Antwort von Home Assistant / bleibt bei „Anmeldung über Home Assistant …“ | Schritt 4 fehlt: Home Assistant ignoriert Aktionen von Geräten ohne diese Erlaubnis (Hinweis unter Einstellungen → Reparaturen). Nach dem Einschalten meldet sich das Display innerhalb einer Minute an |
| Home Assistant: … ems_core.display_login not found | Integration EMS Core älter als 0.9 |
| Home Assistant: Dieses EMS kann noch keine Displays anmelden | EMS aktualisieren |
| EMS nicht erreichbar | Die Adresse in der EMS-Core-Integration ist vom Display aus nicht erreichbar (z. B. `homeassistant.local`). IP-Adresse eintragen oder `ems_url` setzen |
| EMS lehnt ab: … | Rechte des Zugangs reichen nicht (Lademodus braucht Admin) |
| ems_url fehlt in der Konfiguration | Ohne HA (`ems_login: code`) muss `ems_url` gesetzt sein |
| EMS zu alt für die Kopplung | EMS aktualisieren (Kopplung per Code gibt es ab der Version mit „Gerät koppeln“) |
| Code abgelaufen, hole neuen … | Normal nach 10 Minuten, neuen Code im EMS eingeben |

Fehler beim Kompilieren:

| Meldung | Abhilfe |
|---|---|
| `Secret 'ems_display_api_key' not defined` (oder `wifi_ssid`, `wifi_password`) | Eintrag in `secrets.yaml` fehlt, siehe Schritt 2 |
| `Invalid key format, please check it's using base64` | `ems_display_api_key` ist kein 32-Byte-Base64-Schlüssel, neu erzeugen |
| Paket/Datei von GitHub nicht ladbar | ESPHome braucht beim Kompilieren Internet |

Anzeige:

| Problem | Abhilfe |
|---|---|
| Bild wandert/rollt nach oben | Ab dieser Version synchronisiert das Display jedes Bild neu. Tritt es trotzdem auf: in der Vorlage unter `substitutions` `display_pclk: 14MHz` setzen (CrowPanel Advance) |
| Display nach einem Update ohne WLAN (Log: `Errno 113`, Gerät offline) | Ein automatisches Update hat mit anderen WLAN-Daten gebaut, siehe „WLAN und nächtliche Updates“. Hotspot „EMS-Display“ nutzen oder per USB neu aufspielen |
| Wake-Word reagiert nur einmal | In HA die Diagnose-Sensoren **Wake-Word hört zu** und **Sprachassistent aktiv** ansehen. Hängt der Assistent, beendet das Display den Durchlauf nach 60 s selbst und hört wieder zu |
| Bild flackert | `display_pclk` wieder erhöhen (16MHz oder 20MHz) |

Mehr im Log: ESPHome-Dashboard → Display → **Logs**, Einträge mit `[ems]`.
