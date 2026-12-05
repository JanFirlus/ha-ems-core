"""Entities unter dem "EMS Core"-Hub: Energiefluss, Zählerstände, Strompreis,
§14a und Ladeplanung - alles aus /api/v1/integration/state.

Nur lesend, bis auf die Vorgaben "Vorrang nach Ladeziel" (Schalter + Umfang),
die über das EMS gesetzt werden (PUT /charging/plan-priority, nur Admin).

unique_ids des Energieflusses und von §14a sind dieselben wie bis 0.3 mit der
Option "Alle EMS-Geräte melden" - Verlauf und Entity-IDs bleiben erhalten.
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
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import UID_ENERGY, UID_ENERGYFLOW, UID_HUB, UID_LOADMGMT, UID_METER
from .coordinator import EMSCoreCoordinator, EMSCoreData
from .entity import EMSHubEntity, send_to_ems


@dataclass(frozen=True, kw_only=True)
class EMSHubSensorDescription(SensorEntityDescription):
    value_fn: Callable[[EMSCoreData], Any]
    attrs_fn: Callable[[EMSCoreData], dict[str, Any] | None] | None = None
    # anlegen, sobald das EMS einen Wert liefert (kein Akku = kein Akku-Sensor)
    exists_fn: Callable[[EMSCoreData], bool] | None = None
    uid: str = ""


def _power(field: str, key: str, **kw: Any) -> EMSHubSensorDescription:
    return EMSHubSensorDescription(
        key=key, translation_key=key, uid=f"{UID_ENERGYFLOW}_{field}",
        device_class=SensorDeviceClass.POWER, state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT, suggested_display_precision=0,
        value_fn=lambda d: d.section("energy", "power", field),
        exists_fn=lambda d: d.section("energy", "power", field) is not None, **kw)


POWER_SENSORS: tuple[EMSHubSensorDescription, ...] = (
    _power("pv_production_w", "pv_power"),
    _power("grid_import_w", "grid_import_power"),
    _power("grid_export_w", "grid_export_power"),
    _power("house_consumption_w", "house_power"),
    _power("consumer_w", "consumer_power"),
    _power("battery_power_w", "battery_power"),
    EMSHubSensorDescription(
        key="battery_soc", translation_key="battery_soc", uid=f"{UID_ENERGYFLOW}_battery_soc_percent",
        device_class=SensorDeviceClass.BATTERY, state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE, suggested_display_precision=0,
        value_fn=lambda d: d.section("energy", "power", "battery_soc_percent"),
        exists_fn=lambda d: d.section("energy", "power", "battery_soc_percent") is not None),
)

# Zählerstände aus der EMS-Aufzeichnung (kWh seit Aufzeichnungsbeginn)
TOTAL_FIELDS = (
    ("pv_kwh", "pv_energy"),
    ("grid_import_kwh", "grid_import_energy"),
    ("grid_export_kwh", "grid_export_energy"),
    ("battery_charge_kwh", "battery_charge_energy"),
    ("battery_discharge_kwh", "battery_discharge_energy"),
    ("consumption_kwh", "consumption_energy"),
    ("loadpoint_kwh", "loadpoint_energy"),
)
# echte Zählerstände des Netzzählers (Rolle grid_import_energy/grid_export_energy im EMS)
METER_FIELDS = (("grid_import_kwh", "grid_import_meter"), ("grid_export_kwh", "grid_export_meter"))


def _ct_to_eur(value: Any) -> float | None:
    return None if not isinstance(value, (int, float)) else round(value / 100, 5)


def _price_attrs(d: EMSCoreData) -> dict[str, Any]:
    price = d.section("price") or {}
    return {
        "source": price.get("source_label"),
        "dynamic": price.get("dynamic"),
        "min_24h": _ct_to_eur(price.get("min_24h_ct_kwh")),
        "max_24h": _ct_to_eur(price.get("max_24h_ct_kwh")),
        "avg_24h": _ct_to_eur(price.get("avg_24h_ct_kwh")),
        "known_until": price.get("known_until"),
        "feedin_per_kwh": _ct_to_eur(d.feedin_ct_kwh),
        # Verlauf für Diagramme (z. B. ApexCharts), nicht im Recorder gespeichert
        "slots": [{"start": s.get("start"), "end": s.get("end"), "price": _ct_to_eur(s.get("price_ct_kwh"))}
                  for s in price.get("slots") or []],
    }


def _ts(value: Any):
    return dt_util.parse_datetime(value) if isinstance(value, str) else None


OTHER_SENSORS: tuple[EMSHubSensorDescription, ...] = (
    EMSHubSensorDescription(
        key="cheapest_start", translation_key="cheapest_start", uid=f"{UID_HUB}_cheapest_start",
        device_class=SensorDeviceClass.TIMESTAMP, icon="mdi:clock-star-four-points",
        value_fn=lambda d: _ts(d.section("price", "cheapest", "start")),
        attrs_fn=lambda d: {"end": d.section("price", "cheapest", "end"),
                            "price": _ct_to_eur(d.section("price", "cheapest", "price_ct_kwh"))},
        exists_fn=lambda d: d.section("price") is not None),
    EMSHubSensorDescription(
        key="limit_14a", translation_key="limit_14a", uid=f"{UID_LOADMGMT}_limit_w",
        device_class=SensorDeviceClass.POWER, state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT, suggested_display_precision=0,
        value_fn=lambda d: d.section("grid_14a", "limit_w")),
    EMSHubSensorDescription(
        key="available_14a", translation_key="available_14a", uid=f"{UID_LOADMGMT}_available_w",
        device_class=SensorDeviceClass.POWER, state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT, suggested_display_precision=0,
        value_fn=lambda d: d.section("grid_14a", "available_w")),
    EMSHubSensorDescription(
        key="reserve_14a", translation_key="reserve_14a", uid=f"{UID_LOADMGMT}_baseline_reserve_w",
        device_class=SensorDeviceClass.POWER, state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT, suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.section("grid_14a", "baseline_reserve_w")),
    EMSHubSensorDescription(
        key="signal_14a", translation_key="signal_14a", uid=f"{UID_LOADMGMT}_signal_state",
        device_class=SensorDeviceClass.ENUM, options=["inactive", "limited", "failsafe", "unknown"],
        icon="mdi:transmission-tower",
        value_fn=lambda d: d.section("grid_14a", "signal_state"),
        attrs_fn=lambda d: {"budget_w": d.section("grid_14a", "budget_w"),
                            "below_minimum": d.section("grid_14a", "below_minimum"),
                            "source": d.section("grid_14a", "source_label"),
                            "source_type": d.section("grid_14a", "source_type"),
                            "test_active": d.section("grid_14a", "test_active")}),
    EMSHubSensorDescription(
        key="grid_free", translation_key="grid_free", uid=f"{UID_HUB}_grid_free_w",
        device_class=SensorDeviceClass.POWER, state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT, suggested_display_precision=0,
        value_fn=lambda d: d.section("charging", "grid", "free_w"),
        attrs_fn=lambda d: {"limit_w": d.section("charging", "grid", "limit_w"),
                            "charging_budget_w": d.section("charging", "grid", "headroom_w"),
                            "limiting": d.section("charging", "grid", "limiting")},
        exists_fn=lambda d: bool(d.section("charging", "grid", "enabled"))),
)


class EMSHubSensor(EMSHubEntity, SensorEntity):
    entity_description: EMSHubSensorDescription
    _unrecorded_attributes = frozenset({"slots"})

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                 description: EMSHubSensorDescription) -> None:
        super().__init__(coordinator, entry, description.uid)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator.data) if fn else None


class EMSTotalSensor(EMSHubEntity, RestoreSensor):
    """kWh-Zähler fürs Energie-Dashboard (total_increasing).

    Das EMS kann Stände nachträglich korrigieren (z. B. "Laden verwerfen"). HA
    würde jeden Rückgang als Zählerwechsel werten und den ganzen Stand noch
    einmal zählen - deshalb hält dieser Sensor den höchsten Stand, bis das EMS
    ihn wieder übersteigt. Nur ein neuer Aufzeichnungsbeginn ("since") gilt als
    echter Neustart des Zählers."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry, field: str, key: str,
                 meter: bool = False) -> None:
        super().__init__(coordinator, entry, f"{UID_METER if meter else UID_ENERGY}_{field}")
        self._attr_translation_key = key
        self._field = field
        self._meter = meter
        self._held: float | None = None
        self._since: str | None = None

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_sensor_data()
        state = await self.async_get_last_state()
        if last is not None and isinstance(last.native_value, (int, float)):
            self._held = float(last.native_value)
            self._since = state.attributes.get("since") if state else None
        self._update_held()
        await super().async_added_to_hass()

    def _raw(self) -> tuple[float | None, str | None]:
        if self._meter:
            return self.coordinator.data.section("energy", "meters", self._field), None
        value = self.coordinator.data.section("energy", "totals", self._field)
        return value, self.coordinator.data.section("energy", "totals", "since")

    def _update_held(self) -> None:
        value, since = self._raw()
        if not isinstance(value, (int, float)):
            return
        restarted = bool(since and self._since and since != self._since)
        if self._held is None or value >= self._held or restarted:
            self._held = float(value)
        if since:
            self._since = since

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_held()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> float | None:
        value, _since = self._raw()
        if not isinstance(value, (int, float)) or self._held is None:
            return None  # EMS liefert gerade nichts: unbekannt statt alter Stand
        return round(self._held, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._meter:
            return {"source": "meter"}
        value, since = self._raw()
        attrs: dict[str, Any] = {"source": "ems_recorder", "since": since or self._since}
        if isinstance(value, (int, float)) and self._held is not None and value < self._held:
            attrs["ems_value"] = value  # EMS hat korrigiert, Sensor hält den höchsten Stand
        return attrs


@dataclass(frozen=True, kw_only=True)
class EMSHubBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[EMSCoreData], bool | None]
    attrs_fn: Callable[[EMSCoreData], dict[str, Any] | None] | None = None
    uid: str = ""


