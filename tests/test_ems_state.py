"""Ab 0.4: alles aus /api/v1/integration/state, Vorgaben nur über die EMS-API,
Migration aus 0.3 ohne stilles Löschen."""
from __future__ import annotations

import copy
from datetime import timedelta
import json

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ems_core.const import CONF_DEVICE_VALUES, CONF_INCLUDE_DEVICES, DEFAULT_SCAN_INTERVAL, DOMAIN
from tests.state_fixture import STATE, state
from tests.test_charging import HOST, _by_uid, _mock_ems, _setup


def _calls(aioclient_mock, method: str, path: str) -> list:
    return [c for c in aioclient_mock.mock_calls if c[0] == method and str(c[1]).endswith(path)]


async def test_energy_flow_and_meters_for_energy_dashboard(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)

    pv = hass.states.get(uids["energyflow_pv_production_w"])
    assert float(pv.state) == 1200.0 and pv.attributes["unit_of_measurement"] == "W"
    # kein Akku im EMS -> kein Akku-Sensor, statt dauerhaft 0
    assert "energyflow_battery_power_w" not in uids and "energy_battery_charge_kwh" not in uids

    total = hass.states.get(uids["energy_pv_kwh"])
    assert float(total.state) == 40.5
    assert total.attributes["state_class"] == "total_increasing" and total.attributes["device_class"] == "energy"
    assert total.attributes["since"] == "2026-11-30T10:00:00Z"
    assert float(hass.states.get(uids["energy_grid_import_kwh"]).state) == 250.25
    assert float(hass.states.get(uids["meter_grid_import_kwh"]).state) == 12345.6
    assert "meter_grid_export_kwh" not in uids

    price = hass.states.get(uids["hub_price"])
    assert float(price.state) == 0.245 and price.attributes["source"] == "Tibber"
    assert price.attributes["min_24h"] == 0.18 and len(price.attributes["slots"]) == 1
    assert hass.states.get(uids["hub_cheapest_start"]).state == "2026-12-06T02:00:00+00:00"
    assert hass.states.get(uids["loadmgmt_signal_state"]).state == "inactive"
    assert hass.states.get(uids["loadmgmt_active"]).state == "off"
    assert float(hass.states.get(uids["hub_grid_free_w"]).state) == 4800.0


async def test_total_holds_highest_value_on_ems_correction(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    entity_id = _by_uid(hass, entry)["energy_loadpoint_kwh"]
    assert float(hass.states.get(entity_id).state) == 120.0

    # EMS korrigiert nach unten ("Laden verwerfen") -> kein Zählerwechsel für HA
    corrected = state()
    corrected["energy"]["totals"]["loadpoint_kwh"] = 118.0
    _mock_ems(aioclient_mock, state=corrected)
    async_fire_time_changed(hass, dt_util.utcnow() + DEFAULT_SCAN_INTERVAL + timedelta(seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    st = hass.states.get(entity_id)
    assert float(st.state) == 120.0 and st.attributes["ems_value"] == 118.0

    # neuer Aufzeichnungsbeginn = echter Neustart des Zählers
    restarted = state()
    restarted["energy"]["totals"].update(since="2026-12-05T00:00:00Z", loadpoint_kwh=1.0)
    _mock_ems(aioclient_mock, state=restarted)
    async_fire_time_changed(hass, dt_util.utcnow() + 2 * DEFAULT_SCAN_INTERVAL + timedelta(seconds=2))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get(entity_id).state) == 1.0


async def test_charge_status_explains_why(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)
    st = hass.states.get(uids["cp_wb1_charge_status"])
    assert st.state == "Lädt · Nur PV: Überschuss erreicht die Schwelle · Durch Hausanschluss-Limit begrenzt"
    assert st.attributes["limited_by"] == "grid_limit" and st.attributes["origin_grid_w"] == 1200.0
    # gleiches HA-Gerät wie die Ladeauswertung
    reg = er.async_get(hass)
    assert reg.async_get(uids["cp_wb1_charge_status"]).device_id == reg.async_get(uids["cp_wb1_energy_total"]).device_id


async def test_heat_pump_sensors(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)
    assert float(hass.states.get(uids["heat_wp1_power"]).state) == 850.0
    assert float(hass.states.get(uids["heat_wp1_cop"]).state) == 4.0
    pc = hass.states.get(uids["heat_wp1_price_control"])
    assert pc.state == "läuft verstärkt (SG-Ready 3)" and pc.attributes["reason"] == "günstige Stunde"
    assert "heat_wp1_work_factor_7d" not in uids  # Anlage liefert keinen Wert -> kein Sensor
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "wp1")})
    assert device.name == "Vitocal" and device.model == "Wärmepumpe"


