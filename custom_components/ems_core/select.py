"""Select-Plattform: Lademodus je Ladepunkt, Umfang "Vorrang nach Ladeziel".
Nur mit Admin-Zugang im EMS; das EMS prüft und entscheidet."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .controls import EMSChargeModeSelect, setup_point_entities
from .coordinator import EMSCoreCoordinator
from .hub import setup_hub_controls


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: EMSCoreCoordinator = hass.data[DOMAIN][entry.entry_id]
    setup_point_entities(coordinator, entry, async_add_entities, EMSChargeModeSelect, needs_control=True)
    setup_hub_controls(coordinator, entry, async_add_entities, "select")
