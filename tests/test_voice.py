"""Deutsche Sprachbefehle über Assist (conversation) -> EMS-API."""
from __future__ import annotations

import datetime as dt

import pytest
from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.ems_core import voice
from custom_components.ems_core.voice import clean, match_mode, parse_percent
from tests.state_fixture import STATE, state
from tests.test_charging import HOST, _mock_ems, _setup

NOW = dt.datetime(2026, 12, 6, 20, 0, tzinfo=dt.UTC)


def test_parse_percent_digits_and_words():
    assert parse_percent("80 Prozent") == 80
    assert parse_percent("80%") == 80
    assert parse_percent("achtzig Prozent") == 80
    assert parse_percent("fünfundsiebzig") == 75
    assert parse_percent("hundert") == 100
    assert parse_percent("ganz viel") is None


def test_match_mode_labels_and_aliases():
    modes = STATE["charging"]["modes"]
    assert match_mode("Nur PV", modes)["id"] == "pv"
    assert match_mode("Sonne", modes)["id"] == "pv"
    assert match_mode("sofort", modes)["id"] == "immediate"
    assert match_mode("günstig laden", modes)["id"] == "cheap"
    assert match_mode("Stromanbieter", modes) is None  # nicht verfügbar
    assert clean("das Auto gerade") == "Auto"


async def _say(hass: HomeAssistant, text: str) -> str:
    result = await conversation.async_converse(hass, text, None, Context(), language="de")
    return result.response.speech["plain"]["speech"]


@pytest.fixture
async def ems(hass: HomeAssistant, aioclient_mock, freezer):
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.config.language = "de"
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    _mock_ems(aioclient_mock, state=STATE)
    await _setup(hass)
    return aioclient_mock


def _calls(mock, method):
    return [(str(c[1]), c[2]) for c in mock.mock_calls if c[0] == method]


async def test_target_soc_changes_next_departure(hass: HomeAssistant, ems):
    ems.put(f"{HOST}/api/v1/departures/d1", json={})
    answer = await _say(hass, "Setze das Ladeziel vom Elroq auf 90 Prozent")
    assert answer == "Ladeziel für Elroq auf 90 Prozent gesetzt, fertig morgen um 07:00."
    url, body = _calls(ems, "PUT")[-1]
    assert url.endswith("/departures/d1") and body["target_soc"] == 90.0 and body["kind"] == "weekly"

    # ohne Fahrzeugnamen: zwei Fahrzeuge, aber nur eins angesteckt
    assert (await _say(hass, "Ladeziel auf achtzig Prozent")).startswith("Ladeziel für Elroq auf 80 Prozent")
    assert "10 bis 100" in await _say(hass, "Ladeziel auf 5 Prozent")


async def test_target_soc_without_departure_uses_car_limit(hass: HomeAssistant, aioclient_mock, freezer):
    freezer.move_to(NOW)
    hass.config.language = "de"
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    st = state()
    st["departures"]["vehicles"][0]["next_departure_id"] = None
    _mock_ems(aioclient_mock, state=st)
    await _setup(hass)
    aioclient_mock.put(f"{HOST}/api/v1/vehicles/elroq/target-soc", json={})
    answer = await _say(hass, "Lade den Elroq auf 85 Prozent")
    assert answer.startswith("Ladelimit im Elroq auf 90 Prozent gesetzt.")
    assert _calls(aioclient_mock, "PUT")[-1][1] == {"target_soc_percent": 90}
    assert "kein Ladeziel" in await _say(hass, "Ladeziel vom ID Buzz auf 80 Prozent")


async def test_mode_pause_resume(hass: HomeAssistant, ems):
    ems.patch(f"{HOST}/api/v1/charging/points/wb1", json={})
    ems.post(f"{HOST}/api/v1/charging/points/wb1/pause", json={})
    assert await _say(hass, "Stell den Lademodus auf Sofort") == "Lademodus Garage: Sofort."
    assert _calls(ems, "PATCH")[-1][1] == {"mode": "immediate"}
    assert "kenne ich nicht" in await _say(hass, "Lademodus auf Turbo")
    assert (await _say(hass, "Laden pausieren")).startswith("Laden an Garage pausiert")
    assert _calls(ems, "POST")[-1][0].endswith("/wb1/pause")
    assert "nicht pausiert" in await _say(hass, "Laden fortsetzen")


async def test_questions(hass: HomeAssistant, ems):
    answer = await _say(hass, "Wie voll ist das Auto")
    assert answer.startswith("Der Elroq hat 62 Prozent, etwa 280 Kilometer Reichweite.")
    assert "lädt gerade mit 4,2 Kilowatt" in answer
    assert "noch" not in await _say(hass, "Wie voll ist der ID Buzz")
    assert (await _say(hass, "Was macht die Wallbox")).startswith("Lädt, Nur PV")
    assert (await _say(hass, "Wie viel Sonne haben wir gerade")).startswith("Die PV liefert 1,2 Kilowatt")
    assert "Cent pro Kilowattstunde" in await _say(hass, "Was kostet der Strom")


class _NewManager:
    """register_trigger wie in HA ab 2027 (ohne TriggerDetails)."""

    def __init__(self):
        self.calls = []

    def register_trigger(self, sentences, trigger_callback):
        self.calls.append((sentences, trigger_callback))
        return lambda: None


async def test_register_new_api_without_trigger_details(hass: HomeAssistant, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "homeassistant.components.conversation.trigger" and fromlist and "TriggerDetails" in fromlist:
            raise ImportError("cannot import name 'TriggerDetails'")
        return real_import(name, globals, locals, fromlist, level)

    manager = _NewManager()
    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(
        "homeassistant.components.conversation.agent_manager.get_agent_manager", lambda h: manager)
    voice._register(hass)
    assert len(manager.calls) == len(voice.SENTENCES)
    sentences, cb = manager.calls[0]
    assert sentences == next(iter(voice.SENTENCES.values()))
    assert callable(cb)


async def test_register_failure_does_not_raise(hass: HomeAssistant, monkeypatch, caplog):
    class Broken:
        def register_trigger(self, *args, **kwargs):
            raise TypeError("neue API")

    monkeypatch.setattr(
        "homeassistant.components.conversation.agent_manager.get_agent_manager", lambda h: Broken())
    voice._register(hass)  # darf nicht werfen
    assert "konnten nicht bei Assist angemeldet werden" in caplog.text
