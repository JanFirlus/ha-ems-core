"""Sprachbefehle für Home Assistant Assist (z. B. über das ESPHome-Display).

Die Integration meldet beim eingebauten Assist-Agenten deutsche Sätze an
(wie ein Satz-Auslöser in einer Automation). Erkannt werden:

- Ladeziel / Ziel-SoC setzen: „Ladeziel auf 80 Prozent“, „Lade den Elroq auf 90 Prozent“
- Lademodus: „Lademodus auf Nur PV“, „Lademodus Garage auf Sofort“
- Laden pausieren / fortsetzen
- Abfragen: „Wie voll ist das Auto?“, „Was macht die Wallbox?“,
  „Wie viel Sonne haben wir?“, „Was kostet der Strom?“

Alles geht wie jede andere Vorgabe an die EMS-API und wird dort mit den Rechten
des Zugangs geprüft, mit dem Home Assistant angemeldet ist. Das EMS entscheidet
weiterhin selbst, wie geladen wird.

Ladeziel: Hat das Fahrzeug eine nächste Abfahrt im EMS, wird deren Ziel-SoC
geändert (das EMS plant dann bis zur Abfahrt). Sonst, wenn das EMS das Ladelimit
im Auto setzen kann (Hersteller-Zugang), wird dieses gesetzt, gerundet auf die
Stufen, die das Auto kennt.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .api import EMSApiError, EMSRejected
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# --- Sätze (hassil-Vorlagen, ohne Satzzeichen) ----------------------------------------

_ZIEL = "(Ladeziel|Ziel SoC|Zielsoc|Ziel Soc|Zielladestand|Ladelimit|Ladegrenze)"
_VON = "(von|vom|für|fürs|beim|bei|im)"

SENTENCES: dict[str, list[str]] = {
    "target_soc": [
        f"[(setze|setz|stelle|stell)] [das|den|die] {_ZIEL} [{_VON} [dem|der|den|das] {{vehicle}}] auf {{soc}}",
        "lade [(das Auto|den Wagen|{vehicle})] [bis] (auf|zu) {soc}",
        "{vehicle} (bis|auf) {soc} laden",
    ],
    "mode": [
        "[(setze|setz|stelle|stell|schalte|schalt)] [den] Lademodus [(von|vom|für|der|an der|in der) {point}] auf {mode}",
        "[(setze|setz|stelle|stell|schalte|schalt)] [den] Lademodus [(von|vom|für|der|an der|in der) {point}] {mode}",
        "lade (mit|im Modus|per) {mode}",
    ],
    "pause": [
        "[das] Laden (pausieren|anhalten|stoppen|unterbrechen) [(an|bei|in) [der|dem] {point}]",
        "(pausiere|pausier|stoppe|stopp|unterbrich) [das] Laden [(an|bei|in) [der|dem] {point}]",
        "halte [das] Laden [(an|bei|in) [der|dem] {point}] an",
    ],
    "resume": [
        "[das] Laden (fortsetzen|weiterführen) [(an|bei|in) [der|dem] {point}]",
        "setze [das] Laden [(an|bei|in) [der|dem] {point}] fort",
        "(weiter|wieder) laden",
    ],
    "vehicle_status": [
        "wie voll ist [der|die|das|mein|meine] {vehicle}",
        "(welchen|wie viel) (Ladestand|Akku|Akkustand|Prozent) hat [der|die|das|mein|meine] {vehicle}",
        "(Ladestand|Akkustand) [(von|vom|des|der) {vehicle}]",
    ],
    "charge_status": [
        "was macht [die|das|der] (Wallbox|Laden|Ladestation|Ladepunkt) [{point}]",
        "(wie ist der|was ist der) Ladestatus",
        "Ladestatus",
        "lädt [das Auto|der Wagen|{vehicle}] [gerade|grad|jetzt]",
    ],
    "energy": [
        "wie viel (Sonne|Solarstrom|PV|Sonnenstrom) (haben wir|erzeugen wir|machen wir|kommt|gibt es) [gerade|grad|jetzt]",
        "was macht die (PV|Solaranlage|Photovoltaik)",
        "wie viel Strom (verbrauchen wir|brauchen wir|braucht das Haus) [gerade|grad|jetzt]",
    ],
    "price": [
        "(was kostet|wie teuer ist) [der] Strom [gerade|grad|jetzt]",
        "wie ist der Strompreis [gerade|grad|jetzt]",
        "Strompreis",
    ],
}

# --- Hilfen zum Verstehen ----------------------------------------------------------------

GENERIC_VEHICLE = {"auto", "wagen", "fahrzeug", "eauto", "elektroauto", "karre", "akku", "batterie"}

MODE_ALIASES: dict[str, tuple[str, ...]] = {
    "pv": ("nurpv", "pv", "sonne", "solar", "überschuss", "ueberschuss", "sonnenstrom", "nursonne"),
    "min_pv": ("minpv", "minpluspv", "minimumpv", "minimumpluspv", "mindestpv", "minundpv"),
    "immediate": ("sofort", "schnell", "voll", "maximal", "max", "sofortladen"),
    "off": ("aus", "gesperrt", "sperren", "nicht", "nie"),
    "cheap": ("günstig", "guenstig", "billig", "günstigladen", "tibber", "dynamisch"),
    "manual": ("manuell", "hand", "vonhand"),
    "octopus": ("octopus", "stromanbieter", "anbieter"),
}

_UNITS = {"null": 0, "ein": 1, "eins": 1, "eine": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "fuenf": 5,
          "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "zwoelf": 12,
          "dreizehn": 13, "vierzehn": 14, "fünfzehn": 15, "fuenfzehn": 15, "sechzehn": 16, "siebzehn": 17,
          "achtzehn": 18, "neunzehn": 19}
_TENS = {"zwanzig": 20, "dreißig": 30, "dreissig": 30, "vierzig": 40, "fünfzig": 50, "fuenfzig": 50,
         "sechzig": 60, "siebzig": 70, "achtzig": 80, "neunzig": 90}


_FILLER = {"der", "die", "das", "den", "dem", "des", "mein", "meine", "meinen", "unser", "unsere", "gerade",
           "grad", "jetzt", "bitte", "mal", "an", "bei", "im", "in"}


def clean(spoken: str | None) -> str:
    """Füllwörter am Rand weg: „das Auto gerade“ -> „Auto“."""
    words = (spoken or "").split()
    while words and words[0].lower() in _FILLER:
        words.pop(0)
    while words and words[-1].lower() in _FILLER:
        words.pop()
    return " ".join(words)


def _norm(text: str) -> str:
    """Kleinbuchstaben ohne Leer- und Satzzeichen, Umlaute bleiben."""
    text = unicodedata.normalize("NFC", text or "").lower()
    return re.sub(r"[^0-9a-zäöüß]", "", text)


def parse_percent(text: str) -> int | None:
    """„80“, „80 %“, „achtzig Prozent“, „fünfundsiebzig“, „hundert“ -> Zahl."""
    text = (text or "").lower()
    if m := re.search(r"\d{1,3}", text):
        return int(m.group())
    word = _norm(text).replace("prozent", "")
    if word in ("hundert", "einhundert", "voll"):
        return 100
    if word in _UNITS:
        return _UNITS[word]
    for tens_word, tens in _TENS.items():
        if word == tens_word:
            return tens
        if word.endswith("und" + tens_word):
            unit = word[: -len("und" + tens_word)]
            if unit in _UNITS and _UNITS[unit] < 10:
                return tens + _UNITS[unit]
    return None


def match_name(text: str | None, items: list[dict[str, Any]], key: str = "name") -> dict[str, Any] | None:
    """Eintrag, dessen Name zum gesprochenen Text passt (ohne Groß-/Leerzeichen)."""
    spoken = _norm(text or "")
    if not spoken:
        return None
    best = None
    for item in items:
        name = _norm(str(item.get(key) or ""))
        if not name:
            continue
        if spoken == name:
            return item
        if name in spoken or spoken in name:
            best = best or item
    return best


def match_mode(text: str, modes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Lademodus aus dem gesprochenen Text: erst Bezeichnung aus dem EMS, dann übliche Wörter."""
    spoken = _norm(text).removeprefix("modus").removesuffix("laden") or _norm(text)
    usable = [m for m in modes if m.get("available", True)]
    for m in usable:
        for label in (m.get("label"), m.get("base_label")):
            if label and _norm(label) == spoken:
                return m
    for mode_id, aliases in MODE_ALIASES.items():
        if spoken in aliases or any(a == spoken for a in aliases):
            return next((m for m in usable if m.get("id") == mode_id), None)
    for m in usable:
        label = _norm(m.get("base_label") or m.get("label") or "")
        if label and (spoken in label or label in spoken):
            return m
    return None


