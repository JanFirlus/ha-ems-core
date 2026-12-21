"""Konstanten für die EMS-Core-Integration."""
from datetime import timedelta

DOMAIN = "ems_core"

CONF_HOST = "host"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
# Refresh-Sitzung im EMS (ab 0.3): ersetzt das gespeicherte Passwort, geht mit 2FA
CONF_REFRESH_TOKEN = "refresh_token"
CONF_OTP = "otp"

# Bis 0.3: Option "Alle EMS-Geräte melden" (Geräte + Energiefluss + §14a).
# Ab 0.4 kommen Energiefluss, §14a, Wärmepumpen, Preis immer aus dem EMS;
# die Option wird beim Update zu CONF_DEVICE_VALUES migriert.
CONF_INCLUDE_DEVICES = "include_devices"
# Option (Erweitert): Rohwert je EMS-Gerät als Diagnose-Sensor (alter Umfang)
CONF_DEVICE_VALUES = "device_values"
DEFAULT_DEVICE_VALUES = False

DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)

# unique_id-Präfixe der Ladeentitäten (alles andere = alter Geräte-Umfang)
UID_CHARGE_POINT = "cp"
UID_VEHICLE = "veh"
UID_HUB = "hub"

# Bekannte Leistungs-Keys in den Adapter-Detail-Dicts, gleiche Liste wie
# POWER_KEYS in ems-stack/ems-core/app/api/energyflow.py und
# static/app.js (extractPowerW) - drei Sprachen, eine Konvention.
POWER_KEYS = ("power", "apower", "current_power_w", "power_w", "leistung")
UID_ENERGYFLOW = "energyflow"
UID_LOADMGMT = "loadmgmt"
UID_ENERGY = "energy"
UID_METER = "meter"
UID_HEAT = "heat"
UID_RULE = "rule"

# Präfixe der Entities, die die Integration ab 0.4 selbst anlegt - alles andere
# mit Endung _value/_online/_time ist der alte Geräte-Umfang
CURRENT_UID_PREFIXES = (UID_CHARGE_POINT, UID_VEHICLE, UID_HUB, UID_ENERGYFLOW, UID_LOADMGMT,
                        UID_ENERGY, UID_METER, UID_HEAT, UID_RULE)
LEGACY_DEVICE_SUFFIXES = ("_value", "_online", "_time")

SERVICE_SET_DEPARTURE = "set_departure"
SERVICE_DISPLAY_LOGIN = "display_login"
SERVICE_PANEL_STATE = "panel_state"
SERVICE_PANEL_ACTION = "panel_action"
ISSUE_OBSOLETE = "obsolete_entities"
