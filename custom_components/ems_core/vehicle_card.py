"""Fahrzeugkarte für Lovelace (www/ems-vehicle-card.js): Daten per Websocket.

``ems_core/subscribe_vehicles`` schickt bei jeder Aktualisierung des
Coordinators (alle 30 s) je Fahrzeug, was die Karte zeigt: Ladestand,
Reichweite, km-Stand, Verbrauch, wie lange der Akku reicht, Top-Ladeempfehlung,
Status, Ladepunkt, Leistung, Ladeplan mit Fenstern, nächste Abfahrt, aktueller
Ladevorgang. Dazu die Preisslots für den Zeitstrahl.
Keine Entity-IDs nötig. Nur lesend.

Quelle: Block ``vehicles`` der Momentaufnahme; Energie/Kosten aus
/vehicles/summary. Ein älteres EMS ohne den Block liefert nur, was die
Ladeauswertung und die Abfahrten hergeben (ohne Ladeplan).
"""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .flow_card import _coordinator

STATE_FIELDS = (
    "id", "name", "enabled", "battery_kwh", "soc_percent", "soc_source", "range_km", "odometer_km",
    "car_target_soc", "car_charging_state", "car_plug_connected", "car_remaining_minutes", "car_data_at",
    "car_error", "api_provider", "connected", "charge_point_id", "charge_point_name", "power_w", "mode",
    "mode_label", "state", "state_label", "explanation", "paused", "next_departure", "plan",
    # Reichweite & Ladeempfehlung (ems-stack ab PR 148/149), ältere EMS: None
    "range_estimate_km", "range_full_km", "consumption_kwh_100km", "consumption_source", "daily_km",
    "km_per_kwh",  # ab ems-stack PR 153
    "lasts_until", "lasts_days", "recommendation",
)


def _session(item: dict[str, Any] | None) -> dict[str, Any] | None:
    s = (item or {}).get("current_session")
    if not isinstance(s, dict):
        return None
    return {k: s.get(k) for k in ("started_at", "energy_kwh", "cost_eur", "pv_kwh", "grid_kwh")}


def _from_summary(item: dict[str, Any], dep: dict[str, Any] | None) -> dict[str, Any]:
    """Älteres EMS: Fahrzeug nur aus der Ladeauswertung + Abfahrten."""
    out = {k: None for k in STATE_FIELDS}
    out.update(
        id=item.get("id"), name=item.get("name"), enabled=item.get("enabled", True),
        soc_percent=item.get("soc_percent"), soc_source=item.get("soc_source"),
        connected=bool(item.get("charge_point_id")), charge_point_id=item.get("charge_point_id"),
        charge_point_name=item.get("charge_point_name"), power_w=item.get("power_w"),
        state="charging" if item.get("charging") else None,
        state_label="Lädt" if item.get("charging") else None, paused=False,
    )
    if dep and dep.get("next_at"):
        out["next_departure"] = {"at": dep["next_at"], "target_soc": dep.get("next_target_soc"),
                                 "departure_id": dep.get("next_departure_id")}
    return out


def vehicles_payload(coordinator) -> dict[str, Any]:
    data = coordinator.data
    last = getattr(coordinator, "last_update_success_time", None)
    vehicles: list[dict[str, Any]] = []
    plan_supported = False
    if data is not None:
        state_vehicles = data.section("vehicles") if data.state is not None else None
        if isinstance(state_vehicles, list):
            plan_supported = True
            for v in state_vehicles:
                item = {k: v.get(k) for k in STATE_FIELDS}
                summary = data.vehicles.get(v.get("id"))
                item["session"] = _session(summary)
                item["energy_total_kwh"] = (summary or {}).get("energy_total_kwh")
                vehicles.append(item)
        else:
            for vid, summary in data.vehicles.items():
                item = _from_summary(summary, data.departure_vehicle(vid))
                item["session"] = _session(summary)
                item["energy_total_kwh"] = summary.get("energy_total_kwh")
                vehicles.append(item)
    price = (data.section("price") if data is not None and data.state is not None else None) or {}
    return {
        "available": bool(coordinator.last_update_success and data is not None),
        "plan_supported": plan_supported,
        "vehicles": vehicles,
        "currency": data.currency if data is not None else "EUR",
        "price": {"current_ct_kwh": price.get("current_ct_kwh"), "slots": price.get("slots") or []},
        "updated_at": last.isoformat() if last else None,
    }


@websocket_api.websocket_command({
    vol.Required("type"): "ems_core/subscribe_vehicles",
    vol.Optional("entry_id"): str,
})
@callback
def ws_subscribe_vehicles(hass: HomeAssistant, connection: websocket_api.ActiveConnection,
                          msg: dict[str, Any]) -> None:
    coordinator = _coordinator(hass, msg.get("entry_id"))
    if coordinator is None:
        connection.send_error(msg["id"], "not_found", "Keine EMS-Core-Integration eingerichtet")
        return

    @callback
    def push() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], vehicles_payload(coordinator)))

    connection.subscriptions[msg["id"]] = coordinator.async_add_listener(push)
    connection.send_result(msg["id"])
    push()
