"""Dünner async HTTP-Client für die EMS-Core-API."""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

TIMEOUT = aiohttp.ClientTimeout(total=15)
HEALTH_TIMEOUT = aiohttp.ClientTimeout(total=10)


class EMSApiError(Exception):
    """Allgemeiner Fehler beim Zugriff auf die EMS-Core-API."""


class EMSAuthError(EMSApiError):
    """Login fehlgeschlagen (falsche Zugangsdaten, Sitzung widerrufen/abgelaufen)."""


class EMSOtpRequired(EMSAuthError):
    """2FA ist aktiv: Code fehlt oder ist falsch (401 + otp_required)."""

    def __init__(self, message: str, code_given: bool) -> None:
        super().__init__(message)
        self.code_given = code_given


class EMSRateLimited(EMSApiError):
    """Zu viele Fehlversuche, das EMS sperrt den Login vorübergehend (429)."""

    def __init__(self, message: str, retry_after: int | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class EMSNotFoundError(EMSApiError):
    """Endpoint gibt es in dieser EMS-Version (noch) nicht."""


class EMSRejected(EMSApiError):
    """Das EMS lehnt eine Vorgabe ab (403 fehlende Rechte, 404, 409, 422 ungültig).
    Die Meldung ist der Grund aus dem EMS (detail), auf Deutsch."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


DEVICE_NAME = "Home Assistant"


class EMSApiClient:
    """Kapselt Login, Token-Refresh und GET-Zugriffe auf EMS-Core.

    Zwei Anmeldewege:
    - Refresh-Sitzung (ab 0.3, Standard): einmal /auth/app-login mit Passwort
      und ggf. 2FA-Code, danach nur noch /auth/refresh mit dem Refresh-Token.
      Das Passwort wird nicht gespeichert, die Sitzung erscheint im EMS unter
      "Mein Konto -> Angemeldete Apps" als "Home Assistant" und läuft gleitend
      weiter, solange HA sie nutzt. Funktioniert auch mit aktiver 2FA.
    - Passwort (Einträge bis 0.2): /auth/login bei jedem Ablauf. Geht nicht
      mit 2FA - dann fordert HA eine erneute Anmeldung an.

    Abgelaufene Access-Tokens (Default 30 min) werden reaktiv erneuert: bei
    401 einmal neu anmelden und die Anfrage wiederholen.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        username: str | None = None,
        password: str | None = None,
        refresh_token: str | None = None,
    ) -> None:
        self._session = session
        self._base_url = host.rstrip("/")
        self._username = username
        self._password = password
        self.refresh_token = refresh_token
        self._token: str | None = None

    async def health(self) -> None:
        """Wirft EMSApiError mit dem Grund, wenn das EMS nicht antwortet."""
        try:
            async with self._session.get(f"{self._base_url}/api/v1/health", timeout=HEALTH_TIMEOUT) as resp:
                if resp.status != 200:
                    raise EMSApiError(f"/api/v1/health antwortet HTTP {resp.status}")
        except asyncio.TimeoutError as exc:
            raise EMSApiError("keine Antwort innerhalb von 10 s") from exc
        except aiohttp.ClientError as exc:
            raise EMSApiError(_describe(exc)) from exc

    async def _post_auth(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self._session.post(f"{self._base_url}{path}", json=payload, timeout=TIMEOUT) as resp:
                if resp.status == 401:
                    body = await _safe_json(resp)
                    if body.get("otp_required") or resp.headers.get("X-EMS-OTP") == "required":
                        raise EMSOtpRequired(
                            body.get("detail") or "Bestätigungscode erforderlich",
                            code_given=bool(payload.get("otp")),
                        )
                    raise EMSAuthError(body.get("detail") or "Anmeldung abgelehnt")
                if resp.status == 429:
                    body = await _safe_json(resp)
                    retry = resp.headers.get("Retry-After")
                    raise EMSRateLimited(
                        body.get("detail") or "Zu viele Fehlversuche",
                        int(retry) if retry and retry.isdigit() else None,
                    )
                resp.raise_for_status()
                return await resp.json()
        except asyncio.TimeoutError as exc:
            raise EMSApiError("keine Antwort innerhalb von 15 s") from exc
        except aiohttp.ClientError as exc:
            raise EMSApiError(_describe(exc)) from exc

    async def app_login(self, otp: str | None = None) -> str:
        """Neue Refresh-Sitzung anlegen (Passwort + ggf. 2FA-Code), gibt den Refresh-Token zurück."""
        payload: dict[str, Any] = {
            "username": self._username,
            "password": self._password,
            "device_name": DEVICE_NAME,
        }
        if otp:
            payload["otp"] = otp.strip()
        data = await self._post_auth("/api/v1/auth/app-login", payload)
        self._token = data["access_token"]
        self.refresh_token = data["refresh_token"]
        return self.refresh_token

    async def login(self) -> None:
        """Access-Token holen: per Refresh-Sitzung, sonst per Passwort (alte Einträge)."""
        if self.refresh_token:
            data = await self._post_auth("/api/v1/auth/refresh", {"refresh_token": self.refresh_token})
        else:
            data = await self._post_auth(
                "/api/v1/auth/login", {"username": self._username, "password": self._password}
            )
        self._token = data["access_token"]

    async def _get(self, path: str) -> Any:
        return await self._request("GET", path)

    async def _request(self, method: str, path: str, payload: Any = None,
                       timeout: aiohttp.ClientTimeout | None = None) -> Any:
        if self._token is None:
            await self.login()

        kwargs: dict[str, Any] = {"timeout": timeout or TIMEOUT}
        if payload is not None:
            kwargs["json"] = payload
        url = f"{self._base_url}{path}"
        try:
            async with self._session.request(method, url, headers=self._auth_headers(), **kwargs) as resp:
                if resp.status == 401:
                    await self.login()
                    async with self._session.request(
                        method, url, headers=self._auth_headers(), **kwargs
                    ) as retry_resp:
                        return await self._json(retry_resp, path, method)
                return await self._json(resp, path, method)
        except asyncio.TimeoutError as exc:
            secs = int((timeout or TIMEOUT).total or 15)
            raise EMSApiError(f"{path}: keine Antwort innerhalb von {secs} s") from exc
        except aiohttp.ClientError as exc:
            raise EMSApiError(f"EMS-Core nicht erreichbar: {_describe(exc)}") from exc

    @staticmethod
    async def _json(resp: aiohttp.ClientResponse, path: str, method: str = "GET") -> Any:
        if method == "GET" and resp.status == 404:
            raise EMSNotFoundError(f"{path} gibt es in dieser EMS-Version nicht")
        if method != "GET" and resp.status in (403, 404, 405, 409, 422):
            body = await _safe_json(resp)
            raise EMSRejected(_detail(body) or f"EMS lehnt ab (HTTP {resp.status})", resp.status)
        resp.raise_for_status()
        if resp.status == 204:
            return None
        return await resp.json()

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    async def get_devices(self) -> list[dict]:
        return await self._get("/api/v1/devices")

    async def get_status(self) -> list[dict]:
        return await self._get("/api/v1/status")

    async def get_energyflow(self) -> dict:
        return await self._get("/api/v1/energyflow/status")

    async def get_loadmanagement(self) -> dict:
        return await self._get("/api/v1/loadmanagement/status")

    async def get_energy_summary(self, period: str = "day", date: str | None = None) -> dict:
        """Bilanz mit Energieflüssen (Sankey) für Tag/Monat/Jahr, wie die Energie-Ansicht im Web."""
        query = f"period={period}" + (f"&date={date}" if date else "")
        return await self._get(f"/api/v1/energy/summary?{query}")

    async def get_state(self) -> dict:
        """Momentaufnahme für HA (ems-stack ab /api/v1/integration/state)."""
        return await self._get("/api/v1/integration/state")

    # --- Vorgaben: nur über EMS-Endpunkte, das EMS entscheidet und prüft Rechte ---

    async def patch_charge_point(self, wallbox_id: str, **fields: Any) -> None:
        await self._request("PATCH", f"/api/v1/charging/points/{wallbox_id}", fields)

    async def pause_charge_point(self, wallbox_id: str, until: str = "unplug") -> None:
        """Laden pausieren (ems-stack ab PR #98), jeder Zugang darf das."""
        await self._request("POST", f"/api/v1/charging/points/{wallbox_id}/pause", {"until": until})

    async def resume_charge_point(self, wallbox_id: str) -> None:
        await self._request("POST", f"/api/v1/charging/points/{wallbox_id}/resume", {})

    async def set_plan_priority(self, **fields: Any) -> None:
        await self._request("PUT", "/api/v1/charging/plan-priority", fields)

    async def set_price_rule_enabled(self, device_id: str, enabled: bool) -> None:
        await self._request("PATCH", f"/api/v1/price-control/rules/{device_id}", {"enabled": enabled})

    async def create_departure(self, payload: dict[str, Any]) -> None:
        await self._request("POST", "/api/v1/departures", payload)

    async def update_departure(self, departure_id: str, payload: dict[str, Any]) -> None:
        await self._request("PUT", f"/api/v1/departures/{departure_id}", payload)

    async def voice_text(self, text: str, conversation_id: str | None = None) -> dict[str, Any]:
        """Satz ans EMS: Befehle führt das EMS aus, Fragen beantwortet es (ggf. KI-Assistent)."""
        return await self._request("POST", "/api/v1/integration/voice/text",
                                   {"text": text, "conversation_id": conversation_id},
                                   timeout=aiohttp.ClientTimeout(total=60))

    async def set_vehicle_target_soc(self, vehicle_id: str, percent: int) -> None:
        """Ladelimit im Auto (nur mit Hersteller-Zugang im EMS, Stufen laut car_target_soc_options)."""
        await self._request("PUT", f"/api/v1/vehicles/{vehicle_id}/target-soc", {"target_soc_percent": int(percent)})

    async def start_14a_test(self, minutes: int = 30, limit_w: float | None = None) -> None:
        """§14a-Test-Begrenzung im EMS (nur verschärfend, läuft ab; ems-stack ab /api/v1/grid14a)."""
        payload: dict[str, Any] = {"mode": "manual", "minutes": minutes}
        if limit_w:
            payload["limit_w"] = limit_w
        await self._request("POST", "/api/v1/grid14a/test", payload)

    async def stop_14a_test(self) -> None:
        await self._request("DELETE", "/api/v1/grid14a/test")

    @property
    def base_url(self) -> str:
        return self._base_url

    async def create_app_session(self, device_name: str) -> dict[str, Any]:
        """Eigene Anmeldung für ein weiteres Gerät desselben Kontos (z. B. ESPHome-Display),
        ohne Passwort. ems-stack ab /auth/me/app-sessions (POST), sonst EMSRejected 404/405."""
        return await self._request("POST", "/api/v1/auth/me/app-sessions", {"device_name": device_name})

    async def revoke_app_session(self, session_id: str) -> None:
        await self._request("DELETE", f"/api/v1/auth/me/app-sessions/{session_id}")

    async def get_charging_summary(self) -> dict:
        """Energie/Kosten je Ladepunkt und Fahrzeug (EMS ab ems-stack mit /vehicles/summary)."""
        return await self._get("/api/v1/vehicles/summary")


async def _safe_json(resp: aiohttp.ClientResponse) -> dict[str, Any]:
    try:
        body = await resp.json(content_type=None)
    except (ValueError, aiohttp.ClientError):
        return {}
    return body if isinstance(body, dict) else {}


def _detail(body: dict[str, Any]) -> str | None:
    """FastAPI: detail ist Text oder (Validierung) eine Liste von Fehlern."""
    detail = body.get("detail")
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list) and detail:
        first = detail[0]
        if isinstance(first, dict):
            loc = ".".join(str(x) for x in first.get("loc", [])[1:])
            return f"{loc}: {first.get('msg')}" if loc else str(first.get("msg"))
    return None


def _describe(exc: aiohttp.ClientError) -> str:
    """Kurzer, verständlicher Grund für die Fehlermeldung im Einrichtungsdialog."""
    if isinstance(exc, aiohttp.ClientConnectorError):
        os_err = getattr(exc, "os_error", None)
        text = str(os_err or exc)
        if "Name or service not known" in text or "nodename nor servname" in text or "Temporary failure in name resolution" in text:
            return f"Name {exc.host} nicht auflösbar - IP-Adresse statt Hostname eintragen"
        if "Connection refused" in text or "Connect call failed" in text:
            return f"{exc.host}:{exc.port} lehnt ab - läuft ems-core und stimmt der Port?"
        return text
    if isinstance(exc, aiohttp.ClientResponseError):
        return f"HTTP {exc.status} von {exc.request_info.real_url.path}"
    return str(exc) or type(exc).__name__
