"""EMS-Core-Integration - verbindet Home Assistant mit einer EMS-Core-Instanz.

Das EMS ist die einzige Stelle, die mit Wallboxen, Speichern und Wärmepumpen
spricht und entscheidet. Home Assistant bekommt von dort alles lesend
(Energiefluss mit Zählerständen fürs Energie-Dashboard, Ladepunkte und
Fahrzeuge mit Kosten und Begründung, Wärmepumpen, Preis, §14a) und darf nur
Vorgaben setzen: Lademodus, Priorität, Fertig-Uhrzeit, Vorrang nach Ladeziel,
Abfahrt mit Ziel-SoC, Preissteuerungs-Regeln an/aus. Jede Vorgabe geht über
die EMS-API mit deren Rechteprüfung - nie direkt an ein Gerät. Siehe README.

Update von 0.3: Energiefluss und §14a behalten ihre IDs. Der alte Geräte-
Umfang (Rohwert/Online je EMS-Gerät) bleibt nur mit der Option "Rohwerte je
EMS-Gerät"; sonst meldet HA unter Reparaturen, welche alten Entities es gibt,
und entfernt sie erst nach Bestätigung.
"""
from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .api import EMSApiClient
from .const import (
    CONF_DEVICE_VALUES,
    CONF_HOST,
    CONF_INCLUDE_DEVICES,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_USERNAME,
    CURRENT_UID_PREFIXES,
    DEFAULT_DEVICE_VALUES,
    DOMAIN,
    ISSUE_OBSOLETE,
    LEGACY_DEVICE_SUFFIXES,
    SERVICE_SET_DEPARTURE,
)
from .coordinator import EMSCoreCoordinator
from .display import async_setup_display_login
from .panel import async_setup_panel
from .voice import async_setup_voice
from .entity import send_to_ems
from .flow_card import async_setup_flow_card

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SELECT, Platform.NUMBER,
             Platform.SWITCH, Platform.TIME, Platform.CONVERSATION]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SET_DEPARTURE_SCHEMA = vol.Schema({
    vol.Required("device_id"): cv.string,
    vol.Required("departure"): cv.datetime,
    vol.Optional("target_soc", default=80): vol.All(vol.Coerce(float), vol.Range(min=10, max=100)),
    vol.Optional("label"): vol.All(cv.string, vol.Length(max=60)),
})


def device_values(entry: ConfigEntry) -> bool:
    return bool(entry.options.get(CONF_DEVICE_VALUES, DEFAULT_DEVICE_VALUES))


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def _set_departure(call: ServiceCall) -> None:
        coordinator, vehicle_id = _vehicle_from_device(hass, call.data["device_id"])
        at = call.data["departure"]
        if at.tzinfo is None:
            at = at.replace(tzinfo=dt_util.get_default_time_zone())
        payload = {"vehicle_id": vehicle_id, "kind": "once", "at": at.isoformat(),
                   "target_soc": call.data["target_soc"], "enabled": True}
        if call.data.get("label"):
            payload["label"] = call.data["label"]
        await send_to_ems(coordinator, coordinator.client.create_departure(payload))

    hass.services.async_register(DOMAIN, SERVICE_SET_DEPARTURE, _set_departure, schema=SET_DEPARTURE_SCHEMA)
    await async_setup_display_login(hass)
    await async_setup_panel(hass)
    try:
        async_setup_voice(hass)
    except Exception:  # noqa: BLE001 - Sprachbefehle sind optional
        _LOGGER.warning("EMS-Sprachbefehle nicht verfügbar", exc_info=True)
    await async_setup_flow_card(hass)
    return True


def _vehicle_from_device(hass: HomeAssistant, device_id: str) -> tuple[EMSCoreCoordinator, str]:
    device = dr.async_get(hass).async_get(device_id)
    ident = next((i for d, i in (device.identifiers if device else ()) if d == DOMAIN and i.startswith("vehicle_")),
                 None)
    if device is None or ident is None:
        raise ServiceValidationError("Bitte ein Fahrzeug-Gerät der EMS-Core-Integration wählen")
    for entry_id in device.config_entries:
        coordinator = hass.data.get(DOMAIN, {}).get(entry_id)
        if coordinator is not None:
            return coordinator, ident.removeprefix("vehicle_")
    raise ServiceValidationError("EMS-Core-Integration für dieses Fahrzeug ist nicht geladen")


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """1 -> 2 (0.4): include_devices wird zu device_values. Wer den alten
    Geräte-Umfang eingeschaltet hatte, behält die Rohwerte je Gerät."""
    if entry.version > 2:
        return False
    if entry.version == 1:
        options = dict(entry.options)
        options[CONF_DEVICE_VALUES] = bool(options.pop(CONF_INCLUDE_DEVICES, False))
        hass.config_entries.async_update_entry(entry, options=options, version=2)
        _LOGGER.info("EMS Core: Optionen auf Version 2 migriert (Rohwerte je Gerät: %s)",
                     options[CONF_DEVICE_VALUES])
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    client = EMSApiClient(
        session,
        entry.data[CONF_HOST],
        entry.data.get(CONF_USERNAME),
        entry.data.get(CONF_PASSWORD),
        refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
    )
    coordinator = EMSCoreCoordinator(hass, client, device_values(entry))
    await coordinator.async_config_entry_first_refresh()

    # Hub-Gerät vorab anlegen: Ladepunkte/Fahrzeuge hängen per via_device daran
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name="EMS Core",
        manufacturer="EMS",
        model="EMS Core",
    )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    update_obsolete_issue(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


def obsolete_entities(hass: HomeAssistant, entry: ConfigEntry) -> list[er.RegistryEntry]:
    """Alter Geräte-Umfang (Rohwert/Online/Voll-Leer je EMS-Gerät), wenn die
    Option dafür aus ist. Alles mit einem der neuen Präfixe bleibt unberührt."""
    if device_values(entry):
        return []
    prefix = f"{entry.entry_id}_"
    out = []
    for reg in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        uid = reg.unique_id.removeprefix(prefix)
        if uid.startswith(tuple(f"{p}_" for p in CURRENT_UID_PREFIXES)):
            continue
        if uid.endswith(LEGACY_DEVICE_SUFFIXES):
            out.append(reg)
    return out


def update_obsolete_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    issue_id = f"{ISSUE_OBSOLETE}_{entry.entry_id}"
    old = obsolete_entities(hass, entry)
    if not old:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass, DOMAIN, issue_id,
        is_fixable=True, is_persistent=False, severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_OBSOLETE,
        translation_placeholders={"count": str(len(old))},
        data={"entry_id": entry.entry_id},
    )


async def _options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unloaded
