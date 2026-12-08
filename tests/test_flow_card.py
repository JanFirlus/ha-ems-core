"""Stromfluss-Karte: Websocket-Befehle für Live-Werte und Bilanz (nur lesend)."""
from __future__ import annotations

from homeassistant.core import HomeAssistant

from tests.state_fixture import STATE
from tests.test_charging import HOST, _mock_ems, _setup

SUMMARY = {
    "period": "day", "start": "2026-12-06T00:00:00+01:00", "end": "2026-12-07T00:00:00+01:00",
    "has_data": True, "bucket_count": 40, "totals": {"pv": 4.0, "consumption": 10.0},
    "flows": [{"source": "pv", "target": "home", "kwh": 4.0}, {"source": "grid", "target": "home", "kwh": 6.0}],
    "breakdown": {"loadpoint": [{"id": "wb1", "name": "Carport", "kwh": 2.0}]},
    "kpi": {"autarky_pct": 40.0}, "now": "2026-12-06T10:00:00+01:00",
    "series": [{"start": "x"}] * 96,
}


async def test_subscribe_energy_flow_pushes_live_values(hass: HomeAssistant, aioclient_mock, hass_ws_client):
    _mock_ems(aioclient_mock, state=STATE)
    await _setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ems_core/subscribe_energy_flow"})
    assert (await ws.receive_json())["success"]
    event = (await ws.receive_json())["event"]
    assert event["available"] is True
    assert event["power"]["pv_production_w"] == 1200.0
    # kein Akku im EMS -> None ("kein Messwert"), nie 0
    assert event["power"]["battery_power_w"] is None
    assert set(event) >= {"stale", "stale_sources", "updated_at"}


async def test_energy_summary_proxies_ems_without_series(hass: HomeAssistant, aioclient_mock, hass_ws_client):
    _mock_ems(aioclient_mock, state=STATE)
    aioclient_mock.get(f"{HOST}/api/v1/energy/summary?period=month&date=2026-11-03", json=SUMMARY)
    await _setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ems_core/energy_summary", "period": "month", "date": "2026-11-03"})
    msg = await ws.receive_json()
    assert msg["success"], msg
    assert msg["result"]["breakdown"] == SUMMARY["breakdown"]
    assert msg["result"]["flows"] == SUMMARY["flows"] and msg["result"]["bucket_count"] == 40
    assert "series" not in msg["result"]


async def test_energy_summary_rejects_bad_period_and_old_ems(hass: HomeAssistant, aioclient_mock, hass_ws_client):
    _mock_ems(aioclient_mock, state=STATE)
    aioclient_mock.get(f"{HOST}/api/v1/energy/summary?period=day", status=404)
    await _setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ems_core/energy_summary", "period": "week"})
    assert not (await ws.receive_json())["success"]
    await ws.send_json({"id": 2, "type": "ems_core/energy_summary"})
    msg = await ws.receive_json()
    assert not msg["success"] and msg["error"]["code"] == "not_supported"


async def test_no_entry_gives_clear_error(hass: HomeAssistant, hass_ws_client):
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "ems_core", {})
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ems_core/energy_summary"})
    msg = await ws.receive_json()
    assert msg["error"]["code"] == "not_found"


async def test_card_is_served_and_registered_with_frontend(hass: HomeAssistant, aioclient_mock, hass_client):
    """Mit Frontend: Datei unter /ems_core_static/ und als Modul mit Versions-Parameter registriert.
    (hass_frontend fehlt in der Testumgebung, daher wird nur add_extra_js_url ersetzt.)"""
    from unittest.mock import patch

    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")
    _mock_ems(aioclient_mock, state=STATE)
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_url:
        await _setup(hass)
    urls = [c.args[1] for c in add_url.call_args_list]
    assert any(u.startswith("/ems_core_static/ems-energy-flow-card.js?v=") for u in urls)
    assert any(u.startswith("/ems_core_static/ems-vehicle-card.js?v=") for u in urls)
    client = await hass_client()
    for name in ("ems-energy-flow-card", "ems-vehicle-card"):
        resp = await client.get(f"/ems_core_static/{name}.js")
        assert resp.status == 200 and name in await resp.text()