HUB_BINARY: tuple[EMSHubBinaryDescription, ...] = (
    EMSHubBinaryDescription(key="active_14a", translation_key="active_14a", uid=f"{UID_LOADMGMT}_active",
                            icon="mdi:transmission-tower-export",
                            value_fn=lambda d: d.section("grid_14a", "active"),
                            attrs_fn=lambda d: {"test": bool(d.section("grid_14a", "test_active")),
                                                "source": d.section("grid_14a", "source_label")}),
    EMSHubBinaryDescription(key="stale", translation_key="stale", uid=f"{UID_HUB}_stale",
                            device_class=BinarySensorDeviceClass.PROBLEM,
                            entity_category=EntityCategory.DIAGNOSTIC,
                            value_fn=lambda d: d.section("energy", "stale"),
                            attrs_fn=lambda d: {"sources": d.section("energy", "stale_sources") or []}),
)


class EMSHubBinarySensor(EMSHubEntity, BinarySensorEntity):
    entity_description: EMSHubBinaryDescription

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                 description: EMSHubBinaryDescription) -> None:
        super().__init__(coordinator, entry, description.uid)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator.data) if fn else None


# --- Vorgaben: Vorrang nach Ladeziel --------------------------------------------

SCOPE_OPTIONS = {"limited": "Nur bei Engpass", "always": "Immer"}


