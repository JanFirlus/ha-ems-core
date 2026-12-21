"""Home-Panel: Räume und Geräte aus Home Assistant für das ESPHome-Wanddisplay.

Das 10"-Home-Panel (esphome/home-panel.yaml) zeigt neben den EMS-Seiten die
Räume aus Home Assistant und schaltet dort Licht, Steckdosen, Rollläden,
Heizung usw. Welche Geräte es zeigt, stellt man in Home Assistant ein, nicht
in der Firmware:

- Räume sind die Bereiche (Areas) aus Home Assistant, sortiert nach Etage
  und Name. Ein Gerät erscheint in dem Bereich, dem es (oder sein Gerät)
  zugeordnet ist.
- Ohne weitere Einstellung zeigt das Panel je Bereich alle Lichter,
  Schalter, Ventilatoren, Rollläden, Thermostate, Szenen, Skripte und
  input_boolean, die nicht ausgeblendet, deaktiviert oder Konfigurations-/
  Diagnose-Entitäten sind.
- Trägt mindestens eine Entität das Label „Panel“, zeigt es nur noch Entitäten
  mit diesem Label. Damit lassen sich auch Sensoren und Zahlenwerte (z. B.
  Heizkurve Neigung/Niveau der Viessmann-Integration) aufs Panel holen.
  Label „Panel aus“ blendet eine Entität im Automatik-Modus aus.

ems_core.panel_state liefert die Raumliste und die Kacheln eines Raums
(kompakt, Texte fertig formatiert), ems_core.panel_action schaltet eine
Entität und gibt danach den neuen Zustand ihres Raums zurück. Geschaltet
werden nur Entitäten, die das Panel auch anzeigt.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import voluptuous as vol
from homeassistant.const import ATTR_ENTITY_ID, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, State, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr

from .const import DOMAIN, SERVICE_PANEL_ACTION, SERVICE_PANEL_STATE

_LOGGER = logging.getLogger(__name__)

PANEL_FORMAT = 1
MAX_ROOMS = 24
MAX_TILES = 24
NO_AREA = "_sonstiges"

LABEL_SHOW = {"panel", "home panel", "home-panel", "homepanel"}
LABEL_HIDE = {"panel aus", "panel-aus", "kein panel", "no panel"}

# Kachel-Art je Domäne
KIND = {
    "light": "light",
    "switch": "switch",
    "input_boolean": "switch",
    "fan": "switch",
    "humidifier": "switch",
    "cover": "cover",
    "climate": "climate",
    "scene": "scene",
    "script": "script",
    "button": "button",
    "input_button": "button",
    "number": "number",
    "input_number": "number",
    "sensor": "sensor",
    "binary_sensor": "sensor",
    "lock": "lock",
}
# ohne Label „Panel“ automatisch gezeigt
AUTO_DOMAINS = {"light", "switch", "input_boolean", "fan", "cover", "climate", "scene", "script"}

PANEL_STATE_SCHEMA = vol.Schema({
    vol.Optional("room", default=""): cv.string,
})
PANEL_ACTION_SCHEMA = vol.Schema({
    vol.Required("entity_id"): cv.entity_id,
    vol.Required("op"): vol.In(["toggle", "on", "off", "brightness", "up", "down", "stop",
                                "position", "temp", "set", "press"]),
    vol.Optional("value", default=0): vol.Coerce(float),
})


@dataclass
class _Room:
    id: str
    name: str
    floor: int
    temp_entity: str | None
    entities: list[str]


def de(v: float, dec: int = 1) -> str:
    return f"{v:.{dec}f}".replace(".", ",")


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _label_ids(hass: HomeAssistant, names: set[str]) -> set[str]:
    return {lab.label_id for lab in lr.async_get(hass).async_list_labels() if lab.name.strip().casefold() in names}


def collect_rooms(hass: HomeAssistant) -> list[_Room]:
    """Bereiche mit ihren Panel-Entitäten, in Anzeige-Reihenfolge."""
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    area_reg = ar.async_get(hass)
    floor_reg = fr.async_get(hass)

    show = _label_ids(hass, LABEL_SHOW)
    hide = _label_ids(hass, LABEL_HIDE)
    labelled = bool(show) and any(e.labels & show for e in ent_reg.entities.values())

    by_area: dict[str, list[str]] = {}
    temp_by_area: dict[str, str] = {}
    for entry in ent_reg.entities.values():
        domain = entry.domain
        if domain not in KIND or entry.disabled_by is not None:
            continue
        area_id = entry.area_id
        if area_id is None and entry.device_id:
            dev = dev_reg.async_get(entry.device_id)
            area_id = dev.area_id if dev else None
        # Raumtemperatur: erster Temperatursensor im Bereich (falls der Bereich keinen festlegt)
        if (domain == "sensor" and area_id and area_id not in temp_by_area and entry.hidden_by is None
                and (entry.device_class or entry.original_device_class) == "temperature"
                and entry.entity_category is None):
            temp_by_area[area_id] = entry.entity_id
        if labelled:
            if not entry.labels & show:
                continue
        else:
            if (domain not in AUTO_DOMAINS or entry.hidden_by is not None or entry.entity_category is not None
                    or entry.labels & hide or area_id is None):
                continue
        by_area.setdefault(area_id or NO_AREA, []).append(entry.entity_id)

    rooms: list[_Room] = []
    for area_id, entities in by_area.items():
        if area_id == NO_AREA:
            rooms.append(_Room(NO_AREA, "Sonstiges", 10_000, None, entities))
            continue
        area = area_reg.async_get_area(area_id)
        if area is None:
            continue
        floor = floor_reg.async_get_floor(area.floor_id) if area.floor_id else None
        level = floor.level if floor is not None and floor.level is not None else 5_000
        temp = getattr(area, "temperature_entity_id", None) or temp_by_area.get(area_id)
        rooms.append(_Room(area_id, area.name, level, temp, entities))
    rooms.sort(key=lambda r: (r.floor, r.name.casefold()))
    for room in rooms:
        room.entities.sort(key=lambda e: (list(KIND).index(e.split(".", 1)[0]), _name(hass, e, "").casefold()))
    return rooms[:MAX_ROOMS]


def _name(hass: HomeAssistant, entity_id: str, room: str) -> str:
    st = hass.states.get(entity_id)
    name = (st.name if st else None) or entity_id.split(".", 1)[1].replace("_", " ")
    # „Wohnzimmer Deckenlicht“ im Raum Wohnzimmer -> „Deckenlicht“
    if room and name.casefold().startswith(room.casefold() + " ") and len(name) > len(room) + 1:
        name = name[len(room) + 1:]
        name = name[0].upper() + name[1:]
    return name[:40]


def _is_on(st: State) -> bool:
    if st.domain == "cover":
        return st.state in ("open", "opening")
    if st.domain == "climate":
        return st.state not in ("off", STATE_UNAVAILABLE, STATE_UNKNOWN)
    if st.domain == "lock":
        return st.state == "unlocked"
    return st.state == STATE_ON


COVER_TEXT = {"open": "Offen", "closed": "Geschlossen", "opening": "Öffnet …", "closing": "Schließt …"}
HVAC_TEXT = {"heating": "heizt", "cooling": "kühlt", "idle": "bereit", "off": "aus", "drying": "trocknet",
             "fan": "lüftet", "preheating": "heizt vor", "defrosting": "taut ab"}
HVAC_MODE_TEXT = {"off": "aus", "heat": "Heizen", "cool": "Kühlen", "auto": "Automatik", "heat_cool": "Auto",
                  "dry": "Trocknen", "fan_only": "Lüften"}
LOCK_TEXT = {"locked": "Verriegelt", "unlocked": "Offen", "locking": "Verriegelt …", "unlocking": "Öffnet …",
             "jammed": "Blockiert", "open": "Offen"}


def tile(hass: HomeAssistant, entity_id: str, room: str) -> dict[str, Any]:
    domain = entity_id.split(".", 1)[0]
    kind = KIND[domain]
    st = hass.states.get(entity_id)
    out: dict[str, Any] = {"e": entity_id, "n": _name(hass, entity_id, room), "k": kind, "on": False, "s": ""}
    if st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        out["s"] = "nicht erreichbar" if st is None or st.state == STATE_UNAVAILABLE else "–"
        out["na"] = True
        if kind not in ("number", "climate"):
            return out
        if st is None:
            return out
    a = st.attributes
    out["on"] = _is_on(st)
    if kind == "light":
        modes = a.get("supported_color_modes") or []
        dimmable = any(m != "onoff" for m in modes)
        bri = _num(a.get("brightness"))
        pct = round(bri * 100 / 255) if (out["on"] and bri is not None) else 0
        if dimmable:
            out["b"] = pct
        out["s"] = (f"{pct} %" if dimmable and out["on"] else ("An" if out["on"] else "Aus"))
    elif kind == "switch":
        out["s"] = "An" if out["on"] else "Aus"
        if domain == "fan" and out["on"] and _num(a.get("percentage")) is not None:
            out["s"] = f"{round(_num(a.get('percentage')))} %"
    elif kind == "cover":
        pos = _num(a.get("current_position"))
        if pos is not None:
            out["p"] = round(pos)
        if st.state in ("opening", "closing") or pos is None or pos in (0, 100):
            out["s"] = COVER_TEXT.get(st.state, st.state)
        else:
            out["s"] = f"{round(pos)} % offen"
    elif kind == "climate":
        cur = _num(a.get("current_temperature"))
        tgt = _num(a.get("temperature"))
        out["c"] = (de(cur) + " °C") if cur is not None else ""
        if tgt is not None:
            out["v"] = tgt
            out["lo"] = _num(a.get("min_temp")) or 5.0
            out["hi"] = _num(a.get("max_temp")) or 30.0
            out["st"] = _num(a.get("target_temp_step")) or 0.5
            out["vs"] = de(tgt) + " °C"
            out["u"] = "°C"
        action = a.get("hvac_action")
        out["s"] = HVAC_TEXT.get(str(action), "") if action else HVAC_MODE_TEXT.get(st.state, st.state)
    elif kind == "number":
        val = _num(st.state)
        unit = a.get("unit_of_measurement") or ""
        step = _num(a.get("step")) or 1.0
        dec = 0 if step >= 1 else (1 if step >= 0.1 else 2)
        if val is not None:
            out["v"] = val
            out["vs"] = de(val, dec) + (f" {unit}" if unit else "")
        out["lo"] = _num(a.get("min")) if _num(a.get("min")) is not None else 0.0
        out["hi"] = _num(a.get("max")) if _num(a.get("max")) is not None else 100.0
        out["st"] = step
        out["u"] = unit
        out["s"] = ""
    elif kind == "sensor":
        if domain == "binary_sensor":
            out["s"] = "An" if out["on"] else "Aus"
        else:
            val = _num(st.state)
            unit = a.get("unit_of_measurement") or ""
            if val is not None:
                dec = 0 if abs(val) >= 100 or float(val).is_integer() else 1
                out["s"] = de(val, dec) + (f" {unit}" if unit else "")
            else:
                out["s"] = st.state[:24]
        out["on"] = False
    elif kind == "lock":
        out["s"] = LOCK_TEXT.get(st.state, st.state)
    elif kind in ("scene", "script", "button"):
        out["on"] = kind == "script" and st.state == STATE_ON
        out["s"] = "läuft" if out["on"] else ""
    return out


def panel_state(hass: HomeAssistant, room_id: str = "", rooms: list[_Room] | None = None) -> dict[str, Any]:
    rooms = collect_rooms(hass) if rooms is None else rooms
    room_list = []
    for r in rooms:
        temp = ""
        if r.temp_entity:
            st = hass.states.get(r.temp_entity)
            val = _num(st.state) if st else None
            if val is not None:
                temp = de(val) + " °C"
        on = 0
        for e in r.entities:
            st = hass.states.get(e)
            if st is not None and st.domain in ("light", "switch", "fan", "input_boolean") and st.state == STATE_ON:
                on += 1
        room_list.append({"id": r.id, "n": r.name[:24], "t": temp, "on": on})
    sel = next((r for r in rooms if r.id == room_id), rooms[0] if rooms else None)
    tiles = [tile(hass, e, sel.name) for e in sel.entities[:MAX_TILES]] if sel else []
    return {"v": PANEL_FORMAT, "rooms": room_list, "room": sel.id if sel else "", "tiles": tiles}


async def _run(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True)


async def panel_action(hass: HomeAssistant, entity_id: str, op: str, value: float) -> None:
    domain = entity_id.split(".", 1)[0]
    st = hass.states.get(entity_id)
    if op == "toggle":
        if domain in ("scene", "script"):
            await _run(hass, domain, "turn_on", entity_id)
        elif domain in ("button", "input_button"):
            await _run(hass, domain, "press", entity_id)
        elif domain == "cover":
            await _run(hass, domain, "toggle", entity_id)
        elif domain == "lock":
            locked = st is not None and st.state == "locked"
            await _run(hass, domain, "unlock" if locked else "lock", entity_id)
        elif domain == "climate":
            off = st is None or st.state == "off"
            await _run(hass, domain, "turn_on" if off else "turn_off", entity_id)
        elif domain in ("light", "switch", "input_boolean", "fan", "humidifier"):
            await _run(hass, domain, "toggle", entity_id)
        else:
            raise ServiceValidationError(f"{entity_id} lässt sich nicht schalten")
    elif op in ("on", "off") and domain in ("light", "switch", "input_boolean", "fan", "humidifier", "climate"):
        await _run(hass, domain, f"turn_{op}", entity_id)
    elif op == "press" and domain in ("button", "input_button", "scene", "script"):
        await _run(hass, domain, "press" if domain.endswith("button") else "turn_on", entity_id)
    elif op == "brightness" and domain == "light":
        pct = max(0, min(100, round(value)))
        if pct == 0:
            await _run(hass, domain, "turn_off", entity_id)
        else:
            await _run(hass, domain, "turn_on", entity_id, brightness_pct=pct)
    elif op in ("up", "down", "stop") and domain == "cover":
        await _run(hass, domain, {"up": "open_cover", "down": "close_cover", "stop": "stop_cover"}[op], entity_id)
    elif op == "position" and domain == "cover":
        await _run(hass, domain, "set_cover_position", entity_id, position=max(0, min(100, round(value))))
    elif op == "temp" and domain == "climate":
        await _run(hass, domain, "set_temperature", entity_id, temperature=value)
    elif op == "set" and domain in ("number", "input_number"):
        await _run(hass, domain, "set_value", entity_id, value=value)
    else:
        raise ServiceValidationError(f"Aktion {op} passt nicht zu {entity_id}")


async def async_setup_panel(hass: HomeAssistant) -> None:
    async def _state(call: ServiceCall) -> ServiceResponse:
        return panel_state(hass, call.data.get("room", ""))

    async def _action(call: ServiceCall) -> ServiceResponse:
        entity_id: str = call.data["entity_id"]
        rooms = collect_rooms(hass)
        room = next((r for r in rooms if entity_id in r.entities), None)
        if room is None:
            raise ServiceValidationError(f"{entity_id} ist nicht auf dem Panel")
        await panel_action(hass, entity_id, call.data["op"], call.data["value"])
        return panel_state(hass, room.id, rooms) if call.return_response else None

    hass.services.async_register(DOMAIN, SERVICE_PANEL_STATE, _state, schema=PANEL_STATE_SCHEMA,
                                 supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, SERVICE_PANEL_ACTION, _action, schema=PANEL_ACTION_SCHEMA,
                                 supports_response=SupportsResponse.OPTIONAL)
