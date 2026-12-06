"""Ladepunkte und Fahrzeuge: Status mit Begründung und Vorgaben ans EMS.

Lesen: je Ladepunkt ein Status-Sensor mit dem Klartext des EMS ("Lädt · Nur PV:
Überschuss erreicht die Schwelle · Durch Hausanschluss-Limit begrenzt"),
je Fahrzeug die nächste Abfahrt.

Vorgaben (HA steuert keine Wallbox, das EMS entscheidet und regelt):
- Lademodus, Priorität, "Günstig laden: fertig bis" je Ladepunkt
  -> PATCH /api/v1/charging/points/{id} (nur Admin-Zugang, sonst nicht angelegt)
- Ziel-SoC der nächsten Abfahrt je Fahrzeug -> PUT /api/v1/departures/{id}
  (jeder Zugang, wie im EMS)
- Laden pausiert je Ladepunkt (Schalter) -> POST .../pause bzw. .../resume
  (jeder Zugang). Einschalten pausiert bis zum Abstecken; wurde im EMS "bis
  Fortsetzen" pausiert, steht das im Attribut until.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .charging import KIND_CHARGE_POINT, KIND_VEHICLE, charge_device_info
from .const import UID_CHARGE_POINT, UID_VEHICLE
from .coordinator import EMSCoreCoordinator
from .entity import send_to_ems


class _PointEntity(CoordinatorEntity[EMSCoreCoordinator]):
    """Entity am Ladepunkt-Gerät, Daten aus der Momentaufnahme (charging.points)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, wallbox_id: str, key: str) -> None:
        super().__init__(coordinator)
        self._wallbox_id = wallbox_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{UID_CHARGE_POINT}_{wallbox_id}_{key}"
        self._attr_device_info = charge_device_info(entry, KIND_CHARGE_POINT, wallbox_id, self._point)

    @property
    def _point(self) -> dict[str, Any] | None:
        return self.coordinator.data.point(self._wallbox_id)

    @property
    def available(self) -> bool:
        return super().available and self._point is not None


class EMSChargeStatusSensor(_PointEntity, SensorEntity):
    """Was passiert, warum, was begrenzt - Text aus dem EMS, HA rechnet nichts nach."""

    _attr_icon = "mdi:ev-station"

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, wallbox_id: str) -> None:
        super().__init__(coordinator, entry, wallbox_id, "charge_status")

    @property
    def native_value(self) -> str | None:
        point = self._point
        return point.get("explanation") if point else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        point = self._point
        if not point:
            return None
        return {
            "state": point.get("state"),
            "state_label": point.get("state_label"),
            "detail": point.get("state_detail"),
            "reason": point.get("reason"),
            "limit": point.get("limit"),
            "limited_by": point.get("limited_by"),
            "mode": point.get("mode_label"),
            "effective_mode": point.get("effective_mode"),
            "target_amps": point.get("target_amps"),
            "phases": point.get("phases"),
            # geplante Herkunft (aus dem Netzsaldo, keine Messung am Kabel)
            "origin_pv_w": (point.get("origin") or {}).get("pv_w"),
            "origin_battery_w": (point.get("origin") or {}).get("battery_w"),
            "origin_grid_w": (point.get("origin") or {}).get("grid_w"),
            "departure": point.get("departure"),
            "plan_priority": point.get("plan_priority"),
        }