def kw(value: float | None) -> str:
    """Leistung zum Vorlesen: „850 Watt“, „4,2 Kilowatt“."""
    if value is None:
        return "unbekannt"
    value = abs(value)
    if value < 1000:
        return f"{value:.0f} Watt"
    return f"{value / 1000:.1f} Kilowatt".replace(".", ",")


def _when(raw: str | None) -> str | None:
    ts = dt_util.parse_datetime(raw) if isinstance(raw, str) else None
    if ts is None:
        return None
    local, today = dt_util.as_local(ts), dt_util.now().date()
    if local.date() == today:
        return f"heute um {local:%H:%M}"
    if (local.date() - today).days == 1:
        return f"morgen um {local:%H:%M}"
    days = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
    return f"{days[local.weekday()]} um {local:%H:%M}"


# --- Ausführung ---------------------------------------------------------------------------


class VoiceError(Exception):
    """Antwort, die Assist dem Nutzer vorliest, statt den Befehl auszuführen."""


def _coordinator(hass: HomeAssistant):
    loaded = hass.data.get(DOMAIN) or {}
    if not loaded:
        raise VoiceError("Die EMS-Core-Integration ist gerade nicht verbunden.")
    return next(iter(loaded.values()))


def _vehicle(data, spoken: str | None) -> dict[str, Any]:
    vehicles = [v for v in data.section("vehicles") or [] if v.get("enabled", True)]
    if not vehicles:
        raise VoiceError("Im EMS ist kein Fahrzeug eingerichtet.")
    if spoken and _norm(spoken) not in GENERIC_VEHICLE:
        found = match_name(spoken, vehicles)
        if found is None:
            names = ", ".join(v["name"] for v in vehicles)
            raise VoiceError(f"Das Fahrzeug {spoken} kenne ich nicht. Im EMS gibt es: {names}.")
        return found
    if len(vehicles) == 1:
        return vehicles[0]
    connected = [v for v in vehicles if v.get("connected")]
    if len(connected) == 1:
        return connected[0]
    names = " oder ".join(v["name"] for v in vehicles)
    raise VoiceError(f"Welches Fahrzeug meinst du, {names}?")


