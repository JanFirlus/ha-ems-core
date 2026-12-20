"""Gesprächsagent „EMS“ für Home Assistant Assist.

In der Assist-Pipeline als Gesprächsagent wählen: jeder erkannte Satz geht ans
EMS (POST /api/v1/integration/voice/text). Das EMS führt Befehle selbst aus
(Ladeziel, Lademodus, Pause), beantwortet einfache Fragen aus seinen Daten und
alles andere mit seinem KI-Assistenten. Spracherkennung und Sprachausgabe
bleiben in Home Assistant (z. B. Whisper und Piper).
"""
from __future__ import annotations

import logging
from typing import Literal

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import EMSApiError, EMSRejected
from .const import DOMAIN
from .coordinator import EMSCoreCoordinator
from .entity import hub_device_info

_LOGGER = logging.getLogger(__name__)
MAX_CONVERSATIONS = 50


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: EMSCoreCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([EMSConversationAgent(coordinator, entry)])


class EMSConversationAgent(conversation.ConversationEntity):
    """Sätze ans EMS weiterreichen."""

    _attr_has_entity_name = True
    _attr_name = "EMS"
    _attr_icon = "mdi:home-lightning-bolt"

    def __init__(self, coordinator: EMSCoreCoordinator, entry: ConfigEntry) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_conversation"
        self._attr_device_info = hub_device_info(entry)
        # HA-Gespräch -> Gespräch des EMS-Assistenten (Rückfragen behalten Zusammenhang)
        self._ems_conversations: dict[str, str] = {}

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return ["de"]

    async def async_process(self, user_input: conversation.ConversationInput) -> conversation.ConversationResult:
        response = intent.IntentResponse(language=user_input.language)
        ha_conv = user_input.conversation_id
        try:
            result = await self._coordinator.client.voice_text(
                user_input.text, self._ems_conversations.get(ha_conv) if ha_conv else None)
        except EMSRejected as exc:
            response.async_set_speech(f"Das EMS lehnt ab: {exc}")
        except EMSApiError as exc:
            _LOGGER.warning("EMS-Gesprächsagent: %s", exc)
            response.async_set_speech("Das EMS ist gerade nicht erreichbar.")
        else:
            response.async_set_speech(result.get("reply") or "Keine Antwort vom EMS.")
            if ha_conv and result.get("conversation_id"):
                self._ems_conversations[ha_conv] = result["conversation_id"]
                while len(self._ems_conversations) > MAX_CONVERSATIONS:
                    self._ems_conversations.pop(next(iter(self._ems_conversations)))
            if result.get("action"):
                await self._coordinator.async_request_refresh()
        return conversation.ConversationResult(response=response, conversation_id=ha_conv)
