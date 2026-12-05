"""Reparatur: alte Geräte-Entities (bis 0.3) nach Bestätigung entfernen.

Die Integration löscht nichts von selbst. Ohne die Option "Rohwerte je
EMS-Gerät" zeigt HA unter Einstellungen -> Reparaturen, welche alten
Entities es noch gibt; erst "Absenden" entfernt sie aus der Registry.
Wer sie behalten will, schaltet stattdessen die Option ein.
"""
from __future__ import annotations

from typing import Any

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er


class ObsoleteEntitiesFlow(RepairsFlow):
    def __init__(self, entry_id: str | None) -> None:
        self._entry_id = entry_id

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> data_entry_flow.FlowResult:
        from . import obsolete_entities

        entry = self.hass.config_entries.async_get_entry(self._entry_id) if self._entry_id else None
        if user_input is not None:
            if entry is not None:
                registry = er.async_get(self.hass)
                for reg in obsolete_entities(self.hass, entry):
                    registry.async_remove(reg.entity_id)
            return self.async_create_entry(data={})
        old = sorted(r.entity_id for r in obsolete_entities(self.hass, entry)) if entry else []
        names = ", ".join(old[:15]) + (" …" if len(old) > 15 else "")
        return self.async_show_form(step_id="confirm",
                                    description_placeholders={"count": str(len(old)), "entities": names})


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None) -> RepairsFlow:
    return ObsoleteEntitiesFlow((data or {}).get("entry_id"))
