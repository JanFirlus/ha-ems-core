"""Fahrzeuge aus der Momentaufnahme (/integration/state, Block ``vehicles``,
ems-stack ab "Fahrzeuge mit Ladeplan").

Ergänzt die Fahrzeug-Geräte aus charging.py (Energie/Kosten aus
/vehicles/summary) um das, was das EMS über das Auto weiß und vorhat:
Status, Ladeplan (wer plant, Ziel, Start, fertig bis, Fenster), angesteckt
und - mit Hersteller-Zugang im EMS - Reichweite, Kilometerstand, Ziel-SoC im
Auto und Restladezeit. Das EMS fragt dafür nichts zusätzlich beim Hersteller
ab; es sind die Werte seines letzten Abrufs.

Ältere EMS ohne den Block: keine dieser Entities, alles andere wie bisher.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfLength, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .charging import KIND_VEHICLE, charge_device_info
from .const import UID_VEHICLE
from .coordinator import EMSCoreCoordinator

PLAN_SOURCES = {"departure": "Abfahrt", "cheap": "Günstig laden", "octopus": "Stromanbieter"}
WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def _parse(raw: Any) -> dt.datetime | None:
    return dt_util.parse_datetime(raw) if isinstance(raw, str) else None


def _short(ts: dt.datetime, now: dt.datetime) -> str:
    local = dt_util.as_local(ts)
    today = dt_util.as_local(now).date()
    if local.date() == today:
        return local.strftime("%H:%M")
    if local.date() == today + dt.timedelta(days=1):
        return f"morgen {local:%H:%M}"
    return f"{WEEKDAYS[local.weekday()]} {local:%H:%M}"


def plan_text(plan: dict[str, Any] | None, now: dt.datetime | None = None) -> str:
    """Kurzer Satz zum Ladeplan, z. B. "Abfahrt: wartet, 80 % bis morgen 07:00"."""
    if not plan:
        return "kein Plan"
    now = now or dt_util.utcnow()
    head = PLAN_SOURCES.get(plan.get("source") or "", "Plan")
    parts = []
    if plan.get("phase_label"):
        parts.append(plan["phase_label"])
    target, ready = plan.get("target_soc"), _parse(plan.get("ready_by"))
    goal = f"{target:.0f} %" if isinstance(target, (int, float)) else None
    if goal and ready:
        parts.append(f"{goal} bis {_short(ready, now)}")
    elif ready:
        parts.append(f"fertig bis {_short(ready, now)}")
    elif goal:
        parts.append(f"Ziel {goal}")
    start = plan_start(plan, now)
    if start and start > now and plan.get("phase") != "charge":
        parts.append(f"Start {_short(start, now)}")
    return f"{head}: {', '.join(parts)}" if parts else head


def plan_start(plan: dict[str, Any] | None, now: dt.datetime | None = None) -> dt.datetime | None:
    """Nächster geplanter Ladebeginn: erstes noch nicht beendetes Fenster, sonst spätester Ladebeginn."""
    if not plan:
        return None
    now = now or dt_util.utcnow()
    for w in plan.get("windows") or []:
        start, end = _parse(w.get("start")), _parse(w.get("end"))
        if start and end and end > now:
            return start
    return _parse(plan.get("latest_start"))


def vehicle_status(v: dict[str, Any]) -> str:
    if v.get("connected"):
        return (v.get("explanation") or v.get("state_label") or "angesteckt")[:255]
    if v.get("car_charging_state"):
        return f"Auto: {v['car_charging_state']}"[:255]
    return "nicht angesteckt"


@dataclass(frozen=True, kw_only=True)
class EMSVehicleSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # nur mit Hersteller-Zugang im EMS anlegen (Werte kommen aus dem Auto)
    needs_api: bool = False


def _plan_attrs(v: dict[str, Any]) -> dict[str, Any]:
    plan = v.get("plan") or {}
    return {
        "source": plan.get("source"), "via": plan.get("via"), "phase": plan.get("phase"),
        "target_soc": plan.get("target_soc"), "ready_by": plan.get("ready_by"),
        "latest_start": plan.get("latest_start"), "need_kwh": plan.get("need_kwh"),
        "planned_kwh": plan.get("planned_kwh"), "duration_min": plan.get("duration_min"),
        "charge_now": plan.get("charge_now"), "windows": plan.get("windows") or [],
        "reason": plan.get("reason"), "charge_point_id": v.get("charge_point_id"),
    }


VEHICLE_STATE_SENSORS: tuple[EMSVehicleSensorDescription, ...] = (
    EMSVehicleSensorDescription(
        key="vehicle_status",
        translation_key="vehicle_status",
        icon="mdi:car-info",
        value_fn=vehicle_status,
        attrs_fn=lambda v: {"state": v.get("state"), "mode": v.get("mode_label"),
                            "charge_point": v.get("charge_point_name"), "paused": v.get("paused"),
                            "car_state": v.get("car_charging_state"), "car_error": v.get("car_error")},
    ),
    EMSVehicleSensorDescription(
        key="charge_plan",
        translation_key="charge_plan",
        icon="mdi:calendar-clock",
        value_fn=lambda v: plan_text(v.get("plan"))[:255],
        attrs_fn=_plan_attrs,
    ),
    EMSVehicleSensorDescription(
        key="plan_start",
        translation_key="plan_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-start",
        value_fn=lambda v: plan_start(v.get("plan")),
    ),
    EMSVehicleSensorDescription(
        key="plan_ready_by",
        translation_key="plan_ready_by",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:flag-checkered",
        value_fn=lambda v: _parse((v.get("plan") or {}).get("ready_by")),
    ),
    EMSVehicleSensorDescription(
        key="range",
        translation_key="range",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        needs_api=True,
        value_fn=lambda v: v.get("range_km"),
        attrs_fn=lambda v: {"data_at": v.get("car_data_at"), "provider": v.get("api_provider")},
    ),
    # Verbrauch aus der Ladeempfehlung des EMS (gemessen, Bordcomputer, laut Auto, angenommen)
    EMSVehicleSensorDescription(
        key="consumption",
        translation_key="consumption",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="kWh/100 km",
        suggested_display_precision=1,
        icon="mdi:lightning-bolt-outline",
        value_fn=lambda v: v.get("consumption_kwh_100km"),
        attrs_fn=lambda v: {"source": v.get("consumption_source")},
    ),
    EMSVehicleSensorDescription(
        key="efficiency",
        translation_key="efficiency",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="km/kWh",
        suggested_display_precision=2,
        icon="mdi:speedometer",
        value_fn=lambda v: v.get("km_per_kwh") or (
            round(100 / v["consumption_kwh_100km"], 2) if v.get("consumption_kwh_100km") else None),
        attrs_fn=lambda v: {"source": v.get("consumption_source")},
    ),
    EMSVehicleSensorDescription(
        key="odometer",
        translation_key="odometer",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        needs_api=True,
        value_fn=lambda v: v.get("odometer_km"),
    ),
    EMSVehicleSensorDescription(
        key="car_target_soc",
        translation_key="car_target_soc",
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:battery-charging-high",
        needs_api=True,
        value_fn=lambda v: v.get("car_target_soc"),
    ),
    EMSVehicleSensorDescription(
        key="remaining_time",
        translation_key="remaining_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        needs_api=True,
        value_fn=lambda v: v.get("car_remaining_minutes"),
    ),
)

VEHICLE_CONNECTED = BinarySensorEntityDescription(
    key="connected",
    translation_key="vehicle_connected",
    device_class=BinarySensorDeviceClass.PLUG,
)


class _EMSVehicleStateEntity(CoordinatorEntity[EMSCoreCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, vehicle_id: str, description: Any) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._vehicle_id = vehicle_id
        self._attr_unique_id = f"{entry.entry_id}_{UID_VEHICLE}_{vehicle_id}_{description.key}"
        item = coordinator.data.vehicles.get(vehicle_id) or coordinator.data.state_vehicle(vehicle_id)
        self._attr_device_info = charge_device_info(entry, KIND_VEHICLE, vehicle_id, item)

    @property
    def _item(self) -> dict[str, Any] | None:
        return self.coordinator.data.state_vehicle(self._vehicle_id)

    @property
    def available(self) -> bool:
        return super().available and self._item is not None


class EMSVehicleStateSensor(_EMSVehicleStateEntity, SensorEntity):
    entity_description: EMSVehicleSensorDescription
    _unrecorded_attributes = frozenset({"windows", "reason"})

    @property
    def native_value(self) -> Any:
        item = self._item
        return self.entity_description.value_fn(item) if item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        item = self._item
        if not item or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(item)


class EMSVehicleConnectedSensor(_EMSVehicleStateEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        item = self._item
        if not item:
            return None
        if item.get("connected"):
            return True
        # nicht an einer EMS-Wallbox erkannt: Stecker-Status aus dem Auto, falls bekannt
        car = item.get("car_plug_connected")
        return bool(car) if car is not None else False


def _build(coordinator: EMSCoreCoordinator, entry: ConfigEntry, binary: bool, known: set[str]) -> list[Entity]:
    new: list[Entity] = []
    for v in coordinator.data.section("vehicles") or []:
        vid = v.get("id")
        if not vid:
            continue
        descs = (VEHICLE_CONNECTED,) if binary else VEHICLE_STATE_SENSORS
        for desc in descs:
            key = f"{vid}:{desc.key}"
            if key in known:
                continue
            if not binary and desc.needs_api and not v.get("api_provider"):
                continue  # kein Hersteller-Zugang: erst anlegen, wenn einer eingerichtet ist
            known.add(key)
            cls = EMSVehicleConnectedSensor if binary else EMSVehicleStateSensor
            new.append(cls(coordinator, entry, vid, desc))
    return new


def setup_vehicle_state_entities(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                                 async_add_entities: AddEntitiesCallback, binary: bool) -> None:
    known: set[str] = set()
    async_add_entities(_build(coordinator, entry, binary, known))

    @callback
    def _add_new() -> None:
        new = _build(coordinator, entry, binary, known)
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(_add_new))
