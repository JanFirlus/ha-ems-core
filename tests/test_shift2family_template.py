"""Display-Seite Shift2Family: die Vorlage, die Home Assistant für das Display rendert."""

from datetime import timedelta
from pathlib import Path

from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

PAGE = Path(__file__).parent.parent / "esphome/packages/ui/shift2family-page.yaml"
CAL = "calendar.familienplaner"


def template() -> str:
    block = PAGE.read_text("utf-8").split("response_template: |-\n")[1].split("          on_success:")[0]
    text = "\n".join(line[12:] for line in block.splitlines())
    return text.replace("${s2f_calendar}", CAL)


def render(hass, events=()):
    response = {CAL: {"events": list(events)}}
    return Template(template(), hass).async_render({"response": response}, strict=True)


def add_person(hass, name, **states):
    entry = next(iter(hass.config_entries.async_entries("firlus_schichtplan")), None)
    if entry is None:
        entry = MockConfigEntry(domain="firlus_schichtplan", title="firlus_schichtplan")
        entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("firlus_schichtplan", name)}, name=name
    )
    for key in ("schicht_heute", "schicht_morgen"):
        er.async_get(hass).async_get_or_create(
            "sensor", "firlus_schichtplan", f"{name}_{key}", suggested_object_id=f"{name.lower()}_{key}",
            config_entry=entry, device_id=device.id,
        )
    for key, value in states.items():
        domain = "sensor" if key.startswith("schicht") else "binary_sensor"
        state, attrs = value if isinstance(value, tuple) else (value, {})
        hass.states.async_set(f"{domain}.{name.lower()}_{key}", state, attrs)


async def test_people(hass) -> None:
    today = dt_util.now().date().isoformat()
    work = {"beginn": f"{today}T06:00:00+01:00", "ende": f"{today}T14:00:00+01:00"}
    add_person(hass, "Alex", schicht_heute=("Früh", work), schicht_morgen="Keine Schicht", frei="off")
    add_person(hass, "Kim", schicht_heute="Keine Schicht", schicht_morgen="Spät", frei="on")
    add_person(hass, "Lou", schicht_heute="Keine Schicht", schicht_morgen="unavailable", frei="unknown")
    add_person(hass, "Mia", schicht_heute="Keine Schicht", schicht_morgen="Spät", frei="on", urlaub="on")
    alex, kim, lou, mia = render(hass)["p"]
    assert alex == {"n": "Alex", "h": "Früh", "hz": "06:00–14:00", "m": "Keine Schicht eingetragen", "mz": "", "f": 0}
    assert (kim["h"], kim["m"], kim["f"]) == ("Frei", "Spät", 1)
    # Plan reicht nicht bis heute: nie als frei zeigen
    assert (lou["h"], lou["m"], lou["f"]) == ("Kein Plan für heute", "Keine Daten", 0)
    assert mia["h"] == "Urlaub"


async def test_events(hass) -> None:
    today = dt_util.now().date()

    def day(offset: int) -> str:
        return (today + timedelta(days=offset)).isoformat()

    result = render(hass, [
        {"start": f"{day(-1)}T22:00:00+01:00", "end": f"{day(0)}T06:00:00+01:00", "summary": "Alex: Nacht"},
        {"start": day(1), "end": day(2), "summary": "Kim: Ausflug 🎉 heute", "location": "Geheim", "description": "Notiz"},
        {"start": day(2), "end": day(5), "summary": "Kim: Urlaub"},
        {"start": f"{day(3)}T09:30:00+01:00", "end": f"{day(3)}T10:00:00+01:00", "summary": 'Arzt "Dr. Ölß"'},
    ])
    first, second, third, fourth = result["d"]
    assert first["t"].startswith("Heute ") and first["e"] == [{"z": "bis 06:00", "s": "Alex: Nacht"}]
    assert second["t"].startswith("Morgen ") and second["e"] == [{"z": "ganztägig", "s": "Kim: Ausflug heute"}]
    assert third["e"][0]["z"].endswith((today + timedelta(days=4)).strftime(" %d.%m."))
    assert fourth["e"] == [{"z": "09:30–10:00", "s": 'Arzt "Dr. Ölß"'}]
    assert "Geheim" not in str(result) and "Notiz" not in str(result)


async def test_without_integration(hass) -> None:
    assert render(hass) == {"p": [], "d": [], "u": "", "c": 0}
