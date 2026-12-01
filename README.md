# EMS Core – Home Assistant Integration

Custom Component für Home Assistant, die sich mit einer [EMS-Core](https://github.com/JanFirlus/ems-stack)-Instanz
verbindet und ihre Ladepunkte und Fahrzeuge als native HA-Entities
bereitstellt: geladene Energie und Kosten je Ladepunkt und Fahrzeug,
erkanntes Fahrzeug, Ladeleistung. Gerätestatus, Energiefluss und §14a gibt
es optional (siehe unten).

**Reines Monitoring.** Es wird nichts von HA aus am EMS gesteuert
(kein Setzen von Wallbox-Strom, Akku-Notladung, Wärmepumpen-Kontakten o.ä.) –
das ist bewusst nicht Teil dieser Version.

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
- **Benutzername** + **Passwort** eines EMS-Users (Admin-Rechte sind nicht nötig,
  ein normaler `role: user`-Account reicht für alle Lesezugriffe)

## Entities

**Standard (ab 0.2): nur Ladepunkte und Fahrzeuge** – welches Fahrzeug wie
viel geladen hat und was es gekostet hat. Datenquelle ist
`/api/v1/vehicles/summary` im EMS (braucht ein aktuelles ems-stack).

- Je **Ladepunkt** ein HA-Gerät (gleiche Geräte-ID wie früher die Wallbox):
  Ladeleistung, erkanntes Fahrzeug, Energie/Kosten gesamt, Energie davon
  aus Netz bzw. PV gesamt, Energie/Kosten
  aktueller Ladevorgang, Energie/Kosten letzter Ladevorgang (Beginn, Ende,
  Fahrzeug als Attribute), `binary_sensor` Lädt und Fahrzeug angesteckt
- Je **Fahrzeug** ein HA-Gerät: Ladeleistung, Ladepunkt, an dem es gerade
  lädt, Ladestand (nur wenn das EMS einen SoC hat, z. B. über Octopus),
  Energie/Kosten gesamt, Netz-/PV-Energie gesamt, aktueller und letzter
  Ladevorgang, `binary_sensor` Lädt
- Unter dem "EMS Core"-Hub: Strompreis, mit dem das EMS gerade rechnet (EUR/kWh,
  Attribut `feedin_per_kwh` = Wert einer PV-kWh)

"Energie gesamt" ist `total_increasing` (kWh) und passt direkt ins
Energie-Dashboard (z. B. als eigener Verbraucher je Fahrzeug), "Kosten
gesamt" ist `monetary`/`total` in EUR. Die Kosten rechnet das EMS: der
Netzanteil zum Netzpreis zur Ladezeit (Octopus-Tarif, sonst Fallback-Preis),
der PV-Anteil kostenlos abzüglich der entgangenen Einspeisevergütung
(Einstellung im EMS); ältere Ladevorgänge sind aus der Energie-Historie geschätzt
(Attribut `cost_estimated`). Wird ein Ladevorgang im EMS nachträglich einem
anderen Fahrzeug zugeordnet, verschieben sich die Fahrzeug-Summen
entsprechend.

Neue Ladepunkte und Fahrzeuge im EMS erscheinen ohne Neuladen.

### Option "Alle EMS-Geräte melden"

Einstellungen → Geräte & Dienste → EMS Core → Konfigurieren. Eingeschaltet
kommt zusätzlich der alte Umfang dazu:

- Pro EMS-Gerät ein eigenes HA-Gerät mit:
  - Hauptwert-Sensor (Leistung/SOC/Text, je nachdem was der Adapter liefert;
    alle übrigen Rohwerte als Attribute)
  - Online/Offline (`binary_sensor`)
  - bei Akkus zusätzlich eine Voll/Leer-Schätzung
- Unter einem "EMS Core"-Sammel-Gerät: PV-Erzeugung, Netzbezug, Netzeinspeisung,
  Hausverbrauch, Verbraucher, Akku-Leistung, Akku-SOC, §14a-Limit/Verfügbar/
  Grundlast-Reserve, §14a aktiv (`binary_sensor`)

Beim Update von 0.1 ist die Option aus: die alten Entities werden nicht mehr
angelegt, aber nicht gelöscht. HA zeigt sie als "nicht mehr bereitgestellt";
entfernen geht dort von Hand, Option wieder an bringt sie mit denselben IDs
zurück.

Poll-Intervall: 30s (fest).

## Bekannte Einschränkungen

- Mit "Alle EMS-Geräte melden": neue Geräte, die im EMS **nach** dem
  Einrichten angelegt werden, tauchen erst nach einem Neuladen der
  Integration auf (Ladepunkte/Fahrzeuge dagegen sofort).
- Das EMS-Login-Token läuft nach 30 Minuten ab (Server-Default); die
  Integration loggt sich bei Bedarf automatisch neu ein, das ist normal und
  braucht kein manuelles Eingreifen.

## Tests

```
pip install -r requirements_test.txt
pytest
```