def _point(data, spoken: str | None) -> dict[str, Any]:
    points = data.section("charging", "points") or []
    if not points:
        raise VoiceError("Im EMS ist kein Ladepunkt eingerichtet.")
    if spoken:
        found = match_name(spoken, points)
        if found is None:
            car = match_name(spoken, data.section("vehicles") or [])
            if car and car.get("charge_point_id"):
                found = data.point(car["charge_point_id"])
        if found is None:
            names = ", ".join(p["name"] for p in points)
            raise VoiceError(f"Den Ladepunkt {spoken} kenne ich nicht. Im EMS gibt es: {names}.")
        return found
    if len(points) == 1:
        return points[0]
    busy = [p for p in points if p.get("vehicle_connected") or p.get("paused")]
    if len(busy) == 1:
        return busy[0]
    names = " oder ".join(p["name"] for p in points)
    raise VoiceError(f"An welchem Ladepunkt, {names}?")


async def _send(coordinator, call) -> None:
    try:
        await call
    except EMSRejected as exc:
        raise VoiceError(f"Das EMS lehnt ab: {exc}") from exc
    except EMSApiError as exc:
        raise VoiceError("Das EMS ist gerade nicht erreichbar.") from exc
    await coordinator.async_request_refresh()


async def set_target_soc(hass: HomeAssistant, slots: dict[str, str]) -> str:
    coordinator = _coordinator(hass)
    data = coordinator.data
    soc = parse_percent(slots.get("soc", ""))
    if soc is None:
        raise VoiceError("Auf wie viel Prozent soll ich das Ladeziel setzen?")
    if not 10 <= soc <= 100:
        raise VoiceError("Das Ladeziel geht von 10 bis 100 Prozent.")
    car = _vehicle(data, slots.get("vehicle"))
    name = car["name"]

    dep = data.departure_vehicle(car["id"]) or {}
    dep_id = dep.get("next_departure_id")
    item = data.departure_item(dep_id) if dep_id else None
    if item:
        payload = {k: item.get(k) for k in ("vehicle_id", "kind", "at", "weekdays", "time", "enabled", "label")}
        payload["target_soc"] = float(soc)
        await _send(coordinator, coordinator.client.update_departure(dep_id, payload))
        when = _when(dep.get("next_at"))
        return f"Ladeziel für {name} auf {soc} Prozent gesetzt" + (f", fertig {when}." if when else ".")

    options = sorted(int(o) for o in car.get("car_target_soc_options") or [] if isinstance(o, (int, float)))
    if options:
        value = min(options, key=lambda o: (abs(o - soc), -o))
        await _send(coordinator, coordinator.client.set_vehicle_target_soc(car["id"], value))
        note = "" if value == soc else f" Das Auto kennt nur {options[0]} bis {options[-1]} Prozent in Stufen."
        return f"Ladelimit im {name} auf {value} Prozent gesetzt.{note}"
    raise VoiceError(f"Für {name} gibt es kein Ladeziel zum Einstellen. Lege im EMS eine Abfahrt an "
                     "oder richte den Hersteller-Zugang ein.")