class EMSChargeModeSelect(_PointEntity, SelectEntity):
    _attr_icon = "mdi:car-cog"

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, wallbox_id: str) -> None:
        super().__init__(coordinator, entry, wallbox_id, "charge_mode")

    def _modes(self) -> list[dict[str, Any]]:
        return self.coordinator.data.section("charging", "modes") or []

    @property
    def options(self) -> list[str]:
        # Modi ohne passenden Anbieter (available=false, z. B. kein Octopus-Gerät
        # oder kein Tarif mit wechselnden Preisen) nur, wenn der Ladepunkt sie nutzt
        point = self._point
        current = point.get("mode") if point else None
        return [m["label"] for m in self._modes() if m.get("available", True) or m["id"] == current]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        point = self._point
        mode = next((m for m in self._modes() if point and m["id"] == point.get("mode")), None)
        if not mode:
            return None
        return {"mode_id": mode["id"], "provider": mode.get("provider"), "hint": mode.get("hint"),
                "available": mode.get("available", True)}

    @property
    def current_option(self) -> str | None:
        point = self._point
        mode = point.get("mode") if point else None
        return next((m["label"] for m in self._modes() if m["id"] == mode), None)

    async def async_select_option(self, option: str) -> None:
        mode = next((m["id"] for m in self._modes() if m["label"] == option), option)
        await send_to_ems(self.coordinator,
                          self.coordinator.client.patch_charge_point(self._wallbox_id, mode=mode))


class EMSChargePauseSwitch(_PointEntity, SwitchEntity):
    """Laden pausiert: Vorrang vor jeder Regelung im EMS, der Lademodus bleibt."""

    _attr_icon = "mdi:pause-circle-outline"

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, wallbox_id: str) -> None:
        super().__init__(coordinator, entry, wallbox_id, "charge_paused")

    @property
    def is_on(self) -> bool | None:
        point = self._point
        return bool(point.get("paused")) if point else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        pause = (self._point or {}).get("paused")
        if not pause:
            return None
        return {"since": pause.get("since"), "by": pause.get("by"), "until": pause.get("until"),
                "reason": pause.get("reason")}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.pause_charge_point(self._wallbox_id, "unplug"))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.resume_charge_point(self._wallbox_id))


class EMSChargePriorityNumber(_PointEntity, NumberEntity):
    """Priorität wie im EMS: kleiner = wichtiger (gilt auch für §14a)."""

    _attr_icon = "mdi:order-numeric-ascending"
    _attr_native_min_value = 0
    _attr_native_max_value = 1000
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, wallbox_id: str) -> None:
        super().__init__(coordinator, entry, wallbox_id, "charge_priority")

    @property
    def native_value(self) -> float | None:
        point = self._point
        return point.get("priority") if point else None

    async def async_set_native_value(self, value: float) -> None:
        await send_to_ems(self.coordinator,
                          self.coordinator.client.patch_charge_point(self._wallbox_id, priority=int(value)))


class EMSCheapReadyTime(_PointEntity, TimeEntity):
    """Lademodus "Günstig laden": bis wann das Auto voll sein soll."""

    _attr_icon = "mdi:clock-end"

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, wallbox_id: str) -> None:
        super().__init__(coordinator, entry, wallbox_id, "cheap_ready_by")

    @property
    def native_value(self) -> dt.time | None:
        point = self._point
        raw = point.get("cheap_ready_by") if point else None
        if not isinstance(raw, str):
            return None
        try:
            hour, minute = (int(x) for x in raw.split(":")[:2])
            return dt.time(hour, minute)
        except ValueError:
            return None

    async def async_set_value(self, value: dt.time) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.patch_charge_point(
            self._wallbox_id, cheap_ready_by=f"{value.hour:02d}:{value.minute:02d}"))


# --- Fahrzeuge: Abfahrt ----------------------------------------------------------


