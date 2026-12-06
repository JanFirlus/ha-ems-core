"""Switch-Plattform: Vorrang nach Ladeziel, Regeln unter "Günstige Zeiten"
(z. B. Notladung) nur mit Admin-Zugang im EMS; "Laden pausiert" je Ladepunkt
mit jedem Zugang."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .controls import EMSChargePauseSwitch, setup_point_entities
from .coordinator import EMSCoreCoordinator
from .heat import setup_rule_switches
from .hub import setup_hub_controls


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: EMSCoreCoordinator = hass.data[DOMAIN][entry.entry_id]
    setup_hub_controls(coordinator, entry, async_add_entities, "switch")
    setup_rule_switches(coordinator, entry, async_add_entities)
    # Pausieren darf jeder Zugang; nur mit EMS, das Pausen kennt (Feld "paused")
    setup_point_entities(coordinator, entry, async_add_entities, EMSChargePauseSwitch,
                         needs_control=False, needs_key="paused")