async def set_mode(hass: HomeAssistant, slots: dict[str, str]) -> str:
    coordinator = _coordinator(hass)
    data = coordinator.data
    if not data.can_control:
        raise VoiceError("Den Lademodus darf nur ein Admin-Zugang ändern.")
    modes = data.section("charging", "modes") or []
    mode = match_mode(slots.get("mode", ""), modes)
    if mode is None:
        names = ", ".join(m.get("base_label") or m["label"] for m in modes if m.get("available", True))
        raise VoiceError(f"Den Lademodus {slots.get('mode', '')} kenne ich nicht. Möglich sind: {names}.")
    point = _point(data, slots.get("point"))
    await _send(coordinator, coordinator.client.patch_charge_point(point["id"], mode=mode["id"]))
    return f"Lademodus {point['name']}: {mode.get('base_label') or mode['label']}."


async def pause(hass: HomeAssistant, slots: dict[str, str], resume: bool = False) -> str:
    coordinator = _coordinator(hass)
    point = _point(coordinator.data, slots.get("point"))
    if resume:
        if not point.get("paused"):
            return f"Das Laden an {point['name']} ist nicht pausiert."
        await _send(coordinator, coordinator.client.resume_charge_point(point["id"]))
        return f"Laden an {point['name']} geht weiter."
    if point.get("paused"):
        return f"Das Laden an {point['name']} ist schon pausiert."
    await _send(coordinator, coordinator.client.pause_charge_point(point["id"]))
    return f"Laden an {point['name']} pausiert, bis das Auto abgesteckt wird."


def vehicle_status(hass: HomeAssistant, slots: dict[str, str]) -> str:
    car = _vehicle(_coordinator(hass).data, slots.get("vehicle"))
    name, soc = car["name"], car.get("soc_percent")
    if soc is None:
        text = f"Den Ladestand vom {name} kennt das EMS gerade nicht."
    else:
        text = f"Der {name} hat {soc:.0f} Prozent"
        if car.get("range_km"):
            text += f", etwa {car['range_km']:.0f} Kilometer Reichweite"
        text += "."
    if car.get("connected") and car.get("power_w"):
        text += f" Er lädt gerade mit {kw(car['power_w'])}."
    elif car.get("connected"):
        text += " Er ist angesteckt."
    return text


def charge_status(hass: HomeAssistant, slots: dict[str, str]) -> str:
    data = _coordinator(hass).data
    spoken = slots.get("point") or slots.get("vehicle")
    if spoken and _norm(spoken) not in GENERIC_VEHICLE:
        points = [_point(data, spoken)]
    else:
        points = data.section("charging", "points") or []
    if not points:
        raise VoiceError("Im EMS ist kein Ladepunkt eingerichtet.")
    parts = []
    for p in points:
        text = (p.get("explanation") or p.get("state_label") or "Zustand unbekannt").replace(" · ", ", ")
        parts.append(f"{p['name']}: {text}" if len(points) > 1 else text)
    return ". ".join(parts) + "."


