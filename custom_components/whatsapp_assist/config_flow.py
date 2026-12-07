"""Config flow: the user pastes the Meta values in the Home Assistant UI (nothing is stored in YAML)."""
from __future__ import annotations

import secrets

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import parse_senders
from .const import (
    CONF_ACCESS_TOKEN, CONF_AGENT_ID, CONF_APP_SECRET, CONF_EXTRA_PROMPT, CONF_FALLBACK_AGENT_ID,
    CONF_GRAPH_VERSION, CONF_LANGUAGE, CONF_PHONE_NUMBER_ID, CONF_SENDERS, CONF_SESSION_MINUTES,
    CONF_TEMPLATE_LANGUAGE, CONF_TEMPLATE_NAME, CONF_VERIFY_TOKEN, DEFAULT_GRAPH_VERSION, DEFAULT_SESSION_MINUTES,
    DEFAULT_TEMPLATE_NAME, DOMAIN, WEBHOOK_PATH,
)

SECRET = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
AGENT = selector.EntitySelector(selector.EntitySelectorConfig(domain="conversation"))
MULTI = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
LANG = selector.LanguageSelector(selector.LanguageSelectorConfig())


async def _check(hass, data) -> tuple[str | None, str | None]:
    """Ask Meta for the phone number -> proves token + id. Returns (error, display name)."""
    pid = str(data.get(CONF_PHONE_NUMBER_ID, "")).strip()
    if not pid.isdigit():
        return "auth", None
    url = f"https://graph.facebook.com/{data.get(CONF_GRAPH_VERSION) or DEFAULT_GRAPH_VERSION}/{pid}"
    try:
        async with async_get_clientsession(hass).get(
                url, params={"fields": "display_phone_number,verified_name"},
                headers={"Authorization": f"Bearer {data[CONF_ACCESS_TOKEN]}"}, timeout=20) as r:
            js = await r.json(content_type=None)
            if r.status != 200:
                return "auth", None
            return None, f"{js.get('verified_name', '')} {js.get('display_phone_number', '')}".strip()
    except Exception:  # noqa: BLE001
        return "cannot_connect", None


def _senders_error(text: str) -> str | None:
    good, bad = parse_senders(text)
    if bad or not good:
        return "senders"
    return None


def _find_agents(hass, words: tuple[str, ...]) -> list[str]:
    """Conversation entities whose id contains one of the words (used to suggest Gemini agents)."""
    return [eid for eid in sorted(hass.states.async_entity_ids("conversation")) if any(w in eid for w in words)]


def _suggest(value):
    return {"suggested_value": value} if value else {}


class WhatsAppAssistFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            user_input[CONF_PHONE_NUMBER_ID] = str(user_input[CONF_PHONE_NUMBER_ID]).strip()
            if err := _senders_error(user_input.get(CONF_SENDERS, "")):
                errors[CONF_SENDERS] = err
            elif len(user_input.get(CONF_VERIFY_TOKEN, "")) < 16:
                errors[CONF_VERIFY_TOKEN] = "verify_token"
            else:
                err, name = await _check(self.hass, user_input)
                if err:
                    errors["base"] = err
                else:
                    await self.async_set_unique_id(user_input[CONF_PHONE_NUMBER_ID])
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title=f"WhatsApp {name}", data=user_input)
        gemini = _find_agents(self.hass, ("google", "gemini"))
        schema = vol.Schema({
            vol.Required(CONF_PHONE_NUMBER_ID): str,
            vol.Required(CONF_ACCESS_TOKEN): SECRET,
            vol.Required(CONF_APP_SECRET): SECRET,
            vol.Required(CONF_VERIFY_TOKEN, default=secrets.token_urlsafe(24)): str,
            vol.Required(CONF_SENDERS): MULTI,
            vol.Optional(CONF_AGENT_ID, description=_suggest(gemini[0] if gemini else None)): AGENT,
            # optional: a second Gemini agent (another model, same free API key) if one exists
            vol.Optional(CONF_FALLBACK_AGENT_ID, description=_suggest(gemini[1] if len(gemini) > 1 else None)): AGENT,
            vol.Optional(CONF_LANGUAGE, default=self.hass.config.language or "en"): LANG,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors,
                                    description_placeholders={"webhook_path": WEBHOOK_PATH})

    @staticmethod
    @callback
    def async_get_options_flow(entry):
        return WhatsAppAssistOptions()


class WhatsAppAssistOptions(config_entries.OptionsFlow):
    """Change senders / agents / language / alerts (and optionally a new token) without re-adding."""

    async def async_step_init(self, user_input=None):
        cur = {**self.config_entry.data, **self.config_entry.options}
        errors = {}
        if user_input is not None:
            for key in (CONF_ACCESS_TOKEN, CONF_APP_SECRET):
                if not user_input.get(key):
                    user_input.pop(key, None)
            for key in (CONF_AGENT_ID, CONF_FALLBACK_AGENT_ID, CONF_EXTRA_PROMPT, CONF_TEMPLATE_LANGUAGE):
                user_input.setdefault(key, "")  # a field the user cleared must really be cleared
            if err := _senders_error(user_input.get(CONF_SENDERS, "")):
                errors[CONF_SENDERS] = err
            else:
                merged = {**cur, **user_input}
                err, _ = await _check(self.hass, merged)
                if err:
                    errors["base"] = err
                else:
                    return self.async_create_entry(data={**self.config_entry.options, **user_input})

        def opt(key, default=None):
            val = cur.get(key, default)
            return {"suggested_value": val} if val not in (None, "") else {}

        schema = vol.Schema({
            vol.Required(CONF_SENDERS, default=cur.get(CONF_SENDERS, "")): MULTI,
            vol.Optional(CONF_AGENT_ID, description=opt(CONF_AGENT_ID)): AGENT,
            vol.Optional(CONF_FALLBACK_AGENT_ID, description=opt(CONF_FALLBACK_AGENT_ID)): AGENT,
            vol.Optional(CONF_LANGUAGE, default=cur.get(CONF_LANGUAGE) or self.hass.config.language or "en"): LANG,
            vol.Optional(CONF_SESSION_MINUTES, default=cur.get(CONF_SESSION_MINUTES, DEFAULT_SESSION_MINUTES)):
                vol.All(vol.Coerce(int), vol.Range(1, 1440)),
            vol.Optional(CONF_EXTRA_PROMPT, description=opt(CONF_EXTRA_PROMPT)): MULTI,
            vol.Optional(CONF_TEMPLATE_NAME, default=cur.get(CONF_TEMPLATE_NAME, DEFAULT_TEMPLATE_NAME)): str,
            vol.Optional(CONF_TEMPLATE_LANGUAGE, description=opt(CONF_TEMPLATE_LANGUAGE)): str,
            vol.Optional(CONF_GRAPH_VERSION, default=cur.get(CONF_GRAPH_VERSION, DEFAULT_GRAPH_VERSION)): str,
            vol.Optional(CONF_ACCESS_TOKEN): SECRET,
            vol.Optional(CONF_APP_SECRET): SECRET,
        })
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
