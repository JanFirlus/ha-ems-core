"""DataUpdateCoordinator für EMS-Core.

Standard: nur die Ladeauswertung (/api/v1/vehicles/summary). Mit der Option
"Alle EMS-Geräte melden" zusätzlich Geräte, Status, Energiefluss und §14a
(alter Umfang).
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
    devices: dict[str, EMSDeviceData] = field(default_factory=dict)
    energyflow: dict[str, Any] = field(default_factory=dict)
    loadmanagement: dict[str, Any] = field(default_factory=dict)
    # Ladeauswertung: id -> Eintrag aus /vehicles/summary
    charge_points: dict[str, dict[str, Any]] = field(default_factory=dict)
    vehicles: dict[str, dict[str, Any]] = field(default_factory=dict)
    price_ct_kwh: float | None = None
    feedin_ct_kwh: float | None = None
    currency: str = "EUR"
    summary_supported: bool = True


class EMSCoreCoordinator(DataUpdateCoordinator[EMSCoreData]):
    """Pollt die Ladeauswertung und optional den alten Geräte-Umfang gebündelt."""

    def __init__(self, hass: HomeAssistant, client: EMSApiClient, include_devices: bool) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=DEFAULT_SCAN_INTERVAL)
        self.client = client
        self.include_devices = include_devices
        self._warned_old_ems = False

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

    async def _devices(self) -> tuple[list, list, dict, dict]:
        return await asyncio.gather(
            self.client.get_devices(),
            self.client.get_status(),
            self.client.get_energyflow(),
            self.client.get_loadmanagement(),
        )

    async def _async_update_data(self) -> EMSCoreData:
        try:
            if self.include_devices:
                summary, (devices, status_list, energyflow, loadmanagement) = await asyncio.gather(
                    self._summary(), self._devices()
                )
            else:
                summary, devices, status_list, energyflow, loadmanagement = await self._summary(), [], [], {}, {}
        except EMSAuthError as exc:
            # Sitzung widerrufen/abgelaufen, Passwort geändert oder 2FA neu aktiv:
            # HA zeigt "Erneut anmelden" statt endlos weiter zu pollen.
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except EMSApiError as exc:
            raise UpdateFailed(str(exc)) from exc

        if summary is None and not self.include_devices:
            raise UpdateFailed(
                "EMS-Core zu alt: /api/v1/vehicles/summary fehlt. EMS aktualisieren oder in den "
                "Optionen 'Alle EMS-Geräte melden' einschalten."
            )

        status_by_id = {s["id"]: s for s in status_list}
        data = EMSCoreData(
            devices={d["id"]: EMSDeviceData(device=d, status=status_by_id.get(d["id"])) for d in devices},
            energyflow=energyflow,
            loadmanagement=loadmanagement,
            summary_supported=summary is not None,
        )
        if summary is not None:
            data.charge_points = {p["id"]: p for p in summary.get("charge_points") or []}
            data.vehicles = {v["id"]: v for v in summary.get("vehicles") or []}
            data.price_ct_kwh = summary.get("price_ct_kwh")
            data.feedin_ct_kwh = summary.get("feedin_ct_kwh")
            data.currency = summary.get("currency") or "EUR"
        return data
