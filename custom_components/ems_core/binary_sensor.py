"""Binary-Sensor-Plattform für EMS-Core: Ladepunkte/Fahrzeuge (lädt, angesteckt),
§14a aktiv und "Messwerte veraltet" am Hub; optional Online je EMS-Gerät."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .charging import setup_charge_entities
from .const import DOMAIN
from .coordinator import EMSCoreCoordinator, EMSDeviceData
from .hub import setup_hub_binary
from .sensor import device_info_for
from .vehicle import setup_vehicle_state_entities


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: EMSCoreCoordinator = hass.data[DOMAIN][entry.entry_id]

    setup_charge_entities(coordinator, entry, async_add_entities, binary=True)
    setup_vehicle_state_entities(coordinator, entry, async_add_entities, binary=True)
    setup_hub_binary(coordinator, entry, async_add_entities)
    if coordinator.device_values:
        async_add_entities(EMSDeviceOnlineSensor(coordinator, entry, device_id)
                           for device_id in coordinator.data.devices)


class EMSDeviceOnlineSensor(CoordinatorEntity[EMSCoreCoordinator], BinarySensorEntity):
    """Erweitert: Online je EMS-Gerät (alter Geräte-Umfang, gleiche IDs)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, device_id: str) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._device_id = device_id
        self._attr_unique_id = f"{entry.entry_id}_{device_id}_online"

    @property
    def _device_data(self) -> EMSDeviceData | None:
        return self.coordinator.data.devices.get(self._device_id)

    @property
    def name(self) -> str | None:
        data = self._device_data
        return f"{data.device['name']} Online" if data else None

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for(self._entry, self._device_id, self._device_data)

    @property
    def available(self) -> bool:
        return super().available and self._device_data is not None

    @property
    def is_on(self) -> bool | None:
        data = self._device_data
        return data.status.get("online") if data and data.status else None
