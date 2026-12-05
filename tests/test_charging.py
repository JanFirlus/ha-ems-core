"""Ladepunkte/Fahrzeuge aus /api/v1/vehicles/summary + Option Rohwerte je Gerät."""
from __future__ import annotations

import copy
from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.ems_core.const import CONF_DEVICE_VALUES, DEFAULT_SCAN_INTERVAL, DOMAIN
from tests.state_fixture import STATE

HOST = "http://ems.local:8090"

SUMMARY = {
    "currency": "EUR",
    "price_ct_kwh": 28.5,
    "feedin_ct_kwh": 8.0,
    "charge_points": [
        {
            "id": "wb1", "name": "Garage", "online": True, "vehicle_connected": True, "charging": True,
            "power_w": 11000.0, "vehicle_id": "elroq", "vehicle_name": "Elroq",
            "energy_total_kwh": 35.0, "cost_total_eur": 10.0, "sessions": 4,
            "grid_total_kwh": 25.0, "pv_total_kwh": 10.0,
            "last_session": {"id": "c", "wallbox_id": "wb1", "wallbox_name": "Garage", "vehicle_id": "buzz",
                             "vehicle_name": "ID. Buzz", "started_at": "2026-12-01T10:00:00+00:00",
                             "ended_at": "2026-12-01T12:00:00+00:00", "energy_kwh": 10.0, "cost_eur": 2.5,
                             "grid_kwh": 7.0, "pv_kwh": 3.0, "cost_estimated": False},
            "current_session": {"id": "live", "wallbox_id": "wb1", "wallbox_name": "Garage",
                                "vehicle_id": "elroq", "vehicle_name": "Elroq",
                                "started_at": "2026-12-01T18:00:00+00:00", "ended_at": None,
                                "energy_kwh": 4.0, "cost_eur": 1.2, "cost_estimated": False},
        }
    ],
    "vehicles": [
        {"id": "elroq", "name": "Elroq", "enabled": True, "soc_percent": 62.0, "charge_point_id": "wb1",
         "charge_point_name": "Garage", "charging": True, "power_w": 11000.0, "energy_total_kwh": 4.0,
         "cost_total_eur": 1.2, "sessions": 1, "last_session": None, "current_session": None},
        {"id": "buzz", "name": "ID. Buzz", "enabled": True, "soc_percent": None, "charge_point_id": None,
         "charge_point_name": None, "charging": False, "power_w": None, "energy_total_kwh": 30.0,
         "cost_total_eur": 8.5, "sessions": 2, "last_session": None, "current_session": None},
    ],
    "unassigned": {"energy_total_kwh": 1.0, "cost_total_eur": 0.3, "sessions": 1},
}


def _mock_ems(aioclient_mock: AiohttpClientMocker, summary=SUMMARY, summary_status=200, state=None,
              state_status=404) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{HOST}/api/v1/auth/login", json={"access_token": "t"})
    aioclient_mock.get(f"{HOST}/api/v1/vehicles/summary", json=summary, status=summary_status)
    aioclient_mock.get(f"{HOST}/api/v1/integration/state", json=state or {},
                       status=200 if state is not None else state_status)
    aioclient_mock.get(f"{HOST}/api/v1/devices", json=[
        {"id": "wb1", "name": "Garage", "category": "wallbox", "vendor": "goe"},
        {"id": "pv", "name": "PV", "category": "pv", "vendor": "shelly"},
    ])
    aioclient_mock.get(f"{HOST}/api/v1/status", json=[
        {"id": "wb1", "online": True, "detail": {"power_w": 11000}},
        {"id": "pv", "online": True, "detail": {"power_w": 1200}},
    ])
    aioclient_mock.get(f"{HOST}/api/v1/energyflow/status", json={"pv_production_w": 1200})
    aioclient_mock.get(f"{HOST}/api/v1/loadmanagement/status", json={"active": False, "limit_w": 4200})


