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
        if self._token is None:
            await self.login()

        try:
            async with self._session.get(
                f"{self._base_url}{path}", headers=self._auth_headers(), timeout=TIMEOUT
            ) as resp:
                if resp.status == 401:
                    await self.login()
                    async with self._session.get(
                        f"{self._base_url}{path}", headers=self._auth_headers(), timeout=TIMEOUT
                    ) as retry_resp:
                        return await self._json(retry_resp, path)
                return await self._json(resp, path)
        except asyncio.TimeoutError as exc:
            raise EMSApiError(f"{path}: keine Antwort innerhalb von 15 s") from exc
        except aiohttp.ClientError as exc:
            raise EMSApiError(f"EMS-Core nicht erreichbar: {_describe(exc)}") from exc

    @staticmethod
    async def _json(resp: aiohttp.ClientResponse, path: str) -> Any:
        if resp.status == 404:
            raise EMSNotFoundError(f"{path} gibt es in dieser EMS-Version nicht")
        resp.raise_for_status()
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

    async def get_charging_summary(self) -> dict:
        """Energie/Kosten je Ladepunkt und Fahrzeug (EMS ab ems-stack mit /vehicles/summary)."""
        return await self._get("/api/v1/vehicles/summary")


async def _safe_json(resp: aiohttp.ClientResponse) -> dict[str, Any]:
    try:
        body = await resp.json(content_type=None)
    except (ValueError, aiohttp.ClientError):
        return {}
    return body if isinstance(body, dict) else {}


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
