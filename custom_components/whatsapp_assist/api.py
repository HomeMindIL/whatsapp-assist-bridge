"""Small WhatsApp Cloud API (Meta Graph API) helpers, shared by the setup form and the integration."""
from __future__ import annotations

import json

from aiohttp import ClientSession
from yarl import URL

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


# Where Meta serves the media of a message from. The token is sent there too (Meta requires it for the download),
# so the address Meta returns is checked against this list first.
MEDIA_HOSTS = ("fbsbx.com", "facebook.com", "whatsapp.net", "fbcdn.net")


class MediaTooLarge(HomeAssistantError):
    """The media of a message is larger than the caller allows."""


def is_media_url(url: str) -> bool:
    """True for an https address on one of Meta's media hosts (no user, password or port in it)."""
    try:
        u = URL(url)
    except (TypeError, ValueError):
        return False
    host = (u.host or "").lower()
    return (u.scheme == "https" and not u.user and not u.password and u.port in (None, 443)
            and any(host == h or host.endswith("." + h) for h in MEDIA_HOSTS))


async def media(session: ClientSession, version: str, token: str, media_id: str, max_bytes: int) -> tuple[bytes, str]:
    """Download the media of an incoming message into memory. Returns (bytes, mime type).

    Two steps, as Meta defines them: ask the Graph API where the file is, then fetch it from there with the
    same token. The token goes only to graph.facebook.com and to Meta's media hosts, redirects are not
    followed, and neither the token nor the content is logged. More than max_bytes -> MediaTooLarge.
    """
    if not str(media_id).isdigit():
        raise HomeAssistantError("WhatsApp media: unexpected media id")
    info = await graph(session, version, token, "GET", str(media_id))
    try:
        size = int(info.get("file_size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size > max_bytes:
        raise MediaTooLarge("WhatsApp media: too large")
    url = info.get("url") or ""
    if not is_media_url(url):
        raise HomeAssistantError("WhatsApp media: unexpected download address")
    async with session.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30,
                           allow_redirects=False) as r:
        if r.status != 200:
            raise HomeAssistantError(f"WhatsApp media download error {r.status}")
        data = bytearray()
        async for chunk in r.content.iter_chunked(65536):
            data.extend(chunk)
            if len(data) > max_bytes:  # do not trust the declared size
                raise MediaTooLarge("WhatsApp media: too large")
    return bytes(data), str(info.get("mime_type") or "")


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