class EMSPlanPrioritySwitch(EMSHubEntity, SwitchEntity):
    _attr_translation_key = "plan_priority"
    _attr_icon = "mdi:sort-clock-ascending"

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, f"{UID_HUB}_plan_priority")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.section("charging", "plan_priority", "enabled")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.set_plan_priority(enabled=True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.set_plan_priority(enabled=False))


class EMSPlanPriorityScopeSelect(EMSHubEntity, SelectEntity):
    _attr_translation_key = "plan_priority_scope"
    _attr_options = list(SCOPE_OPTIONS.values())
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, f"{UID_HUB}_plan_priority_scope")

    @property
    def current_option(self) -> str | None:
        return SCOPE_OPTIONS.get(self.coordinator.data.section("charging", "plan_priority", "scope"))

    async def async_select_option(self, option: str) -> None:
        scope = next(k for k, v in SCOPE_OPTIONS.items() if v == option)
        await send_to_ems(self.coordinator, self.coordinator.client.set_plan_priority(scope=scope))


# --- §14a-Test (Simulation im EMS) ---------------------------------------------

TEST_14A_MINUTES = 30


class EMS14aTestSwitch(EMSHubEntity, SwitchEntity):
    """Startet im EMS eine Test-Begrenzung (Mindestleistung, 30 min). Das EMS
    entscheidet: der Test kann eine echte Begrenzung nur verschärfen, endet von
    selbst und steht überall als TEST. Kein Netzbetreiber-Signal."""

    _attr_translation_key = "test_14a"
    _attr_icon = "mdi:flask-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, f"{UID_LOADMGMT}_test")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.section("grid_14a", "test") is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        test = self.coordinator.data.section("grid_14a", "test") or {}
        return {"limit_w": test.get("limit_w"), "until": test.get("until"), "started_by": test.get("by"),
                "minutes": TEST_14A_MINUTES}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.start_14a_test(TEST_14A_MINUTES))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await send_to_ems(self.coordinator, self.coordinator.client.stop_14a_test())