async def test_setpoints_go_through_ems_api(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    aioclient_mock.patch(f"{HOST}/api/v1/charging/points/wb1", json={})
    aioclient_mock.put(f"{HOST}/api/v1/charging/plan-priority", json={})
    aioclient_mock.patch(f"{HOST}/api/v1/price-control/rules/bat1", json={})
    aioclient_mock.put(f"{HOST}/api/v1/departures/d1", json={})
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)

    mode = hass.states.get(uids["cp_wb1_charge_mode"])
    assert mode.state == "Nur PV" and "Sofort" in mode.attributes["options"]
    # ohne passenden Anbieter nicht wählbar, Anbieter nur als Zusatz
    assert "Stromanbieter steuert" not in mode.attributes["options"]
    assert "Günstig laden (Tibber)" in mode.attributes["options"] and mode.attributes["mode_id"] == "pv"
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": uids["cp_wb1_charge_mode"], "option": "Sofort"}, blocking=True)
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": uids["cp_wb1_charge_priority"], "value": 3}, blocking=True)
    await hass.services.async_call("time", "set_value",
                                   {"entity_id": uids["cp_wb1_cheap_ready_by"], "time": "06:30:00"}, blocking=True)
    patches = [c[2] for c in _calls(aioclient_mock, "PATCH", "/charging/points/wb1")]
    assert patches == [{"mode": "immediate"}, {"priority": 3}, {"cheap_ready_by": "06:30"}]

    await hass.services.async_call("switch", "turn_on", {"entity_id": uids["hub_plan_priority"]}, blocking=True)
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": uids["hub_plan_priority_scope"], "option": "Immer"}, blocking=True)
    assert [c[2] for c in _calls(aioclient_mock, "PUT", "/charging/plan-priority")] == [
        {"enabled": True}, {"scope": "always"}]

    notladung = hass.states.get(uids["rule_bat1"])
    assert notladung.state == "off" and notladung.attributes["once"] is True
    await hass.services.async_call("switch", "turn_on", {"entity_id": uids["rule_bat1"]}, blocking=True)
    assert _calls(aioclient_mock, "PATCH", "/price-control/rules/bat1")[0][2] == {"enabled": True}

    soc = hass.states.get(uids["veh_elroq_departure_target_soc"])
    assert float(soc.state) == 80.0
    assert hass.states.get(uids["veh_buzz_departure_target_soc"]).state == "unavailable"  # keine Abfahrt
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": uids["veh_elroq_departure_target_soc"], "value": 90}, blocking=True)
    body = _calls(aioclient_mock, "PUT", "/departures/d1")[0][2]
    assert body["target_soc"] == 90.0 and body["weekdays"] == [0, 1, 2, 3, 4] and body["time"] == "07:00"


async def test_ems_rejection_is_shown_with_reason(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    aioclient_mock.patch(f"{HOST}/api/v1/charging/points/wb1", status=422,
                         json={"detail": "Für diesen Modus muss ein Octopus-Gerät zugeordnet sein"})
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)
    with pytest.raises(HomeAssistantError, match="Octopus-Gerät"):
        await hass.services.async_call("select", "select_option",
                                       {"entity_id": uids["cp_wb1_charge_mode"], "option": "Sofort"}, blocking=True)


async def test_read_only_user_gets_no_setpoints(hass: HomeAssistant, aioclient_mock):
    ro = state(permissions={"role": "user", "can_control": False, "reason": "Admin nötig"})
    _mock_ems(aioclient_mock, state=ro)
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)
    assert "cp_wb1_charge_status" in uids
    assert not any(u.endswith(("_charge_mode", "_charge_priority", "_cheap_ready_by")) for u in uids)
    assert "hub_plan_priority" not in uids and "rule_bat1" not in uids
    # Abfahrten darf im EMS jeder Nutzer
    assert "veh_elroq_departure_target_soc" in uids


async def test_set_departure_action(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    aioclient_mock.post(f"{HOST}/api/v1/departures", json={})
    await _setup(hass)
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "vehicle_elroq")})
    await hass.services.async_call(DOMAIN, "set_departure", {
        "device_id": device.id, "departure": "2026-12-08 07:30:00", "target_soc": 90}, blocking=True)
    body = _calls(aioclient_mock, "POST", "/api/v1/departures")[0][2]
    assert body["vehicle_id"] == "elroq" and body["kind"] == "once" and body["target_soc"] == 90.0
    assert body["at"].startswith("2026-12-08T07:30:00")

    hub = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, next(iter(
        e.entry_id for e in hass.config_entries.async_entries(DOMAIN))))})
    with pytest.raises(Exception, match="Fahrzeug"):
        await hass.services.async_call(DOMAIN, "set_departure", {
            "device_id": hub.id, "departure": "2026-12-08 07:30:00"}, blocking=True)


# --- Migration aus 0.3 -----------------------------------------------------------