async def _setup(hass: HomeAssistant, options: dict | None = None, version: int = 2) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={"host": HOST, "username": "ha", "password": "pw"},
                            options=options or {}, unique_id=HOST, version=version)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _by_uid(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    reg = er.async_get(hass)
    return {e.unique_id.removeprefix(f"{entry.entry_id}_"): e.entity_id
            for e in er.async_entries_for_config_entry(reg, entry.entry_id)}


async def test_charge_points_and_vehicles_with_old_ems(hass: HomeAssistant, aioclient_mock):
    """EMS ohne /integration/state: Ladeauswertung läuft weiter wie bis 0.3."""
    _mock_ems(aioclient_mock)
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    uids = _by_uid(hass, entry)

    # keine Rohwerte je Gerät, ohne Momentaufnahme auch kein Energiefluss
    assert not any(u.startswith(("pv_", "wb1_", "energyflow_", "loadmgmt_")) for u in uids)
    assert not any("/api/v1/devices" in str(req[1]) for req in aioclient_mock.mock_calls)

    total = hass.states.get(uids["cp_wb1_energy_total"])
    assert float(total.state) == 35.0
    assert total.attributes["state_class"] == "total_increasing"
    assert total.attributes["device_class"] == "energy"
    assert total.attributes["unit_of_measurement"] == "kWh"

    cost = hass.states.get(uids["cp_wb1_cost_total"])
    assert float(cost.state) == 10.0 and cost.attributes["unit_of_measurement"] == "EUR"
    assert cost.attributes["state_class"] == "total"

    pv = hass.states.get(uids["cp_wb1_pv_energy_total"])
    assert float(pv.state) == 10.0 and pv.attributes["state_class"] == "total_increasing"
    assert float(hass.states.get(uids["cp_wb1_grid_energy_total"]).state) == 25.0
    assert hass.states.get(uids["cp_wb1_vehicle"]).state == "Elroq"
    assert float(hass.states.get(uids["cp_wb1_power"]).state) == 11000.0
    assert hass.states.get(uids["cp_wb1_charging"]).state == "on"
    assert hass.states.get(uids["cp_wb1_plugged"]).state == "on"
    assert float(hass.states.get(uids["cp_wb1_session_energy"]).state) == 4.0
    last = hass.states.get(uids["cp_wb1_last_session_cost"])
    assert float(last.state) == 2.5 and last.attributes["vehicle"] == "ID. Buzz"
    assert last.attributes["pv_kwh"] == 3.0

    assert float(hass.states.get(uids["veh_buzz_energy_total"]).state) == 30.0
    assert float(hass.states.get(uids["veh_buzz_cost_total"]).state) == 8.5
    assert hass.states.get(uids["veh_elroq_charge_point"]).state == "Garage"
    assert hass.states.get(uids["veh_elroq_charging"]).state == "on"
    assert float(hass.states.get(uids["veh_elroq_soc"]).state) == 62.0
    assert "veh_buzz_soc" not in uids  # ohne Octopus-SoC kein leerer Sensor

    price = hass.states.get(uids["hub_price"])
    assert float(price.state) == 0.285 and price.attributes["unit_of_measurement"] == "EUR/kWh"
    assert price.attributes["feedin_per_kwh"] == 0.08


async def test_new_vehicle_appears_without_reload(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock)
    entry = await _setup(hass)
    summary = copy.deepcopy(SUMMARY)
    summary["vehicles"].append({"id": "leih", "name": "Leihwagen", "energy_total_kwh": 0.0,
                                "cost_total_eur": 0.0, "sessions": 0})
    _mock_ems(aioclient_mock, summary)
    async_fire_time_changed(hass, dt_util.utcnow() + DEFAULT_SCAN_INTERVAL + timedelta(seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "veh_leih_energy_total" in _by_uid(hass, entry)


async def test_option_device_values_keeps_old_device_entities(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass, {CONF_DEVICE_VALUES: True})
    uids = _by_uid(hass, entry)
    assert "pv_value" in uids and "pv_online" in uids and "cp_wb1_energy_total" in uids
    reg = er.async_get(hass).async_get(uids["pv_value"])
    assert reg.entity_category == er.EntityCategory.DIAGNOSTIC


async def test_options_flow_toggles_and_reloads(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    assert "pv_value" not in _by_uid(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_DEVICE_VALUES: True})
    await hass.async_block_till_done()
    assert entry.options[CONF_DEVICE_VALUES] is True
    assert "pv_value" in _by_uid(hass, entry)


async def test_old_ems_without_summary_and_state(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, summary_status=404)
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY  # klare Meldung statt leerer Integration


async def test_state_without_summary_still_loads(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, summary_status=404, state=STATE)
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert "energyflow_pv_production_w" in _by_uid(hass, entry)
