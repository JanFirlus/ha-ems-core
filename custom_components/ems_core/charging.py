"""Ladepunkte und Fahrzeuge als HA-Entities (Daten aus /api/v1/vehicles/summary).

Je Ladepunkt und je Fahrzeug ein HA-Gerät unter dem "EMS Core"-Hub:
Energie und Kosten gesamt (fürs Energie-Dashboard), aktueller und letzter
Ladevorgang, erkanntes Fahrzeug bzw. Ladepunkt, Ladeleistung, lädt/angesteckt.

Kosten laut EMS: Netzanteil zum Netzpreis zur Ladezeit (Octopus-Tarif bzw.
Fallback), PV-Anteil zur entgangenen Einspeisevergütung - berechnet im EMS,
Home Assistant rechnet nichts nach.

Neue Ladepunkte/Fahrzeuge im EMS erscheinen ohne Neuladen (Listener auf den
Coordinator); gelöschte werden unavailable.
"""
from __future__ import annotations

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
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo, Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, UID_CHARGE_POINT, UID_HUB, UID_VEHICLE
from .coordinator import EMSCoreCoordinator

KIND_CHARGE_POINT = "charge_point"
KIND_VEHICLE = "vehicle"


def _session(item: dict[str, Any], key: str, field: str) -> Any:
    session = item.get(key)
    return session.get(field) if isinstance(session, dict) else None


def _session_attrs(item: dict[str, Any], key: str) -> dict[str, Any]:
    session = item.get(key)
    if not isinstance(session, dict):
        return {}
    return {
        "started_at": session.get("started_at"),
        "ended_at": session.get("ended_at"),
        "charge_point": session.get("wallbox_name"),
        "vehicle": session.get("vehicle_name"),
        "energy_kwh": session.get("energy_kwh"),
        "cost": session.get("cost_eur"),
        "grid_kwh": session.get("grid_kwh"),
        "pv_kwh": session.get("pv_kwh"),
        "cost_estimated": session.get("cost_estimated"),
    }


@dataclass(frozen=True, kw_only=True)
class EMSChargeSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    monetary: bool = False
    # Entity nur anlegen, wenn das Feld beim Start einen Wert hat (z. B. SoC ohne Octopus)
    only_if_present: bool = False


@dataclass(frozen=True, kw_only=True)
class EMSChargeBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], bool | None]


ENERGY_TOTAL = EMSChargeSensorDescription(
    key="energy_total",
    translation_key="energy_total",
    device_class=SensorDeviceClass.ENERGY,
    state_class=SensorStateClass.TOTAL_INCREASING,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    suggested_display_precision=2,
    value_fn=lambda d: d.get("energy_total_kwh"),
    attrs_fn=lambda d: {"sessions": d.get("sessions")},
)
GRID_TOTAL = EMSChargeSensorDescription(
    key="grid_energy_total",
    translation_key="grid_energy_total",
    device_class=SensorDeviceClass.ENERGY,
    state_class=SensorStateClass.TOTAL_INCREASING,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    suggested_display_precision=2,
    value_fn=lambda d: d.get("grid_total_kwh"),
)
PV_TOTAL = EMSChargeSensorDescription(
    key="pv_energy_total",
    translation_key="pv_energy_total",
    device_class=SensorDeviceClass.ENERGY,
    state_class=SensorStateClass.TOTAL_INCREASING,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    suggested_display_precision=2,
    value_fn=lambda d: d.get("pv_total_kwh"),
)
COST_TOTAL = EMSChargeSensorDescription(
    key="cost_total",
    translation_key="cost_total",
    device_class=SensorDeviceClass.MONETARY,
    state_class=SensorStateClass.TOTAL,
    suggested_display_precision=2,
    monetary=True,
    value_fn=lambda d: d.get("cost_total_eur"),
)
SESSION_ENERGY = EMSChargeSensorDescription(
    key="session_energy",
    translation_key="session_energy",
    device_class=SensorDeviceClass.ENERGY,
    state_class=SensorStateClass.TOTAL_INCREASING,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    suggested_display_precision=2,
    value_fn=lambda d: _session(d, "current_session", "energy_kwh"),
    attrs_fn=lambda d: _session_attrs(d, "current_session"),
)
SESSION_COST = EMSChargeSensorDescription(
    key="session_cost",
    translation_key="session_cost",
    device_class=SensorDeviceClass.MONETARY,
    suggested_display_precision=2,
    monetary=True,
    value_fn=lambda d: _session(d, "current_session", "cost_eur"),
)
LAST_ENERGY = EMSChargeSensorDescription(
    key="last_session_energy",
    translation_key="last_session_energy",
    device_class=SensorDeviceClass.ENERGY,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    suggested_display_precision=2,
    value_fn=lambda d: _session(d, "last_session", "energy_kwh"),
    attrs_fn=lambda d: _session_attrs(d, "last_session"),
)
LAST_COST = EMSChargeSensorDescription(
    key="last_session_cost",
    translation_key="last_session_cost",
    device_class=SensorDeviceClass.MONETARY,
    suggested_display_precision=2,
    monetary=True,
    value_fn=lambda d: _session(d, "last_session", "cost_eur"),
    attrs_fn=lambda d: _session_attrs(d, "last_session"),
)
POWER = EMSChargeSensorDescription(
    key="power",
    translation_key="charge_power",
    device_class=SensorDeviceClass.POWER,
    state_class=SensorStateClass.MEASUREMENT,
    native_unit_of_measurement=UnitOfPower.WATT,
    suggested_display_precision=0,
    value_fn=lambda d: d.get("power_w"),
)

