"""One notification target per allowed person: pick "WhatsApp <name>" in any automation, like a phone."""
from __future__ import annotations

from homeassistant.components.notify import NotifyEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    rt = hass.data[DOMAIN]["rt"]
    people = sorted(set(rt.senders.values()))
    wanted = {f"{entry.entry_id}-{person}" for person in people}
    # people removed from the allowed list: remove their old targets
    ent_reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if ent.domain == "notify" and ent.unique_id not in wanted:
            ent_reg.async_remove(ent.entity_id)
    async_add_entities(WhatsAppPersonNotify(hass, entry, person) for person in people)


class WhatsAppPersonNotify(NotifyEntity):
    _attr_icon = "mdi:whatsapp"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, person: str) -> None:
        self._person = person
        st = hass.states.get(person)
        name = (st.attributes.get("friendly_name") if st else None) or person.split(".", 1)[-1].replace("_", " ").title()
        self._attr_name = f"WhatsApp {name}"
        self._attr_unique_id = f"{entry.entry_id}-{person}"

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        from . import send_alert  # noqa: PLC0415 - avoid a circular import at load time

        rt = self.hass.data.get(DOMAIN, {}).get("rt")
        if rt is None:
            raise HomeAssistantError("WhatsApp Assist Bridge is not set up")
        to = {p: n for n, p in rt.senders.items()}.get(self._person)
        if not to:
            raise HomeAssistantError(f"{self._person} is no longer on the allowed list")
        await send_alert(self.hass, rt, to, (title or "").strip(), (message or "").strip())
