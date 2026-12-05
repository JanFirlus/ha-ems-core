"""Number-Plattform: Priorität je Ladepunkt (Admin), Ziel-SoC der nächsten Abfahrt."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .controls import EMSChargePriorityNumber, EMSDepartureSocNumber, setup_point_entities, setup_vehicle_entities
from .coordinator import EMSCoreCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: EMSCoreCoordinator = hass.data[DOMAIN][entry.entry_id]
    setup_point_entities(coordinator, entry, async_add_entities, EMSChargePriorityNumber, needs_control=True)
    setup_vehicle_entities(coordinator, entry, async_add_entities, EMSDepartureSocNumber)
