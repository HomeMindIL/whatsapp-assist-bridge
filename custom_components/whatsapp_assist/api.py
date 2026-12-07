"""Small WhatsApp Cloud API (Meta Graph API) helpers, shared by the setup form and the integration."""
from __future__ import annotations

import json

from aiohttp import ClientSession

from homeassistant.exceptions import HomeAssistantError

GRAPH = "https://graph.facebook.com"


async def graph(session: ClientSession, version: str, token: str, method: str, path: str,
                payload: dict | None = None, params: dict | None = None) -> dict:
    """One Graph API call. The token is sent only to graph.facebook.com and is never logged."""
    async with session.request(method, f"{GRAPH}/{version}/{path}", json=payload, params=params,
                               headers={"Authorization": f"Bearer {token}"}, timeout=30) as r:
        body = await r.text()
        if r.status >= 400:
            raise HomeAssistantError(f"WhatsApp API error {r.status}: {body[:400]}")
        return json.loads(body or "{}")


async def register_number(session: ClientSession, version: str, token: str, phone_number_id: str, pin: str) -> dict:
    """Register the business number on the Cloud API with its 6-digit two-step verification PIN."""
    return await graph(session, version, token, "POST", f"{phone_number_id}/register",
                       {"messaging_product": "whatsapp", "pin": str(pin)})


async def subscribe_app(session: ClientSession, version: str, token: str, waba_id: str) -> dict:
    """Subscribe the Meta app to the WhatsApp Business Account, so Meta delivers incoming messages."""
    return await graph(session, version, token, "POST", f"{waba_id}/subscribed_apps", {})


async def ensure_template(session: ClientSession, version: str, token: str, waba_id: str, name: str,
                          language: str, body: str, example: str) -> str:
    """Create the alert template if no template with this name exists yet.

    Returns 'exists:<STATUS>' or 'created:<STATUS>'. Never creates a second copy (a rejected or pending
    template with the same name counts as existing).
    """
    found = await graph(session, version, token, "GET", f"{waba_id}/message_templates",
                        params={"name": name, "fields": "name,status,language", "limit": 20})
    same = [t for t in found.get("data", []) if t.get("name") == name]
    if same:
        return "exists:" + ",".join(f"{t.get('language')}={t.get('status')}" for t in same)
    created = await graph(session, version, token, "POST", f"{waba_id}/message_templates", {
        "name": name, "language": language, "category": "UTILITY",
        "components": [{"type": "BODY", "text": body, "example": {"body_text": [[example]]}}]})
    return f"created:{created.get('status', '')}"


def template_language(language: str | None) -> str:
    """Home Assistant language ('en', 'en-GB', 'he') -> WhatsApp template code ('en', 'en_GB', 'he')."""
    return (language or "en").replace("-", "_")
