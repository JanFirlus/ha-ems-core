"""Wärmepumpen/Heizstäbe und Preissteuerung aus dem EMS.

Je Wärmepumpe (Rolle heatpump_power/water_heater_power im EMS) ein HA-Gerät
mit Leistung, Wärmeleistung, Arbeitszahl, Energie heute und dem Zustand der
Preissteuerung (z. B. "läuft verstärkt (SG-Ready 3)") samt Begründung.

Vorgabe: je Regel unter "Günstige Zeiten" ein Schalter an/aus
(PATCH /price-control/rules/{id}, nur Admin) - z. B. die Notladung des
Speichers. Wann und wie geschaltet wird, entscheidet das EMS.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import UID_HEAT, UID_RULE
from .coordinator import EMSCoreCoordinator
from .entity import ems_device_info, send_to_ems

MODEL_LABELS = {"heatpump_power": "Wärmepumpe", "water_heater_power": "Heizstab / Warmwasser"}


@dataclass(frozen=True, kw_only=True)
class EMSHeatSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None
    # nur anlegen, wenn die Anlage den Wert liefert (Arbeitszahl braucht Wärmemengen)
    only_if_present: bool = False


HEAT_SENSORS: tuple[EMSHeatSensorDescription, ...] = (
    EMSHeatSensorDescription(
        key="power", translation_key="heat_power", device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT, native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=0, value_fn=lambda h: h.get("power_w"),
        attrs_fn=lambda h: {"operating_mode": h.get("operating_mode"),
                            "compressor_active": h.get("compressor_active"),
                            "defrosting": h.get("defrosting"), "error": h.get("error")}),
    EMSHeatSensorDescription(
        key="thermal_power", translation_key="thermal_power", device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT, native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=0, only_if_present=True, value_fn=lambda h: h.get("thermal_w")),
    EMSHeatSensorDescription(
        key="cop", translation_key="cop", state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2, icon="mdi:heat-pump", only_if_present=True,
        value_fn=lambda h: h.get("cop")),
    EMSHeatSensorDescription(
        key="work_factor_today", translation_key="work_factor_today", suggested_display_precision=2,
        icon="mdi:heat-pump-outline", only_if_present=True, value_fn=lambda h: h.get("work_factor_today")),
    EMSHeatSensorDescription(
        key="work_factor_7d", translation_key="work_factor_7d", suggested_display_precision=2,
        icon="mdi:heat-pump-outline", only_if_present=True, value_fn=lambda h: h.get("work_factor_7d")),
    EMSHeatSensorDescription(
        key="energy_today", translation_key="heat_energy_today", device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING, native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2, only_if_present=True, value_fn=lambda h: h.get("energy_today_kwh")),
    EMSHeatSensorDescription(
        key="demand", translation_key="heat_demand", icon="mdi:home-thermometer",
        only_if_present=True, value_fn=lambda h: h.get("demand")),
    EMSHeatSensorDescription(
        key="price_control", translation_key="heat_price_control", icon="mdi:cash-clock",
        only_if_present=True, value_fn=lambda h: (h.get("price_control") or {}).get("state_label"),
        attrs_fn=lambda h: {"reason": (h.get("price_control") or {}).get("reason"),
                            "state": (h.get("price_control") or {}).get("state"),
                            "method": (h.get("price_control") or {}).get("method"),
                            "enabled": (h.get("price_control") or {}).get("enabled")}),
)


class EMSHeatSensor(CoordinatorEntity[EMSCoreCoordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: EMSHeatSensorDescription

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, device_id: str,
                 description: EMSHeatSensorDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._device_id = device_id
        self._attr_unique_id = f"{entry.entry_id}_{UID_HEAT}_{device_id}_{description.key}"
        hp = coordinator.data.heatpump(device_id) or {}
        self._attr_device_info = ems_device_info(entry, device_id, hp.get("name"),
                                                 MODEL_LABELS.get(hp.get("role"), hp.get("vendor")))

    @property
    def _hp(self) -> dict[str, Any] | None:
        return self.coordinator.data.heatpump(self._device_id)

    @property
    def available(self) -> bool:
        return super().available and self._hp is not None

    @property
    def native_value(self) -> Any:
        hp = self._hp
        return self.entity_description.value_fn(hp) if hp else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        hp = self._hp
        fn = self.entity_description.attrs_fn
        return fn(hp) if hp and fn else None


class EMSPriceRuleSwitch(CoordinatorEntity[EMSCoreCoordinator], SwitchEntity):
    """Regel unter "Günstige Zeiten" ein/aus. Bei Speichern heißt sie Notladung."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, device_id: str) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        rule = coordinator.data.price_rule(device_id) or {}
        battery = rule.get("method") == "battery_charge"
        self._attr_translation_key = "emergency_charge" if battery else "price_control_rule"
        self._attr_icon = "mdi:battery-charging-high" if battery else "mdi:cash-clock"
        self._attr_unique_id = f"{entry.entry_id}_{UID_RULE}_{device_id}"
        hp = coordinator.data.heatpump(device_id) or {}
        self._attr_device_info = ems_device_info(entry, device_id, rule.get("name"),
                                                 MODEL_LABELS.get(hp.get("role")) or ("Speicher" if battery else None))

    @property
    def _rule(self) -> dict[str, Any] | None:
        return self.coordinator.data.price_rule(self._device_id)

    @property
    def available(self) -> bool:
        return super().available and self._rule is not None

    @property
    def is_on(self) -> bool | None:
        rule = self._rule
        return rule.get("enabled") if rule else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        rule = self._rule
        if not rule:
            return None
        return {"method": rule.get("method_label"), "state": rule.get("state_label"),
                "reason": rule.get("reason"), "active": rule.get("active"), "error": rule.get("error"),
                "target_soc": rule.get("target_soc"), "once": rule.get("once"),
                "windows": rule.get("windows")}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.set_price_rule_enabled(self._device_id, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.set_price_rule_enabled(self._device_id, False))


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


def setup_heat_sensors(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                       async_add_entities: AddEntitiesCallback) -> None:
    def build(known: set[str]) -> list[Entity]:
        new: list[Entity] = []
        for hp in coordinator.data.section("heatpumps") or []:
            for desc in HEAT_SENSORS:
                key = f"{hp['device_id']}:{desc.key}"
                if key in known or (desc.only_if_present and desc.value_fn(hp) is None):
                    continue
                known.add(key)
                new.append(EMSHeatSensor(coordinator, entry, hp["device_id"], desc))
        return new

    _setup(coordinator, entry, async_add_entities, build)


def setup_rule_switches(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                        async_add_entities: AddEntitiesCallback) -> None:
    def build(known: set[str]) -> list[Entity]:
        if not coordinator.data.can_control:
            return []
        new: list[Entity] = []
        for rule in coordinator.data.section("price_rules") or []:
            if rule["device_id"] not in known:
                known.add(rule["device_id"])
                new.append(EMSPriceRuleSwitch(coordinator, entry, rule["device_id"]))
        return new

    _setup(coordinator, entry, async_add_entities, build)
