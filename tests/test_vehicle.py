"""Fahrzeuge aus der Momentaufnahme: Status, Ladeplan, Live-Werte, Fahrzeugkarte."""
from __future__ import annotations

import datetime as dt

from homeassistant.core import HomeAssistant

from custom_components.ems_core.vehicle import plan_start, plan_text
from tests.state_fixture import STATE, state
from tests.test_charging import _by_uid, _mock_ems, _setup

NOW = dt.datetime(2026, 12, 6, 20, 0, tzinfo=dt.UTC)


async def test_vehicle_entities_with_plan_and_car_values(hass: HomeAssistant, aioclient_mock, freezer):
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("Europe/Berlin")
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)

    status = hass.states.get(uids["veh_elroq_vehicle_status"])
    assert status.state.startswith("Lädt · Nur PV") and status.attributes["charge_point"] == "Garage"
    plan = hass.states.get(uids["veh_elroq_charge_plan"])
    assert plan.state == "Abfahrt: wartet, 80 % bis morgen 07:00, Start morgen 02:00"
    assert plan.attributes["source"] == "departure" and plan.attributes["windows"][0]["end"].startswith("2026-12-07T03")
    assert hass.states.get(uids["veh_elroq_plan_start"]).state == "2026-12-07T01:00:00+00:00"
    assert hass.states.get(uids["veh_elroq_plan_ready_by"]).state == "2026-12-07T06:00:00+00:00"
    assert float(hass.states.get(uids["veh_elroq_range"]).state) == 280.0
    assert float(hass.states.get(uids["veh_elroq_odometer"]).state) == 12345.0
    assert float(hass.states.get(uids["veh_elroq_consumption"]).state) == 17.5
    eff = hass.states.get(uids["veh_elroq_efficiency"])
    assert float(eff.state) == 5.71 and eff.attributes["source"] == "measured"
    assert hass.states.get(uids["veh_buzz_efficiency"]).state == "unknown"
    assert hass.states.get(uids["veh_elroq_connected"]).state == "on"

    # ohne Hersteller-Zugang keine Auto-Werte, ohne Plan "kein Plan"
    assert "veh_buzz_range" not in uids and "veh_buzz_odometer" not in uids
    assert hass.states.get(uids["veh_buzz_charge_plan"]).state == "kein Plan"
    assert hass.states.get(uids["veh_buzz_plan_start"]).state == "unknown"
    assert hass.states.get(uids["veh_buzz_connected"]).state == "off"
    assert hass.states.get(uids["veh_buzz_vehicle_status"]).state == "nicht angesteckt"


async def test_old_ems_without_vehicle_block_creates_no_new_entities(hass: HomeAssistant, aioclient_mock):
    old = state()
    old.pop("vehicles")
    _mock_ems(aioclient_mock, state=old)
    entry = await _setup(hass)
    uids = _by_uid(hass, entry)
    assert not any(u.endswith(("_charge_plan", "_vehicle_status", "_range")) for u in uids)
    assert "veh_elroq_energy_total" in uids  # bisherige Fahrzeug-Entities bleiben


def test_plan_text_and_start():
    plan = STATE["vehicles"][0]["plan"]
    assert plan_start(plan, NOW) == dt.datetime(2026, 12, 7, 1, 0, tzinfo=dt.UTC)
    # Fenster vorbei -> Spätstart
    later = dt.datetime(2026, 12, 7, 3, 30, tzinfo=dt.UTC)
    assert plan_start(plan, later) == dt.datetime(2026, 12, 7, 2, 30, tzinfo=dt.UTC)
    cheap = {"source": "cheap", "phase": "charge", "phase_label": "lädt", "ready_by": "2026-12-07T06:00:00+00:00",
             "windows": []}
    assert plan_text(cheap, NOW).startswith("Günstig laden: lädt, fertig bis")
    assert plan_text(None) == "kein Plan"


async def test_subscribe_vehicles_merges_plan_and_session(hass: HomeAssistant, aioclient_mock, hass_ws_client):
    _mock_ems(aioclient_mock, state=STATE)
    await _setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ems_core/subscribe_vehicles"})
    assert (await ws.receive_json())["success"]
    event = (await ws.receive_json())["event"]
    assert event["available"] and event["plan_supported"] and event["currency"] == "EUR"
    elroq = next(v for v in event["vehicles"] if v["id"] == "elroq")
    assert elroq["soc_percent"] == 62.0 and elroq["plan"]["target_soc"] == 80.0
    assert elroq["energy_total_kwh"] == 4.0  # aus /vehicles/summary
    assert elroq["odometer_km"] == 12345.0 and elroq["consumption_kwh_100km"] == 17.5
    assert elroq["lasts_until"] == "2026-12-09" and elroq["recommendation"]["kind"] == "wait_pv"
    buzz = next(v for v in event["vehicles"] if v["id"] == "buzz")
    assert buzz["recommendation"] is None and buzz["range_estimate_km"] is None  # Feld fehlt im EMS -> None
    assert event["price"]["slots"][0]["price_ct_kwh"] == 24.5


async def test_subscribe_vehicles_with_old_ems_uses_summary(hass: HomeAssistant, aioclient_mock, hass_ws_client):
    old = state()
    old.pop("vehicles")
    _mock_ems(aioclient_mock, state=old)
    await _setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ems_core/subscribe_vehicles"})
    assert (await ws.receive_json())["success"]
    event = (await ws.receive_json())["event"]
    assert event["plan_supported"] is False
    elroq = next(v for v in event["vehicles"] if v["id"] == "elroq")
    assert elroq["soc_percent"] == 62.0 and elroq["connected"] is True and elroq["plan"] is None
    assert elroq["next_departure"]["target_soc"] == 80.0
