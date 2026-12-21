"""Home-Panel: Räume/Kacheln aus HA-Bereichen, Label „Panel“, Aktionen."""
from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.ems_core.const import DOMAIN, SERVICE_PANEL_ACTION, SERVICE_PANEL_STATE


def _entity(hass: HomeAssistant, entity_id: str, area_id: str | None, state: str, attrs: dict | None = None,
            **kw) -> er.RegistryEntry:
    domain, obj = entity_id.split(".", 1)
    reg = er.async_get(hass)
    entry = reg.async_get_or_create(domain, "test", obj, suggested_object_id=obj, **kw)
    if area_id:
        entry = reg.async_update_entity(entry.entity_id, area_id=area_id)
    hass.states.async_set(entry.entity_id, state, attrs or {})
    return entry


async def _house(hass: HomeAssistant) -> dict[str, str]:
    floors = fr.async_get(hass)
    eg = floors.async_create("Erdgeschoss", level=0)
    og = floors.async_create("Obergeschoss", level=1)
    areas = ar.async_get(hass)
    bad = areas.async_create("Bad", floor_id=og.floor_id)
    wohn = areas.async_create("Wohnzimmer", floor_id=eg.floor_id)
    kueche = areas.async_create("Küche", floor_id=eg.floor_id)
    _entity(hass, "light.wohnzimmer_decke", wohn.id, "on",
            {"friendly_name": "Wohnzimmer Decke", "brightness": 128, "supported_color_modes": ["brightness"]})
    _entity(hass, "switch.stehlampe", wohn.id, "off", {"friendly_name": "Stehlampe"})
    _entity(hass, "cover.rollo", wohn.id, "open", {"friendly_name": "Rollo", "current_position": 40})
    _entity(hass, "climate.wohnzimmer", wohn.id, "heat",
            {"friendly_name": "Heizung", "current_temperature": 20.6, "temperature": 21.5,
             "min_temp": 5, "max_temp": 30, "hvac_action": "heating"})
    _entity(hass, "sensor.wohnzimmer_temp", wohn.id, "20.6",
            {"friendly_name": "Temperatur", "unit_of_measurement": "°C"}, original_device_class="temperature")
    _entity(hass, "switch.config", wohn.id, "on", {"friendly_name": "Config"},
            entity_category=er.EntityCategory.CONFIG)
    _entity(hass, "light.kueche", kueche.id, "on", {"friendly_name": "Küche Licht",
                                                    "supported_color_modes": ["onoff"]})
    _entity(hass, "light.bad", bad.id, "off", {"friendly_name": "Bad Spiegel"})
    _entity(hass, "light.ohne_bereich", None, "off", {"friendly_name": "Irgendwo"})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    return {"wohn": wohn.id, "kueche": kueche.id, "bad": bad.id}


async def _state(hass: HomeAssistant, room: str = "") -> dict:
    return await hass.services.async_call(DOMAIN, SERVICE_PANEL_STATE, {"room": room}, blocking=True,
                                          return_response=True)


async def test_rooms_from_areas_without_labels(hass: HomeAssistant):
    ids = await _house(hass)
    resp = await _state(hass)
    # Etage, dann Name; ohne Bereich kommt im Automatik-Modus nicht vor
    assert [r["n"] for r in resp["rooms"]] == ["Küche", "Wohnzimmer", "Bad"]
    wohn = next(r for r in resp["rooms"] if r["id"] == ids["wohn"])
    assert wohn["t"] == "20,6 °C" and wohn["on"] == 1
    assert resp["room"] == ids["kueche"]
    assert resp["tiles"] == [{"e": "light.kueche", "n": "Licht", "k": "light", "on": True, "s": "An"}]

    resp = await _state(hass, ids["wohn"])
    tiles = {t["e"]: t for t in resp["tiles"]}
    # Sensor und Konfig-Schalter nur mit Label
    assert list(tiles) == ["light.wohnzimmer_decke", "switch.stehlampe", "cover.rollo", "climate.wohnzimmer"]
    assert tiles["light.wohnzimmer_decke"]["n"] == "Decke"
    assert tiles["light.wohnzimmer_decke"]["b"] == 50 and tiles["light.wohnzimmer_decke"]["s"] == "50 %"
    assert tiles["cover.rollo"]["p"] == 40 and tiles["cover.rollo"]["s"] == "40 % offen"
    c = tiles["climate.wohnzimmer"]
    assert (c["c"], c["vs"], c["s"], c["v"], c["st"]) == ("20,6 °C", "21,5 °C", "heizt", 21.5, 0.5)


async def test_label_panel_limits_and_adds_entities(hass: HomeAssistant):
    ids = await _house(hass)
    label = lr.async_get(hass).async_create("Panel")
    reg = er.async_get(hass)
    for e in ("light.kueche", "sensor.wohnzimmer_temp", "light.ohne_bereich"):
        reg.async_update_entity(e, labels={label.label_id})
    resp = await _state(hass, ids["wohn"])
    assert [r["n"] for r in resp["rooms"]] == ["Küche", "Wohnzimmer", "Sonstiges"]
    assert resp["tiles"] == [{"e": "sensor.wohnzimmer_temp", "n": "Temperatur", "k": "sensor", "on": False,
                              "s": "20,6 °C"}]


async def test_action_switches_and_returns_room(hass: HomeAssistant):
    ids = await _house(hass)
    calls = async_mock_service(hass, "light", "turn_on")
    resp = await hass.services.async_call(
        DOMAIN, SERVICE_PANEL_ACTION, {"entity_id": "light.wohnzimmer_decke", "op": "brightness", "value": 80},
        blocking=True, return_response=True)
    assert calls[0].data == {"entity_id": "light.wohnzimmer_decke", "brightness_pct": 80}
    assert resp["room"] == ids["wohn"]

    temp = async_mock_service(hass, "climate", "set_temperature")
    await hass.services.async_call(
        DOMAIN, SERVICE_PANEL_ACTION, {"entity_id": "climate.wohnzimmer", "op": "temp", "value": 22},
        blocking=True)
    assert temp[0].data == {"entity_id": "climate.wohnzimmer", "temperature": 22.0}


async def test_action_only_for_panel_entities(hass: HomeAssistant):
    await _house(hass)
    async_mock_service(hass, "switch", "toggle")
    with pytest.raises(ServiceValidationError, match="nicht auf dem Panel"):
        await hass.services.async_call(DOMAIN, SERVICE_PANEL_ACTION, {"entity_id": "switch.config", "op": "toggle"},
                                       blocking=True)
    with pytest.raises(ServiceValidationError, match="passt nicht"):
        await hass.services.async_call(DOMAIN, SERVICE_PANEL_ACTION,
                                       {"entity_id": "cover.rollo", "op": "temp", "value": 3}, blocking=True)
