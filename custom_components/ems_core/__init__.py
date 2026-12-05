"""EMS-Core-Integration - verbindet Home Assistant mit einer EMS-Core-Instanz.

Reine Monitoring-Integration (lesend). Standard: das EMS meldet nur seine
Ladepunkte und Fahrzeuge - welches Fahrzeug wie viel geladen hat und was es
gekostet hat. Per Option ("Alle EMS-Geräte melden") zusätzlich der alte
Umfang: Gerätestatus, Energiefluss und §14a-Lastmanagement. Keine Steuerung
aus HA heraus - siehe README.

Ist die Option aus, legt die Integration die alten Entities nicht mehr an,
löscht sie aber auch nicht: HA zeigt sie als "nicht mehr bereitgestellt",
entfernen kann man sie dort von Hand. Option wieder an = gleiche IDs.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import EMSApiClient
from .const import (
    CONF_HOST,
    CONF_INCLUDE_DEVICES,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_USERNAME,
    DEFAULT_INCLUDE_DEVICES,
    DOMAIN,
)
from .coordinator import EMSCoreCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]


def include_devices(entry: ConfigEntry) -> bool:
    return bool(entry.options.get(CONF_INCLUDE_DEVICES, DEFAULT_INCLUDE_DEVICES))


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    client = EMSApiClient(
        session,
        entry.data[CONF_HOST],
        entry.data.get(CONF_USERNAME),
        entry.data.get(CONF_PASSWORD),
        refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
    )
    coordinator = EMSCoreCoordinator(hass, client, include_devices(entry))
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
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def _options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unloaded
