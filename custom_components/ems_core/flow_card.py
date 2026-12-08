"""Lovelace-Karten: liefert Stromfluss- und Fahrzeugkarte aus, versorgt die
Stromfluss-Karte mit Daten (Fahrzeugkarte: vehicle_card.py).

- Karte: www/ems-energy-flow-card.js, als Frontend-Modul registriert. Damit
  steht "EMS Stromfluss" ohne HACS-Frontend-Repo und ohne Ressource im Dashboard
  in der Kartenauswahl (Typ ``custom:ems-energy-flow-card``).
- ``ems_core/subscribe_energy_flow``: Live-Leistungen aus der Momentaufnahme
  des Coordinators, bei jeder Aktualisierung gepusht (alle 30 s). Keine
  Entity-IDs nötig - umbenannte Sensoren brechen die Karte nicht.
- ``ems_core/energy_summary``: Bilanz mit Energieflüssen für Tag/Monat/Jahr,
  1:1 aus GET /api/v1/energy/summary des EMS (wie die Energie-Ansicht im Web).

Nur lesend: nichts hiervon schreibt ans EMS.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration

from .api import EMSApiError, EMSNotFoundError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

WWW = Path(__file__).parent / "www"
CARD_FILE = WWW / "ems-energy-flow-card.js"
CARD_URL = "/ems_core_static/ems-energy-flow-card.js"
# alle mitgelieferten Karten (Fahrzeugkarte: vehicle_card.py)
CARDS = ("ems-energy-flow-card.js", "ems-vehicle-card.js")

FLOW_FIELDS = ("pv_production_w", "grid_import_w", "grid_export_w", "house_consumption_w",
               "consumer_w", "battery_power_w", "battery_soc_percent")
# Aus der Bilanz nur, was die Karte zeigt (Zeitreihen bleiben im EMS)
SUMMARY_FIELDS = ("period", "start", "end", "has_data", "bucket_count", "totals", "flows", "breakdown", "kpi",
                  "now")


async def async_setup_flow_card(hass: HomeAssistant) -> None:
    from .vehicle_card import ws_subscribe_vehicles

    websocket_api.async_register_command(hass, ws_subscribe_energy_flow)
    websocket_api.async_register_command(hass, ws_energy_summary)
    websocket_api.async_register_command(hass, ws_subscribe_vehicles)
    await _register_frontend(hass)


async def _register_frontend(hass: HomeAssistant) -> None:
    # Ohne Frontend (Tests, Headless-Installationen) gibt es nichts auszuliefern
    if getattr(hass, "http", None) is None or "frontend" not in hass.config.components:
        return
    try:
        from homeassistant.components.frontend import add_extra_js_url
        from homeassistant.components.http import StaticPathConfig

        version = (await async_get_integration(hass, DOMAIN)).version
        await hass.http.async_register_static_paths(
            [StaticPathConfig(f"/ems_core_static/{name}", str(WWW / name), True) for name in CARDS])
        # Version im URL: nach einem Update lädt der Browser die neue Karte
        for name in CARDS:
            add_extra_js_url(hass, f"/ems_core_static/{name}?v={version}")
    except Exception:  # noqa: BLE001 - Karten sind Zugabe, Integration muss trotzdem laufen
        _LOGGER.warning("EMS Core: Lovelace-Karten konnten nicht registriert werden", exc_info=True)


def _coordinator(hass: HomeAssistant, entry_id: str | None):
    coordinators: dict[str, Any] = hass.data.get(DOMAIN, {})
    if entry_id:
        return coordinators.get(entry_id)
    return next(iter(coordinators.values()), None)


def flow_payload(coordinator) -> dict[str, Any]:
    """Live-Werte für die Karte. Fehlende Werte bleiben None ("kein Messwert")."""
    data = coordinator.data
    energy = (data.section("energy") if data is not None else None) or {}
    power = energy.get("power") or {}
    last = getattr(coordinator, "last_update_success_time", None)
    return {
        "available": bool(coordinator.last_update_success and data is not None and data.state is not None),
        "power": {k: power.get(k) for k in FLOW_FIELDS},
        "stale": bool(energy.get("stale")),
        "stale_sources": energy.get("stale_sources") or [],
        "updated_at": last.isoformat() if last else None,
    }


@websocket_api.websocket_command({
    vol.Required("type"): "ems_core/subscribe_energy_flow",
    vol.Optional("entry_id"): str,
})
@callback
def ws_subscribe_energy_flow(hass: HomeAssistant, connection: websocket_api.ActiveConnection,
                             msg: dict[str, Any]) -> None:
    coordinator = _coordinator(hass, msg.get("entry_id"))
    if coordinator is None:
        connection.send_error(msg["id"], "not_found", "Keine EMS-Core-Integration eingerichtet")
        return

    @callback
    def push() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], flow_payload(coordinator)))

    connection.subscriptions[msg["id"]] = coordinator.async_add_listener(push)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command({
    vol.Required("type"): "ems_core/energy_summary",
    vol.Optional("entry_id"): str,
    vol.Optional("period", default="day"): vol.In(["day", "month", "year"]),
    vol.Optional("date"): vol.Match(r"^\d{4}-\d{2}-\d{2}$"),
})
@websocket_api.async_response
async def ws_energy_summary(hass: HomeAssistant, connection: websocket_api.ActiveConnection,
                            msg: dict[str, Any]) -> None:
    coordinator = _coordinator(hass, msg.get("entry_id"))
    if coordinator is None:
        connection.send_error(msg["id"], "not_found", "Keine EMS-Core-Integration eingerichtet")
        return
    try:
        data = await coordinator.client.get_energy_summary(msg["period"], msg.get("date"))
    except EMSNotFoundError:
        connection.send_error(msg["id"], "not_supported", "Diese EMS-Version liefert keine Energie-Bilanz")
        return
    except EMSApiError as exc:
        connection.send_error(msg["id"], "ems_unreachable", str(exc))
        return
    connection.send_result(msg["id"], {k: data.get(k) for k in SUMMARY_FIELDS})
