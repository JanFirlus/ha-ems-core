"""ESPHome-Displays: Anmeldung am EMS mit dem in Home Assistant hinterlegten Zugang.

Das Display (esphome/ in diesem Repo) holt seine Daten direkt beim EMS, nicht
über Home Assistant. Anmelden muss es sich trotzdem nicht selbst: es ruft beim
Start die Aktion ems_core.display_login auf und bekommt die EMS-Adresse und
eine eigene Refresh-Sitzung desselben EMS-Kontos zurück. Ein Passwort braucht
es dafür nicht, Home Assistant speichert auch keins (seit 0.3).

- Die Sitzung legt das EMS an (POST /api/v1/auth/me/app-sessions). Sie steht
  dort unter „Mein Konto → Angemeldete Apps“ mit dem Namen des Displays und
  lässt sich einzeln widerrufen. Das Display hat genau die Rechte des Zugangs,
  mit dem Home Assistant angemeldet ist, nie mehr.
- Meldet sich dasselbe Display erneut an (neu geflasht, Sitzung widerrufen),
  widerruft HA seine vorige Sitzung, damit sich keine Einträge sammeln.
- Aufrufen dürfen nur ESPHome-Geräte, denen in Home Assistant „Aktionen
  ausführen“ erlaubt wurde (ESPHome-Integration → Gerät → Konfigurieren).
"""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store

from .api import EMSApiError, EMSRejected
from .const import DOMAIN, SERVICE_DISPLAY_LOGIN

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.displays"
STORAGE_VERSION = 1

DISPLAY_LOGIN_SCHEMA = vol.Schema({
    vol.Required("name"): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=60)),
    vol.Optional("config_entry_id"): cv.string,
})


def _coordinator(hass: HomeAssistant, entry_id: str | None):
    loaded = hass.data.get(DOMAIN, {})
    if entry_id:
        if entry_id not in loaded:
            raise ServiceValidationError(f"EMS-Core-Eintrag {entry_id} ist nicht geladen")
        return entry_id, loaded[entry_id]
    if not loaded:
        raise ServiceValidationError("EMS-Core-Integration ist nicht eingerichtet oder nicht geladen")
    # mehrere EMS: das zuerst eingerichtete, sonst config_entry_id angeben
    entry_id = next(iter(loaded))
    return entry_id, loaded[entry_id]


async def async_setup_display_login(hass: HomeAssistant) -> None:
    store: Store[dict[str, dict[str, str]]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)

    async def _display_login(call: ServiceCall) -> ServiceResponse:
        name: str = call.data["name"]
        entry_id, coordinator = _coordinator(hass, call.data.get("config_entry_id"))
        client = coordinator.client
        known = await store.async_load() or {}
        sessions = known.setdefault(entry_id, {})

        old = sessions.get(name)
        if old:
            try:
                await client.revoke_app_session(old)
            except EMSRejected:
                pass  # schon widerrufen oder abgelaufen
            except EMSApiError as exc:
                _LOGGER.debug("Alte Display-Sitzung %s nicht widerrufen: %s", name, exc)
        try:
            created = await client.create_app_session(name)
        except EMSRejected as exc:
            if exc.status in (404, 405):
                raise HomeAssistantError(
                    "Dieses EMS kann noch keine Displays anmelden - bitte EMS aktualisieren") from exc
            raise HomeAssistantError(f"EMS lehnt die Anmeldung ab: {exc}") from exc
        except EMSApiError as exc:
            raise HomeAssistantError(f"EMS nicht erreichbar: {exc}") from exc

        sessions[name] = created["id"]
        await store.async_save(known)
        _LOGGER.info("EMS-Display „%s“ angemeldet", name)
        return {
            "url": client.base_url,
            "refresh_token": created["refresh_token"],
            "name": created.get("device_name", name),
        }

    hass.services.async_register(
        DOMAIN, SERVICE_DISPLAY_LOGIN, _display_login,
        schema=DISPLAY_LOGIN_SCHEMA, supports_response=SupportsResponse.ONLY,
    )

