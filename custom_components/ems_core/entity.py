"""Gemeinsame Bausteine: Geräte-Infos, Basis-Entity, Vorgaben ans EMS senden."""
from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import EMSApiError, EMSRejected
from .const import DOMAIN
from .coordinator import EMSCoreCoordinator


def hub_device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="EMS Core", manufacturer="EMS",
                      model="EMS Core")


def ems_device_info(entry: ConfigEntry, device_id: str, name: str | None, model: str | None) -> DeviceInfo:
    """EMS-Gerät (Wärmepumpe, Speicher, ...): gleiche HA-Geräte-ID wie früher der
    Geräte-Umfang, damit Bereich und Name erhalten bleiben."""
    return DeviceInfo(identifiers={(DOMAIN, device_id)}, name=name or device_id, manufacturer="EMS Core",
                      model=model, via_device=(DOMAIN, entry.entry_id))


class EMSHubEntity(CoordinatorEntity[EMSCoreCoordinator]):
    """Entity unter dem "EMS Core"-Hub, Daten aus der Momentaufnahme."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, unique_suffix: str) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{unique_suffix}"
        self._attr_device_info = hub_device_info(entry)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.state is not None


async def send_to_ems(coordinator: EMSCoreCoordinator, call: Awaitable[Any]) -> None:
    """Vorgabe ans EMS schicken und danach frisch abfragen. Ablehnungen des EMS
    (Rechte, ungültig) erscheinen in HA als Fehlermeldung mit dem Grund."""
    try:
        await call
    except EMSRejected as exc:
        raise HomeAssistantError(f"EMS lehnt ab: {exc}") from exc
    except EMSApiError as exc:
        raise HomeAssistantError(f"EMS nicht erreichbar: {exc}") from exc
    await coordinator.async_request_refresh()