class _VehicleEntity(CoordinatorEntity[EMSCoreCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, vehicle_id: str, key: str) -> None:
        super().__init__(coordinator)
        self._vehicle_id = vehicle_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{UID_VEHICLE}_{vehicle_id}_{key}"
        dep = coordinator.data.departure_vehicle(vehicle_id) or {}
        item = coordinator.data.vehicles.get(vehicle_id) or {"name": dep.get("vehicle_name")}
        self._attr_device_info = charge_device_info(entry, KIND_VEHICLE, vehicle_id, item)

    @property
    def _dep(self) -> dict[str, Any] | None:
        return self.coordinator.data.departure_vehicle(self._vehicle_id)

    @property
    def available(self) -> bool:
        return super().available and self._dep is not None


class EMSNextDepartureSensor(_VehicleEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:car-clock"

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, vehicle_id: str) -> None:
        super().__init__(coordinator, entry, vehicle_id, "next_departure")

    @property
    def native_value(self) -> dt.datetime | None:
        raw = (self._dep or {}).get("next_at")
        return dt_util.parse_datetime(raw) if isinstance(raw, str) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        dep = self._dep
        if not dep:
            return None
        item = self.coordinator.data.departure_item(dep.get("next_departure_id") or "") or {}
        return {"target_soc": dep.get("next_target_soc"), "departure_id": dep.get("next_departure_id"),
                "kind": item.get("kind"), "label": item.get("label"), "charge_point_id": dep.get("wallbox_id")}


class EMSDepartureSocNumber(_VehicleEntity, NumberEntity):
    """Ziel-SoC der nächsten Abfahrt. Ohne geplante Abfahrt nicht verfügbar -
    neue Abfahrten über die Aktion ems_core.set_departure."""

    _attr_icon = "mdi:battery-arrow-up"
    _attr_native_min_value = 10
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, vehicle_id: str) -> None:
        super().__init__(coordinator, entry, vehicle_id, "departure_target_soc")

    @property
    def available(self) -> bool:
        return super().available and bool((self._dep or {}).get("next_departure_id"))

    @property
    def native_value(self) -> float | None:
        return (self._dep or {}).get("next_target_soc")

    async def async_set_native_value(self, value: float) -> None:
        dep_id = (self._dep or {}).get("next_departure_id")
        item = self.coordinator.data.departure_item(dep_id or "")
        if not item:
            return
        payload = {k: item.get(k) for k in ("vehicle_id", "kind", "at", "weekdays", "time", "enabled", "label")}
        payload["target_soc"] = float(value)
        await send_to_ems(self.coordinator, self.coordinator.client.update_departure(dep_id, payload))


# --- Aufbau ---------------------------------------------------------------------

PointFactory = Callable[[EMSCoreCoordinator, ConfigEntry, str], Entity]


def _setup(coordinator: EMSCoreCoordinator, entry: ConfigEntry, async_add_entities: AddEntitiesCallback,
           build: Callable[[set[str]], list[Entity]]) -> None:
    known: set[str] = set()
    async_add_entities(build(known))

    @callback
    def _add_new() -> None:
        new = build(known)
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(_add_new))


def setup_point_entities(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                         async_add_entities: AddEntitiesCallback, factory: PointFactory,
                         needs_control: bool, needs_key: str | None = None) -> None:
    """Je Ladepunkt aus der Momentaufnahme eine Entity; Vorgaben nur mit Recht dazu.
    needs_key: nur anlegen, wenn das EMS dieses Feld liefert (neuere Funktion)."""
    def build(known: set[str]) -> list[Entity]:
        data = coordinator.data
        if needs_control and not data.can_control:
            return []
        new: list[Entity] = []
        for point in data.section("charging", "points") or []:
            if needs_key and needs_key not in point:
                continue
            if point["id"] not in known:
                known.add(point["id"])
                new.append(factory(coordinator, entry, point["id"]))
        return new

    _setup(coordinator, entry, async_add_entities, build)


def setup_vehicle_entities(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                           async_add_entities: AddEntitiesCallback,
                           factory: Callable[[EMSCoreCoordinator, ConfigEntry, str], Entity]) -> None:
    """Je Fahrzeug mit Abfahrtszeiten-Funktion (Modul departures im EMS)."""
    def build(known: set[str]) -> list[Entity]:
        new: list[Entity] = []
        for veh in coordinator.data.section("departures", "vehicles") or []:
            if veh["vehicle_id"] not in known:
                known.add(veh["vehicle_id"])
                new.append(factory(coordinator, entry, veh["vehicle_id"]))
        return new

    _setup(coordinator, entry, async_add_entities, build)
