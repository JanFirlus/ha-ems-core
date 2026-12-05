"""Konstanten für die EMS-Core-Integration."""
from datetime import timedelta

DOMAIN = "ems_core"

CONF_HOST = "host"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
# Refresh-Sitzung im EMS (ab 0.3): ersetzt das gespeicherte Passwort, geht mit 2FA
CONF_REFRESH_TOKEN = "refresh_token"
CONF_OTP = "otp"

# Option: zusätzlich alle EMS-Geräte, Energiefluss und §14a melden (alter
# Umfang bis 0.1). Standard aus: die Integration meldet nur Ladepunkte und
# Fahrzeuge (Energie, Kosten, erkanntes Fahrzeug, Ladeleistung).
CONF_INCLUDE_DEVICES = "include_devices"
DEFAULT_INCLUDE_DEVICES = False

DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)

# unique_id-Präfixe der Ladeentitäten (alles andere = alter Geräte-Umfang)
UID_CHARGE_POINT = "cp"
UID_VEHICLE = "veh"
UID_HUB = "hub"

# Bekannte Leistungs-Keys in den Adapter-Detail-Dicts, gleiche Liste wie
# POWER_KEYS in ems-stack/ems-core/app/api/energyflow.py und
# static/app.js (extractPowerW) - drei Sprachen, eine Konvention.
POWER_KEYS = ("power", "apower", "current_power_w", "power_w", "leistung")