CHARGE_POINT_SENSORS: tuple[EMSChargeSensorDescription, ...] = (
    POWER,
    EMSChargeSensorDescription(
        key="vehicle",
        translation_key="vehicle",
        icon="mdi:car-electric",
        value_fn=lambda d: d.get("vehicle_name"),
        attrs_fn=lambda d: {"vehicle_id": d.get("vehicle_id")},
    ),
    ENERGY_TOTAL,
    GRID_TOTAL,
    PV_TOTAL,
    COST_TOTAL,
    SESSION_ENERGY,
    SESSION_COST,
    LAST_ENERGY,
    LAST_COST,
)

VEHICLE_SENSORS: tuple[EMSChargeSensorDescription, ...] = (
    POWER,
    EMSChargeSensorDescription(
        key="charge_point",
        translation_key="charge_point",
        icon="mdi:ev-station",
        value_fn=lambda d: d.get("charge_point_name"),
        attrs_fn=lambda d: {"charge_point_id": d.get("charge_point_id")},
    ),
    EMSChargeSensorDescription(
        key="soc",
        translation_key="soc",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        only_if_present=True,
        value_fn=lambda d: d.get("soc_percent"),
    ),
    ENERGY_TOTAL,
    GRID_TOTAL,
    PV_TOTAL,
    COST_TOTAL,
    SESSION_ENERGY,
    SESSION_COST,
    LAST_ENERGY,
    LAST_COST,
)

CHARGING = EMSChargeBinaryDescription(
    key="charging",
    translation_key="charging",
    device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
    value_fn=lambda d: d.get("charging"),
)
CHARGE_POINT_BINARY: tuple[EMSChargeBinaryDescription, ...] = (
    CHARGING,
    EMSChargeBinaryDescription(
        key="plugged",
        translation_key="plugged",
        device_class=BinarySensorDeviceClass.PLUG,
        value_fn=lambda d: d.get("vehicle_connected"),
    ),
)
VEHICLE_BINARY: tuple[EMSChargeBinaryDescription, ...] = (CHARGING,)


def _items(coordinator: EMSCoreCoordinator, kind: str) -> dict[str, dict[str, Any]]:
    return coordinator.data.charge_points if kind == KIND_CHARGE_POINT else coordinator.data.vehicles


def charge_device_info(entry: ConfigEntry, kind: str, item_id: str, item: dict[str, Any] | None) -> DeviceInfo:
    # Ladepunkt = dieselbe HA-Geräte-ID wie früher die Wallbox (Bereich/Name bleiben erhalten)
    identifier = item_id if kind == KIND_CHARGE_POINT else f"vehicle_{item_id}"
    name = (item or {}).get("name") or item_id
    return DeviceInfo(
        identifiers={(DOMAIN, identifier)},
        name=name,
        manufacturer="EMS Core",
        model="Ladepunkt" if kind == KIND_CHARGE_POINT else "Fahrzeug",
        via_device=(DOMAIN, entry.entry_id),
    )


