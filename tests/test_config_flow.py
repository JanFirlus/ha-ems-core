"""Einrichtung: ohne/mit 2FA, Fehlermeldungen, erneute Anmeldung."""
from __future__ import annotations

import aiohttp
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.ems_core.const import DOMAIN

HOST = "http://ems.local:8090"
USER = {"host": HOST + "/", "username": "jan", "password": "pw"}
TOKENS = {"access_token": "a", "refresh_token": "r" * 40, "expires_in": 1800, "username": "jan", "role": "admin"}
OTP_401 = {"detail": "Bestätigungscode aus der Authenticator-App eingeben", "otp_required": True}


async def _start(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


async def test_without_2fa_stores_session_not_password(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(f"{HOST}/api/v1/health", json={"status": "ok"})
    aioclient_mock.post(f"{HOST}/api/v1/auth/app-login", json=TOKENS)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"host": HOST, "username": "jan", "refresh_token": "r" * 40}
    body = aioclient_mock.mock_calls[-1][2]
    assert body["device_name"] == "Home Assistant" and "otp" not in body


async def test_2fa_asks_for_code(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(f"{HOST}/api/v1/health", json={"status": "ok"})
    aioclient_mock.post(f"{HOST}/api/v1/auth/app-login", json=OTP_401, status=401)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "otp"
    assert not result["errors"]

    # falscher Code -> Fehler im Code-Schritt
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"otp": "000000"})
    assert result["step_id"] == "otp" and result["errors"] == {"base": "invalid_otp"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{HOST}/api/v1/health", json={"status": "ok"})
    aioclient_mock.post(f"{HOST}/api/v1/auth/app-login", json=TOKENS)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"otp": " 123456 "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["refresh_token"] == "r" * 40 and "password" not in result["data"]
    assert aioclient_mock.mock_calls[-1][2]["otp"] == "123456"


async def test_wrong_password(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(f"{HOST}/api/v1/health", json={"status": "ok"})
    aioclient_mock.post(f"{HOST}/api/v1/auth/app-login", json={"detail": "falsch"}, status=401)
    result = await hass.config_entries.flow.async_configure((await _start(hass))["flow_id"], USER)
    assert result["errors"] == {"base": "invalid_auth"}


async def test_rate_limited_is_not_cannot_connect(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(f"{HOST}/api/v1/health", json={"status": "ok"})
    aioclient_mock.post(f"{HOST}/api/v1/auth/app-login", json={"detail": "Zu viele"}, status=429,
                        headers={"Retry-After": "600"})
    result = await hass.config_entries.flow.async_configure((await _start(hass))["flow_id"], USER)
    assert result["errors"] == {"base": "too_many_attempts"}
    assert result["description_placeholders"]["minutes"] == "10"


async def test_unreachable_shows_reason(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(f"{HOST}/api/v1/health", exc=aiohttp.ClientError("Connection refused"))
    result = await hass.config_entries.flow.async_configure((await _start(hass))["flow_id"], USER)
    assert result["errors"] == {"base": "cannot_connect"}
    assert "Connection refused" in result["description_placeholders"]["reason"]


async def test_old_password_entry_with_2fa_triggers_reauth(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=HOST,
                            data={"host": HOST, "username": "jan", "password": "pw"})
    entry.add_to_hass(hass)
    aioclient_mock.post(f"{HOST}/api/v1/auth/login", json=OTP_401, status=401)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1 and flows[0]["step_id"] == "reauth_confirm"

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{HOST}/api/v1/health", json={"status": "ok"})
    aioclient_mock.post(f"{HOST}/api/v1/auth/app-login", json=OTP_401, status=401)
    result = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {"password": "pw"})
    assert result["step_id"] == "otp"

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{HOST}/api/v1/health", json={"status": "ok"})
    aioclient_mock.post(f"{HOST}/api/v1/auth/app-login", json=TOKENS)
    aioclient_mock.post(f"{HOST}/api/v1/auth/refresh", json={**TOKENS, "refresh_token": None})
    aioclient_mock.get(f"{HOST}/api/v1/vehicles/summary", json={"charge_points": [], "vehicles": []})
    aioclient_mock.get(f"{HOST}/api/v1/integration/state", status=404)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"otp": "123456"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data == {"host": HOST, "username": "jan", "refresh_token": "r" * 40}
    assert entry.state is config_entries.ConfigEntryState.LOADED


async def test_revoked_session_triggers_reauth(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=HOST,
                            data={"host": HOST, "username": "jan", "refresh_token": "r" * 40})
    entry.add_to_hass(hass)
    aioclient_mock.post(f"{HOST}/api/v1/auth/refresh", json={"detail": "widerrufen"}, status=401)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    assert hass.config_entries.flow.async_progress()[0]["step_id"] == "reauth_confirm"
    assert not any("auth/login" in str(c[1]) for c in aioclient_mock.mock_calls)