async def _legacy_entities(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    reg = er.async_get(hass)
    for uid, platform in (("pv_value", "sensor"), ("pv_online", "binary_sensor"), ("bat_time", "sensor"),
                          ("energyflow_pv_production_w", "sensor"), ("loadmgmt_active", "binary_sensor"),
                          ("energyflow_consumer_w", "sensor")):
        reg.async_get_or_create(platform, DOMAIN, f"{entry.entry_id}_{uid}", config_entry=entry)


async def test_migration_from_03_keeps_ids_and_asks_before_removing(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = MockConfigEntry(domain=DOMAIN, data={"host": HOST, "username": "ha", "password": "pw"},
                            options={CONF_INCLUDE_DEVICES: False}, unique_id=HOST, version=1)
    entry.add_to_hass(hass)
    await _legacy_entities(hass, entry)
    flow_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_energyflow_pv_production_w")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 2 and entry.options == {CONF_DEVICE_VALUES: False}
    # Energiefluss/§14a: gleiche Entity-ID, jetzt mit Wert
    assert float(hass.states.get(flow_id).state) == 1200.0
    # früher angelegt, EMS liefert gerade nichts -> weiter da, Wert unbekannt
    consumer = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_energyflow_consumer_w")
    assert hass.states.get(consumer).state == "unknown"

    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"obsolete_entities_{entry.entry_id}")
    assert issue is not None and issue.translation_placeholders["count"] == "3" and issue.is_fixable
    uids = _by_uid(hass, entry)
    assert "pv_value" in uids  # nichts still gelöscht

    # Bestätigen im Reparatur-Dialog entfernt genau die alten Geräte-Entities
    from custom_components.ems_core.repairs import async_create_fix_flow

    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass = hass
    result = await flow.async_step_init()
    assert result["type"] == "form" and result["description_placeholders"]["count"] == "3"
    result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"
    uids = _by_uid(hass, entry)
    assert not {"pv_value", "pv_online", "bat_time"} & set(uids)
    assert "energyflow_pv_production_w" in uids and "loadmgmt_active" in uids


async def test_migration_with_old_option_on_keeps_device_values(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = MockConfigEntry(domain=DOMAIN, data={"host": HOST, "username": "ha", "password": "pw"},
                            options={CONF_INCLUDE_DEVICES: True}, unique_id=HOST, version=1)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.options == {CONF_DEVICE_VALUES: True}
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"obsolete_entities_{entry.entry_id}") is None
    assert "pv_value" in _by_uid(hass, entry)


def test_translations_cover_all_keys():
    base = "custom_components/ems_core/"
    en = json.load(open(base + "strings.json"))
    for lang in ("en", "de"):
        tr = json.load(open(f"{base}translations/{lang}.json"))
        for platform, keys in en["entity"].items():
            assert set(keys) <= set(tr["entity"][platform]), (lang, platform)
        assert "set_departure" in tr["services"] and "obsolete_entities" in tr["issues"]
    _ = copy  # noqa: F841


async def test_14a_test_switch_goes_through_ems(hass: HomeAssistant, aioclient_mock):
    grid = {"active": False, "signal_state": "inactive", "limit_w": None, "available_w": None, "budget_w": None,
            "baseline_reserve_w": 600.0, "below_minimum": False, "source_type": "shelly",
            "source_label": "Kontakt am Shelly-Eingang", "test_active": False, "test": None}
    _mock_ems(aioclient_mock, state=state(grid_14a=grid))
    aioclient_mock.post(f"{HOST}/api/v1/grid14a/test", json={})
    aioclient_mock.delete(f"{HOST}/api/v1/grid14a/test", json={})
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)
    sw = hass.states.get(uids["loadmgmt_test"])
    assert sw.state == "off"
    assert hass.states.get(uids["loadmgmt_signal_state"]).attributes["source"] == "Kontakt am Shelly-Eingang"
    await hass.services.async_call("switch", "turn_on", {"entity_id": uids["loadmgmt_test"]}, blocking=True)
    assert _calls(aioclient_mock, "POST", "/grid14a/test")[0][2] == {"mode": "manual", "minutes": 30}
    await hass.services.async_call("switch", "turn_off", {"entity_id": uids["loadmgmt_test"]}, blocking=True)
    assert _calls(aioclient_mock, "DELETE", "/grid14a/test")


async def test_no_14a_test_switch_on_old_ems(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    assert "loadmgmt_test" not in _by_uid(hass, entry)


async def test_pause_switch_per_charge_point(hass: HomeAssistant, aioclient_mock):
    data = state()
    data["charging"]["points"][0]["paused"] = None
    data["permissions"] = {"role": "user", "can_control": False, "reason": "kein Admin"}
    _mock_ems(aioclient_mock, state=data)
    aioclient_mock.post(f"{HOST}/api/v1/charging/points/wb1/pause", json={})
    aioclient_mock.post(f"{HOST}/api/v1/charging/points/wb1/resume", json={})
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)
    key = next(k for k in uids if k.endswith("wb1_charge_paused"))  # auch ohne Admin-Zugang
    assert hass.states.get(uids[key]).state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": uids[key]}, blocking=True)
    assert _calls(aioclient_mock, "POST", "/charging/points/wb1/pause")[0][2] == {"until": "unplug"}
    await hass.services.async_call("switch", "turn_off", {"entity_id": uids[key]}, blocking=True)
    assert _calls(aioclient_mock, "POST", "/charging/points/wb1/resume")


async def test_no_pause_switch_on_old_ems(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)  # Ladepunkt ohne Feld "paused"
    entry = await _setup(hass)
    assert not any(k.endswith("charge_paused") for k in _by_uid(hass, entry))
