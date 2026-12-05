"""Config Flow für die EMS-Core-Integration."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import EMSApiClient, EMSApiError, EMSAuthError, EMSOtpRequired, EMSRateLimited
from .const import (
    CONF_HOST,
    CONF_DEVICE_VALUES,
    CONF_OTP,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_USERNAME,
    DEFAULT_DEVICE_VALUES,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST, default="http://homeassistant.local:8090"): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)
STEP_OTP_SCHEMA = vol.Schema({vol.Required(CONF_OTP): str})
STEP_REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})


class EMSCoreConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Config Flow: Host + Login-Daten (gleicher Account wie im EMS-Dashboard),
    bei aktiver 2FA zusätzlich der Code. Gespeichert wird kein Passwort, sondern
    eine Refresh-Sitzung des EMS ("Home Assistant" unter Angemeldete Apps)."""

    VERSION = 2

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}
        self._reauth_entry: config_entries.ConfigEntry | None = None
        self._placeholders: dict[str, str] = {"reason": "", "minutes": "15"}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> EMSCoreOptionsFlow:
        return EMSCoreOptionsFlow()

    async def _connect(self, data: dict[str, Any], otp: str | None) -> tuple[str | None, str | None]:
        """(refresh_token, None) bei Erfolg, sonst (None, Fehlerschlüssel). "otp" = Code-Schritt zeigen."""
        client = EMSApiClient(
            async_get_clientsession(self.hass), data[CONF_HOST], data[CONF_USERNAME], data[CONF_PASSWORD]
        )
        try:
            await client.health()
            return await client.app_login(otp), None
        except EMSOtpRequired as exc:
            return None, "invalid_otp" if exc.code_given else "otp"
        except EMSAuthError:
            return None, "invalid_auth"
        except EMSRateLimited as exc:
            self._placeholders["minutes"] = str(max(1, -(-(exc.retry_after or 900) // 60)))
            return None, "too_many_attempts"
        except EMSApiError as exc:
            _LOGGER.warning("EMS-Core unter %s nicht erreichbar: %s", data[CONF_HOST], exc)
            self._placeholders["reason"] = str(exc)
            return None, "cannot_connect"
        except Exception:  # noqa: BLE001 - unerwartete Fehler nicht verschlucken, aber sauber melden
            _LOGGER.exception("Unerwarteter Fehler beim Verbinden mit EMS-Core")
            return None, "unknown"

    async def _finish(self, refresh_token: str) -> config_entries.ConfigFlowResult:
        data = {
            CONF_HOST: self._pending[CONF_HOST],
            CONF_USERNAME: self._pending[CONF_USERNAME],
            CONF_REFRESH_TOKEN: refresh_token,
        }
        if self._reauth_entry is not None:
            return self.async_update_reload_and_abort(self._reauth_entry, data=data)
        return self.async_create_entry(title=f"EMS Core ({data[CONF_HOST]})", data=data)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = {**user_input, CONF_HOST: user_input[CONF_HOST].strip().rstrip("/")}
            await self.async_set_unique_id(user_input[CONF_HOST])
            self._abort_if_unique_id_configured()
            self._pending = user_input
            token, error = await self._connect(user_input, None)
            if token:
                return await self._finish(token)
            if error == "otp":
                return await self.async_step_otp()
            errors["base"] = error

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(STEP_USER_SCHEMA, user_input or {}),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    async def async_step_otp(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """2FA aktiv: Code aus der Authenticator-App (oder Wiederherstellungscode)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            token, error = await self._connect(self._pending, user_input[CONF_OTP])
            if token:
                return await self._finish(token)
            errors["base"] = "invalid_otp" if error == "otp" else error
        return self.async_show_form(
            step_id="otp", data_schema=STEP_OTP_SCHEMA, errors=errors,
            description_placeholders=self._placeholders,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> config_entries.ConfigFlowResult:
        """Sitzung widerrufen/abgelaufen oder 2FA neu aktiv: Passwort (+ Code) erneut abfragen."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        self._pending = {CONF_HOST: entry_data[CONF_HOST], CONF_USERNAME: entry_data.get(CONF_USERNAME, "")}
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._pending = {**self._pending, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            token, error = await self._connect(self._pending, None)
            if token:
                return await self._finish(token)
            if error == "otp":
                return await self.async_step_otp()
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={**self._placeholders, "username": self._pending.get(CONF_USERNAME, "")},
        )


class EMSCoreOptionsFlow(config_entries.OptionsFlow):
    """Erweitert: Rohwert je EMS-Gerät als Diagnose-Sensor (alter Geräte-Umfang).
    Energiefluss, Laden, Wärmepumpen, Preis und §14a kommen immer."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get(CONF_DEVICE_VALUES, DEFAULT_DEVICE_VALUES)
        schema = vol.Schema({vol.Required(CONF_DEVICE_VALUES, default=current): bool})
        return self.async_show_form(step_id="init", data_schema=schema)
