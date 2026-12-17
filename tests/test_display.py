"""ESPHome-Display holt sich über ems_core.display_login eine eigene EMS-Anmeldung."""
from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.ems_core.const import DOMAIN, SERVICE_DISPLAY_LOGIN
from tests.state_fixture import STATE
from tests.test_charging import HOST, _mock_ems, _setup

SESSIONS = f"{HOST}/api/v1/auth/me/app-sessions"


async def _login(hass: HomeAssistant, name: str = "EMS Display Flur") -> dict:
    return await hass.services.async_call(
        DOMAIN, SERVICE_DISPLAY_LOGIN, {"name": name}, blocking=True, return_response=True)


async def test_display_gets_own_session_and_old_one_is_revoked(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    await _setup(hass)
    aioclient_mock.post(SESSIONS, json={"id": "s1", "device_name": "EMS Display Flur", "refresh_token": "r" * 64})
    aioclient_mock.delete(f"{SESSIONS}/s1", status=204)

    resp = await _login(hass)
    assert resp == {"url": HOST, "refresh_token": "r" * 64, "name": "EMS Display Flur"}
    post = next(c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]) == SESSIONS)
    assert post[2] == {"device_name": "EMS Display Flur"}
    assert not any(c[0] == "DELETE" for c in aioclient_mock.mock_calls)

    # gleiches Display meldet sich erneut an (neu geflasht): vorige Sitzung widerrufen
    await _login(hass)
    assert any(c[0] == "DELETE" and str(c[1]) == f"{SESSIONS}/s1" for c in aioclient_mock.mock_calls)


async def test_old_ems_without_endpoint_gives_clear_error(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    await _setup(hass)
    aioclient_mock.post(SESSIONS, status=405, json={"detail": "Method Not Allowed"})
    with pytest.raises(HomeAssistantError, match="EMS aktualisieren"):
        await _login(hass)


async def test_display_login_without_ems_entry(hass: HomeAssistant, aioclient_mock):
    _mock_ems(aioclient_mock, state=STATE)
    entry = await _setup(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(HomeAssistantError, match="nicht eingerichtet"):
        await _login(hass)
