"""DataUpdateCoordinator für EMS-Core.

Ab 0.4 zwei Abrufe alle 30 s:
- /api/v1/integration/state: Energiefluss + Zählerstände, Ladepunkte mit
  Erklärung und Vorgaben, Abfahrten, Wärmepumpen, Preis, §14a, Rechte
- /api/v1/vehicles/summary: Energie/Kosten je Ladepunkt und Fahrzeug
Mit der Option "Rohwerte je EMS-Gerät" zusätzlich /devices und /status.

Älteres EMS ohne /integration/state: nur die Ladeauswertung, mit Warnung.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import EMSApiClient, EMSApiError, EMSAuthError, EMSNotFoundError
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass
class EMSDeviceData:
    """Gerät + zugehöriger Live-Status, nach id zusammengeführt."""

    device: dict[str, Any]
    status: dict[str, Any] | None


@dataclass
class EMSCoreData:
    # Rohwerte je Gerät (nur mit Option device_values)
    devices: dict[str, EMSDeviceData] = field(default_factory=dict)
    # Ladeauswertung: id -> Eintrag aus /vehicles/summary
    charge_points: dict[str, dict[str, Any]] = field(default_factory=dict)
    vehicles: dict[str, dict[str, Any]] = field(default_factory=dict)
    price_ct_kwh: float | None = None
    feedin_ct_kwh: float | None = None
    currency: str = "EUR"
    summary_supported: bool = True
    # /integration/state, None = EMS zu alt
    state: dict[str, Any] | None = None

    # --- bequemer Zugriff auf die Momentaufnahme ---

    def section(self, *path: str) -> Any:
        node: Any = self.state
        for key in path:
            if not isinstance(node, dict):
                return None
            node = node.get(key)
        return node

    @property
    def can_control(self) -> bool:
        return bool(self.section("permissions", "can_control"))

    def point(self, wallbox_id: str) -> dict[str, Any] | None:
        return next((p for p in self.section("charging", "points") or [] if p.get("id") == wallbox_id), None)

    def heatpump(self, device_id: str) -> dict[str, Any] | None:
        return next((h for h in self.section("heatpumps") or [] if h.get("device_id") == device_id), None)

    def price_rule(self, device_id: str) -> dict[str, Any] | None:
        return next((r for r in self.section("price_rules") or [] if r.get("device_id") == device_id), None)

    def departure_vehicle(self, vehicle_id: str) -> dict[str, Any] | None:
        return next((v for v in self.section("departures", "vehicles") or []
                     if v.get("vehicle_id") == vehicle_id), None)

    def state_vehicle(self, vehicle_id: str) -> dict[str, Any] | None:
        """Fahrzeug aus der Momentaufnahme (SoC, Live-Werte, Ladeplan), None bei älterem EMS."""
        return next((v for v in self.section("vehicles") or [] if v.get("id") == vehicle_id), None)

    def departure_item(self, departure_id: str) -> dict[str, Any] | None:
        return next((d for d in self.section("departures", "items") or [] if d.get("id") == departure_id), None)


class EMSCoreCoordinator(DataUpdateCoordinator[EMSCoreData]):
    """Pollt Momentaufnahme + Ladeauswertung, optional die Rohwerte je Gerät."""

    def __init__(self, hass: HomeAssistant, client: EMSApiClient, device_values: bool) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=DEFAULT_SCAN_INTERVAL)
        self.client = client
        self.device_values = device_values
        self._warned_old_ems = False
        self._warned_no_state = False

    async def _summary(self) -> dict[str, Any] | None:
        try:
            return await self.client.get_charging_summary()
        except EMSNotFoundError:
            if not self._warned_old_ems:
                _LOGGER.warning(
                    "EMS-Core kennt /api/v1/vehicles/summary nicht - für Ladepunkte, Fahrzeuge "
                    "und Ladekosten das EMS (ems-stack) aktualisieren"
                )
                self._warned_old_ems = True
            return None

    async def _state(self) -> dict[str, Any] | None:
        try:
            return await self.client.get_state()
        except EMSNotFoundError:
            if not self._warned_no_state:
                _LOGGER.warning(
                    "EMS-Core kennt /api/v1/integration/state nicht - Energiefluss, Wärmepumpen, "
                    "Preis, §14a und Vorgaben fehlen, bis das EMS (ems-stack) aktualisiert ist"
                )
                self._warned_no_state = True
            return None

    async def _devices(self) -> tuple[list, list]:
        if not self.device_values:
            return [], []
        return await asyncio.gather(self.client.get_devices(), self.client.get_status())

    async def _async_update_data(self) -> EMSCoreData:
        try:
            summary, state, (devices, status_list) = await asyncio.gather(
                self._summary(), self._state(), self._devices()
            )
        except EMSAuthError as exc:
            # Sitzung widerrufen/abgelaufen, Passwort geändert oder 2FA neu aktiv:
            # HA zeigt "Erneut anmelden" statt endlos weiter zu pollen.
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except EMSApiError as exc:
            raise UpdateFailed(str(exc)) from exc

        if summary is None and state is None:
            raise UpdateFailed("EMS-Core zu alt: weder /api/v1/integration/state noch "
                               "/api/v1/vehicles/summary vorhanden. EMS aktualisieren.")

        status_by_id = {s["id"]: s for s in status_list}
        data = EMSCoreData(
            devices={d["id"]: EMSDeviceData(device=d, status=status_by_id.get(d["id"])) for d in devices},
            summary_supported=summary is not None,
            state=state,
        )
        if summary is not None:
            data.charge_points = {p["id"]: p for p in summary.get("charge_points") or []}
            data.vehicles = {v["id"]: v for v in summary.get("vehicles") or []}
            data.price_ct_kwh = summary.get("price_ct_kwh")
            data.feedin_ct_kwh = summary.get("feedin_ct_kwh")
            data.currency = summary.get("currency") or "EUR"
        return data