class _EMSChargeEntity(CoordinatorEntity[EMSCoreCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, kind: str, item_id: str,
                 description: Any) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._entry = entry
        self._kind = kind
        self._item_id = item_id
        prefix = UID_CHARGE_POINT if kind == KIND_CHARGE_POINT else UID_VEHICLE
        self._attr_unique_id = f"{entry.entry_id}_{prefix}_{item_id}_{description.key}"
        self._attr_device_info = charge_device_info(entry, kind, item_id, self._item)

    @property
    def _item(self) -> dict[str, Any] | None:
        return _items(self.coordinator, self._kind).get(self._item_id)

    @property
    def available(self) -> bool:
        return super().available and self._item is not None


class EMSChargeSensor(_EMSChargeEntity, SensorEntity):
    entity_description: EMSChargeSensorDescription

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.monetary:
            return self.coordinator.data.currency
        return self.entity_description.native_unit_of_measurement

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


class EMSChargeBinarySensor(_EMSChargeEntity, BinarySensorEntity):
    entity_description: EMSChargeBinaryDescription

    @property
    def is_on(self) -> bool | None:
        item = self._item
        return self.entity_description.value_fn(item) if item else None


class EMSPriceSensor(CoordinatorEntity[EMSCoreCoordinator], SensorEntity):
    """Aktueller Strompreis laut EMS (Octopus, Tibber, Tarif-Vorlage oder
    Ersatzpreis) - derselbe, mit dem das EMS Ladekosten rechnet und plant."""

    _attr_has_entity_name = True
    _attr_translation_key = "price"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:cash"
    _attr_suggested_display_precision = 4
    _unrecorded_attributes = frozenset({"slots"})

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{UID_HUB}_price"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="EMS Core",
                                            manufacturer="EMS", model="EMS Core")

    @property
    def native_unit_of_measurement(self) -> str:
        return f"{self.coordinator.data.currency}/kWh"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        ct = data.section("price", "current_ct_kwh") if data.state is not None else data.price_ct_kwh
        return None if ct is None else round(ct / 100, 5)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        from .hub import _price_attrs

        data = self.coordinator.data
        if data.state is not None:
            return _price_attrs(data)
        # Wert einer PV-kWh beim Laden (entgangene Einspeisevergütung)
        ct = data.feedin_ct_kwh
        return {"feedin_per_kwh": None if ct is None else round(ct / 100, 5)}


def _build(coordinator: EMSCoreCoordinator, entry: ConfigEntry, binary: bool,
           known: set[str]) -> list[Entity]:
    new: list[Entity] = []
    for kind, sensors, binaries in (
        (KIND_CHARGE_POINT, CHARGE_POINT_SENSORS, CHARGE_POINT_BINARY),
        (KIND_VEHICLE, VEHICLE_SENSORS, VEHICLE_BINARY),
    ):
        for item_id, item in _items(coordinator, kind).items():
            for desc in binaries if binary else sensors:
                key = f"{kind}:{item_id}:{desc.key}"
                if key in known:
                    continue
                if not binary and desc.only_if_present and desc.value_fn(item) is None:
                    continue  # z. B. SoC: erst anlegen, wenn das EMS einen liefert
                known.add(key)
                cls = EMSChargeBinarySensor if binary else EMSChargeSensor
                new.append(cls(coordinator, entry, kind, item_id, desc))
    return new


def setup_charge_entities(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                          async_add_entities: AddEntitiesCallback, binary: bool) -> None:
    """Ladeentitäten anlegen und neue Ladepunkte/Fahrzeuge zur Laufzeit nachziehen."""
    known: set[str] = set()
    initial = _build(coordinator, entry, binary, known)
    if not binary and (coordinator.data.summary_supported or coordinator.data.state is not None):
        initial.append(EMSPriceSensor(coordinator, entry))
    async_add_entities(initial)

    @callback
    def _add_new() -> None:
        new = _build(coordinator, entry, binary, known)
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(_add_new))