def energy(hass: HomeAssistant, slots: dict[str, str]) -> str:
    power = _coordinator(hass).data.section("energy", "power") or {}
    pv, house = power.get("pv_production_w"), power.get("house_consumption_w")
    imp, exp = power.get("grid_import_w") or 0, power.get("grid_export_w") or 0
    parts = []
    if pv is not None:
        parts.append(f"Die PV liefert {kw(pv)}")
    if house is not None:
        parts.append(f"das Haus braucht {kw(house)}")
    if exp > 50:
        parts.append(f"{kw(exp)} gehen ins Netz")
    elif imp > 50:
        parts.append(f"{kw(imp)} kommen aus dem Netz")
    if power.get("battery_soc_percent") is not None:
        parts.append(f"der Speicher ist bei {power['battery_soc_percent']:.0f} Prozent")
    if not parts:
        raise VoiceError("Das EMS hat gerade keine Messwerte.")
    text = ", ".join(parts)
    return text[0].upper() + text[1:] + "."


def price(hass: HomeAssistant, slots: dict[str, str]) -> str:
    block = _coordinator(hass).data.section("price") or {}
    now = block.get("current_ct_kwh")
    if now is None:
        raise VoiceError("Den Strompreis kennt das EMS gerade nicht.")
    text = f"Strom kostet gerade {now:.1f} Cent pro Kilowattstunde".replace(".", ",", 1)
    cheapest = block.get("cheapest") or {}
    when = _when(cheapest.get("start"))
    if block.get("dynamic") and when and cheapest.get("price_ct_kwh") is not None:
        text += f". Am günstigsten ist es {when} mit {cheapest['price_ct_kwh']:.1f} Cent".replace(".", ",")
    return text + "."


async def run(hass: HomeAssistant, kind: str, slots: dict[str, str]) -> str:
    try:
        if kind == "target_soc":
            return await set_target_soc(hass, slots)
        if kind == "mode":
            return await set_mode(hass, slots)
        if kind in ("pause", "resume"):
            return await pause(hass, slots, resume=kind == "resume")
        handler = {"vehicle_status": vehicle_status, "charge_status": charge_status,
                   "energy": energy, "price": price}[kind]
        return handler(hass, slots)
    except VoiceError as exc:
        return str(exc)


# --- Anmelden beim Assist-Agenten ------------------------------------------------------------


def _make_callback(hass: HomeAssistant, kind: str):
    async def _callback(user_input, result) -> str:
        slots = {name: clean(str(entity.value or entity.text or ""))
                 for name, entity in (getattr(result, "entities", None) or {}).items()}
        _LOGGER.debug("Sprachbefehl %s: %r -> %s", kind, getattr(user_input, "text", ""), slots)
        return await run(hass, kind, slots)

    return _callback


def _register_one(manager: Any, sentences: list[str], trigger_callback) -> None:
    """Satzgruppe anmelden, passend zur HA-Version.

    Bis HA 2026.x: register_trigger(TriggerDetails(sentences, callback)).
    Neuere Versionen: register_trigger(sentences=..., trigger_callback=...).
    """
    try:
        from homeassistant.components.conversation.trigger import TriggerDetails
    except ImportError:
        TriggerDetails = None  # noqa: N806
    if TriggerDetails is not None:
        manager.register_trigger(TriggerDetails(sentences=sentences, callback=trigger_callback))
    else:
        manager.register_trigger(sentences=sentences, trigger_callback=trigger_callback)


def _register(hass: HomeAssistant) -> None:
    """Sätze anmelden. Ein Fehler hier darf die Integration nie aufhalten."""
    try:
        from homeassistant.components.conversation.agent_manager import get_agent_manager

        manager = get_agent_manager(hass)
        for kind, sentences in SENTENCES.items():
            _register_one(manager, sentences, _make_callback(hass, kind))
    except Exception:  # noqa: BLE001 - Sprache ist Zusatz, EMS Core muss trotzdem laden
        _LOGGER.warning(
            "EMS-Sprachbefehle konnten nicht bei Assist angemeldet werden; "
            "der Rest von EMS Core läuft normal", exc_info=True)
        return
    _LOGGER.debug("EMS-Sprachbefehle bei Assist angemeldet")


@callback
def async_setup_voice(hass: HomeAssistant) -> None:
    """Sätze anmelden, sobald Assist (conversation) geladen ist."""
    if "conversation" in hass.config.components:
        _register(hass)
        return

    @callback
    def _loaded(event: Event) -> None:
        if event.data.get("component") == "conversation":
            unsub()
            _register(hass)

    unsub = hass.bus.async_listen(EVENT_COMPONENT_LOADED, _loaded)
