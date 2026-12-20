"""Gesprächsagent „EMS“: Sätze gehen ans EMS, Antwort kommt zurück."""
from __future__ import annotations

import aiohttp
import pytest
from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from tests.state_fixture import STATE
from tests.test_charging import HOST, _mock_ems, _setup

URL = f"{HOST}/api/v1/integration/voice/text"


@pytest.fixture
async def agent(hass: HomeAssistant, aioclient_mock):
    hass.config.language = "de"
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    ids = [e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
           if e.domain == "conversation"]
    assert len(ids) == 1
    return ids[0]


async def _say(hass, agent_id, text, conv=None):
    return await conversation.async_converse(hass, text, conv, Context(), language="de", agent_id=agent_id)


async def test_sentence_goes_to_ems(hass: HomeAssistant, aioclient_mock, agent):
    aioclient_mock.post(URL, json={"reply": "Am günstigsten ab 2 Uhr.", "kind": "assistant",
                                   "action": False, "conversation_id": "c1"})
    result = await _say(hass, agent, "Wann lade ich am günstigsten?", "ha1")
    assert result.response.speech["plain"]["speech"] == "Am günstigsten ab 2 Uhr."
    calls = [c for c in aioclient_mock.mock_calls if str(c[1]) == URL]
    assert calls[-1][2] == {"text": "Wann lade ich am günstigsten?", "conversation_id": None}

    # Folgefrage im selben HA-Gespräch nutzt das EMS-Gespräch weiter
    await _say(hass, agent, "Und morgen?", "ha1")
    calls = [c for c in aioclient_mock.mock_calls if str(c[1]) == URL]
    assert calls[-1][2] == {"text": "Und morgen?", "conversation_id": "c1"}


async def test_ems_unreachable(hass: HomeAssistant, aioclient_mock, agent):
    aioclient_mock.post(URL, exc=aiohttp.ClientConnectionError())
    result = await _say(hass, agent, "Wie voll ist das Auto?")
    assert result.response.speech["plain"]["speech"] == "Das EMS ist gerade nicht erreichbar."


async def test_ems_rejects(hass: HomeAssistant, aioclient_mock, agent):
    aioclient_mock.post(URL, status=403, json={"detail": "Steuern nur mit 2FA"})
    result = await _say(hass, agent, "Lade sofort")
    assert result.response.speech["plain"]["speech"] == "Das EMS lehnt ab: Steuern nur mit 2FA"