# --- Aufbau ---------------------------------------------------------------------


def _hub_sensors(coordinator: EMSCoreCoordinator, entry: ConfigEntry, known: set[str],
                 registered: set[str]) -> list[Entity]:
    data = coordinator.data
    if data.state is None:
        return []
    new: list[Entity] = []
    for desc in (*POWER_SENSORS, *OTHER_SENSORS):
        if desc.uid in known:
            continue
        # schon einmal angelegt (z. B. bis 0.3) -> weiter bereitstellen, Wert ggf. unbekannt
        if desc.exists_fn and not desc.exists_fn(data) and desc.uid not in registered:
            continue
        known.add(desc.uid)
        new.append(EMSHubSensor(coordinator, entry, desc))
    for field, key in TOTAL_FIELDS:
        uid = f"{UID_ENERGY}_{field}"
        if uid not in known and data.section("energy", "totals", field) is not None:
            known.add(uid)
            new.append(EMSTotalSensor(coordinator, entry, field, key))
    for field, key in METER_FIELDS:
        uid = f"{UID_METER}_{field}"
        if uid not in known and data.section("energy", "meters", field) is not None:
            known.add(uid)
            new.append(EMSTotalSensor(coordinator, entry, field, key, meter=True))
    return new


def _dynamic(coordinator: EMSCoreCoordinator, entry: ConfigEntry, async_add_entities: AddEntitiesCallback,
             build: Callable[[set[str]], list[Entity]]) -> None:
    known: set[str] = set()
    async_add_entities(build(known))

    @callback
    def _add_new() -> None:
        new = build(known)
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(_add_new))


def setup_hub_sensors(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                      async_add_entities: AddEntitiesCallback) -> None:
    prefix = f"{entry.entry_id}_"
    registered = {r.unique_id.removeprefix(prefix)
                  for r in er.async_entries_for_config_entry(er.async_get(coordinator.hass), entry.entry_id)}
    _dynamic(coordinator, entry, async_add_entities,
             lambda known: _hub_sensors(coordinator, entry, known, registered))


def setup_hub_binary(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                     async_add_entities: AddEntitiesCallback) -> None:
    def build(known: set[str]) -> list[Entity]:
        if coordinator.data.state is None or known:
            return []
        known.add("hub")
        return [EMSHubBinarySensor(coordinator, entry, d) for d in HUB_BINARY]

    _dynamic(coordinator, entry, async_add_entities, build)


def setup_hub_controls(coordinator: EMSCoreCoordinator, entry: ConfigEntry,
                       async_add_entities: AddEntitiesCallback, platform: str) -> None:
    """Vorgaben nur, wenn der Zugang sie im EMS setzen darf (Admin)."""
    def build(known: set[str]) -> list[Entity]:
        data = coordinator.data
        if not data.can_control:
            return []
        new: list[Entity] = []
        if "plan_priority" not in known and data.section("charging", "plan_priority") is not None:
            known.add("plan_priority")
            new.append(EMSPlanPrioritySwitch(coordinator, entry) if platform == "switch"
                       else EMSPlanPriorityScopeSelect(coordinator, entry))
        # §14a-Test nur mit EMS, das die Quellenwahl kennt (grid_14a.test_active vorhanden)
        if (platform == "switch" and "test_14a" not in known
                and "test_active" in (data.section("grid_14a") or {})):
            known.add("test_14a")
            new.append(EMS14aTestSwitch(coordinator, entry))
        return new

    _dynamic(coordinator, entry, async_add_entities, build)
