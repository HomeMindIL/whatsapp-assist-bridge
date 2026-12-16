"""WhatsApp Assist Bridge: chat with your Home Assistant conversation agent over the official WhatsApp Cloud API.

Flow: Meta -> POST {external URL}/api/whatsapp_assist/webhook (signed with the Meta app secret)
      -> signature check -> sender allow-list -> conversation agent (as the sender's HA user)
      -> reply in the same WhatsApp chat.
No third-party relay: Meta calls your Home Assistant directly through its external HTTPS URL
(for example Home Assistant Cloud remote access).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass, field

from aiohttp import web
import voluptuous as vol

from homeassistant.components import conversation
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_CALL_SERVICE, Platform
from homeassistant.core import Context, Event, HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify

from . import api, scheduler as sched, truth, voice
from .const import (
    ACTION_ID_PREFIX, CONF_ACCESS_TOKEN, CONF_AGENT_ID, CONF_APP_SECRET, CONF_EXTRA_PROMPT, CONF_FALLBACK_AGENT_ID,
    CONF_GRAPH_VERSION, CONF_LANGUAGE, CONF_MIRROR_PHONE, CONF_PHONE_NUMBER_ID, CONF_SENDERS, CONF_SESSION_MINUTES,
    CONF_STT_ENTITY, CONF_TEMPLATE_LANGUAGE, CONF_TEMPLATE_NAME, CONF_VERIFY_TOKEN, CONF_VOICE, CONF_VOICE_ECHO, CONF_WABA_ID,
    DEFAULT_GRAPH_VERSION, DEFAULT_LANGUAGE, DEFAULT_COUNTRY_CODE, DEFAULT_MIRROR_PHONE, DEFAULT_SESSION_MINUTES,
    DEFAULT_TEMPLATE_NAME, DEFAULT_VOICE, DEFAULT_VOICE_ECHO, DOMAIN, EVENT_FALLBACK,
    EVENT_MESSAGE, EVENT_PHONE_ACTION, MAX_BUTTONS, MAX_MESSAGE_AGE, MAX_TEXT, MIRROR_DEDUP_SECONDS, MIRROR_SKIP,
    WEBHOOK_PATH, WINDOW_SECONDS,
)
from .fallback import converse_with_fallback, is_read_only, summarize_actions
from .messages import RESET_WORDS, texts

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.NOTIFY]


def normalize_number(raw: str, country_code: str = DEFAULT_COUNTRY_CODE) -> str | None:
    """Phone number -> digits only (WhatsApp wa_id).

    '+972 50-000-0000' / '00972500000000' -> '972500000000'. A local number with a leading 0
    ('050-0000000') gets the default country code (Israel, 972).
    """
    s = str(raw or "").strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    if s.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0") and not s.startswith("+"):
        digits = country_code + digits[1:]
    return digits if 8 <= len(digits) <= 15 else None


def parse_senders(text: str) -> tuple[dict[str, str], list[str]]:
    """Lines 'number=person.entity_id' -> ({wa_id: person}, [invalid parts])."""
    out: dict[str, str] = {}
    bad: list[str] = []
    for part in (text or "").replace("\n", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            bad.append(part)
            continue
        num, person = (x.strip() for x in part.split("=", 1))
        wa_id = normalize_number(num)
        if not wa_id or not person.startswith("person."):
            bad.append(part)
            continue
        out[wa_id] = person
    return out, bad


@dataclass
class Runtime:
    entry: ConfigEntry
    senders: dict[str, str]
    seen: dict[str, float] = field(default_factory=dict)  # message id -> time (Meta re-deliveries)
    sessions: dict[str, tuple[str, float]] = field(default_factory=dict)  # wa_id -> (conversation_id, last)
    last_inbound: dict[str, float] = field(default_factory=dict)  # wa_id -> time (24 h service window)
    store: Store | None = None  # persists last_inbound across restarts
    # WhatsApp reply-button id -> (wa_id, phone action id, button title, time sent)
    buttons: dict[str, tuple[str, str, str, float]] = field(default_factory=dict)
    recent: dict[tuple[str, str], float] = field(default_factory=dict)  # (wa_id, text) -> time (phone-copy dedup)
    # context id of a WhatsApp message that is being answered right now -> (wa_id, HA user id).
    # The AI tools of the bridge (scheduling) only work for these, and act for that person.
    active: dict[str, tuple[str, str]] = field(default_factory=dict)
    scheduler: sched.Scheduler | None = None  # scheduled on/off actions

    def touch(self, wa_id: str, when: float) -> None:
        self.last_inbound[wa_id] = when
        if self.store:
            self.store.async_delay_save(lambda: {"last_inbound": self.last_inbound}, 5)

    def in_window(self, wa_id: str) -> bool:
        return time.time() - self.last_inbound.get(wa_id, 0) < WINDOW_SECONDS

    def opt(self, key, default=None):
        return self.entry.options.get(key, self.entry.data.get(key, default))

    @property
    def t(self) -> dict[str, str]:
        return texts(self.opt(CONF_LANGUAGE, DEFAULT_LANGUAGE))


async def _linked_user(hass: HomeAssistant, person: str | None) -> str | None:
    """The Home Assistant user this person is linked to, when that user exists and is active."""
    st = hass.states.get(person) if person else None
    user_id = st.attributes.get("user_id") if st else None
    user = await hass.auth.async_get_user(user_id) if user_id else None
    return user_id if user is not None and user.is_active else None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    senders, _ = parse_senders(entry.options.get(CONF_SENDERS, entry.data.get(CONF_SENDERS, "")))
    rt = Runtime(entry=entry, senders=senders)
    hass.data.setdefault(DOMAIN, {})["rt"] = rt
    rt.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
    saved = await rt.store.async_load() or {}
    rt.last_inbound.update({k: float(v) for k, v in (saved.get("last_inbound") or {}).items()})

    async def report(to: str, text: str) -> None:
        if to in rt.senders:  # never to a number that is not (or no longer) on the allowed list
            await send_alert(hass, rt, to, "", text)

    async def still_allowed(wa_id: str, user_id: str) -> bool:
        """For a scheduled action that is due: the same rule as for an incoming message, checked again."""
        return bool(user_id) and await _linked_user(hass, rt.senders.get(wa_id)) == user_id

    rt.scheduler = sched.Scheduler(hass, entry.entry_id, lambda: rt.t, report, still_allowed)
    await rt.scheduler.async_load()
    entry.async_on_unload(rt.scheduler.async_unload)
    if not hass.data[DOMAIN].get("intents"):
        sched.async_register_legacy_intents(hass)
        hass.data[DOMAIN]["intents"] = True
    if not hass.data[DOMAIN].get("view"):
        hass.http.register_view(WhatsAppWebhookView(hass))
        hass.data[DOMAIN]["view"] = True

    for person in senders.values():
        st = hass.states.get(person)
        if st is None or not st.attributes.get("user_id"):
            _LOGGER.warning("%s has no linked Home Assistant user - messages from that number will be ignored", person)

    _register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if rt.opt(CONF_MIRROR_PHONE, DEFAULT_MIRROR_PHONE):
        entry.async_on_unload(hass.bus.async_listen(EVENT_CALL_SERVICE, _phone_copy_listener(hass), _is_phone_notify))
    if rt.opt(CONF_WABA_ID):
        entry.async_create_background_task(hass, _ensure_template(hass, rt), f"{DOMAIN}_template")
    entry.async_on_unload(entry.add_update_listener(_reload))
    _LOGGER.info("WhatsApp Assist Bridge ready: %d allowed sender(s), webhook %s", len(rt.senders), WEBHOOK_PATH)
    return True


def _current_rt(hass: HomeAssistant) -> Runtime:
    """The runtime of the entry that is set up right now.

    Services are registered once and outlive reloads (options changed, entry removed and added again),
    so they must never keep a reference to an old runtime: look it up on every call.
    """
    rt = hass.data.get(DOMAIN, {}).get("rt")
    if rt is None:
        raise HomeAssistantError("WhatsApp Assist Bridge is not set up")
    return rt


def _register_services(hass: HomeAssistant) -> None:
    async def send_service(call: ServiceCall):
        rt = _current_rt(hass)
        to = normalize_number(call.data["to"])
        if to not in rt.senders:
            raise HomeAssistantError("That number is not in the allowed senders list")
        await send_text(hass, rt, to, call.data["message"])
        return {"sent": True, "within_24h_window": rt.in_window(to)}

    async def alert_service(call: ServiceCall):
        """Alert to a person: free text inside the 24 h window, else the approved template."""
        rt = _current_rt(hass)
        targets = call.data.get("person") or []
        if isinstance(targets, str):
            targets = [targets]
        by_person = {p: n for n, p in rt.senders.items()}
        title = (call.data.get("title") or "").strip()
        message = (call.data.get("message") or "").strip()
        results = {}
        for person in targets:
            to = by_person.get(person)
            if not to:
                raise HomeAssistantError(f"{person} has no WhatsApp number in the allowed senders list")
            results[person] = await send_alert(hass, rt, to, title, message)
        return {"results": results}

    async def register_service(call: ServiceCall):
        """One-time: register the business number on the Cloud API with its 6-digit two-step PIN."""
        rt = _current_rt(hass)
        return await graph_call(hass, rt, "POST", f"{rt.opt(CONF_PHONE_NUMBER_ID)}/register",
                                {"messaging_product": "whatsapp", "pin": str(call.data["pin"])})

    async def subscribe_service(call: ServiceCall):
        """One-time: subscribe the Meta app to the WhatsApp Business Account so webhooks are delivered."""
        return await graph_call(hass, _current_rt(hass), "POST", f"{call.data['waba_id']}/subscribed_apps", {})

    async def create_template_service(call: ServiceCall):
        """Submit an alert message template for Meta's review (one-time)."""
        rt = _current_rt(hass)
        body = call.data["body"]
        comp = {"type": "BODY", "text": body}
        if "{{1}}" in body:
            comp["example"] = {"body_text": [[call.data.get("example") or "Test"]]}
        return await graph_call(hass, rt, "POST", f"{call.data['waba_id']}/message_templates", {
            "name": call.data.get("name", rt.opt(CONF_TEMPLATE_NAME, DEFAULT_TEMPLATE_NAME)),
            "language": call.data.get("language", rt.opt(CONF_TEMPLATE_LANGUAGE) or rt.opt(CONF_LANGUAGE, DEFAULT_LANGUAGE)),
            "category": call.data.get("category", "UTILITY"), "components": [comp]})

    async def list_templates_service(call: ServiceCall):
        return await graph_call(hass, _current_rt(hass), "GET", f"{call.data['waba_id']}/message_templates",
                                params={"fields": "name,status,category,language,rejected_reason", "limit": 50})

    waba = vol.Match(r"^\d+$")
    services = (
        ("send", send_service, vol.Schema({vol.Required("to"): cv.string, vol.Required("message"): cv.string})),
        ("alert", alert_service, vol.Schema({vol.Required("person"): vol.Any(cv.string, [cv.string]),
                                             vol.Optional("title"): cv.string, vol.Required("message"): cv.string})),
        ("register_number", register_service, vol.Schema({vol.Required("pin"): vol.Match(r"^\d{6}$")})),
        ("subscribe_app", subscribe_service, vol.Schema({vol.Required("waba_id"): waba})),
        ("create_template", create_template_service, vol.Schema({
            vol.Required("waba_id"): waba, vol.Required("body"): cv.string,
            vol.Optional("name"): vol.Match(r"^[a-z0-9_]+$"), vol.Optional("language"): cv.string,
            vol.Optional("category"): vol.In(["UTILITY", "MARKETING"]), vol.Optional("example"): cv.string})),
        ("list_templates", list_templates_service, vol.Schema({vol.Required("waba_id"): waba})),
    )
    # Admin-only: a non-admin Home Assistant user must not be able to send messages, change the
    # number's PIN or submit templates. Automations and scripts (no user) are allowed.
    for name, fn, schema in services:
        if not hass.services.has_service(DOMAIN, name):
            async_register_admin_service(hass, DOMAIN, name, fn, schema, SupportsResponse.OPTIONAL)


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The integration was deleted: its saved data (who wrote when, pending schedules) goes too."""
    for key in (f"{DOMAIN}.{entry.entry_id}", f"{DOMAIN}.{entry.entry_id}.scheduled"):
        await Store(hass, 1, key).async_remove()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    data = hass.data.get(DOMAIN, {})
    rt = data.get("rt")
    if rt is not None and rt.entry.entry_id == entry.entry_id:
        if rt.store:
            await rt.store.async_save({"last_inbound": rt.last_inbound})  # keep the 24 h window across the reload
        data.pop("rt", None)  # the view stays registered and answers 503 until set up again
    return True


# ---------------------------------------------------------------- Graph API


async def graph_call(hass: HomeAssistant, rt: Runtime, method: str, path: str,
                     payload: dict | None = None, params: dict | None = None) -> dict:
    return await api.graph(async_get_clientsession(hass), rt.opt(CONF_GRAPH_VERSION, DEFAULT_GRAPH_VERSION),
                           rt.opt(CONF_ACCESS_TOKEN), method, path, payload, params)


async def _ensure_template(hass: HomeAssistant, rt: Runtime) -> None:
    """Create the alert template once, if it does not exist yet (Meta reviews it; minutes to a day)."""
    t = rt.t
    try:
        result = await api.ensure_template(
            async_get_clientsession(hass), rt.opt(CONF_GRAPH_VERSION, DEFAULT_GRAPH_VERSION), rt.opt(CONF_ACCESS_TOKEN),
            rt.opt(CONF_WABA_ID), rt.opt(CONF_TEMPLATE_NAME, DEFAULT_TEMPLATE_NAME),
            api.template_language(rt.opt(CONF_TEMPLATE_LANGUAGE) or rt.opt(CONF_LANGUAGE, DEFAULT_LANGUAGE)),
            t["template_body"], t["template_example"])
        _LOGGER.info("WhatsApp alert template: %s", result)
    except Exception as err:  # noqa: BLE001 - alerts inside the 24 h window still work without it
        _LOGGER.warning("WhatsApp alert template could not be checked or created: %s", err)


async def graph_post(hass: HomeAssistant, rt: Runtime, payload: dict) -> dict:
    url = f"https://graph.facebook.com/{rt.opt(CONF_GRAPH_VERSION, DEFAULT_GRAPH_VERSION)}/{rt.opt(CONF_PHONE_NUMBER_ID)}/messages"
    headers = {"Authorization": f"Bearer {rt.opt(CONF_ACCESS_TOKEN)}", "Content-Type": "application/json"}
    session = async_get_clientsession(hass)
    async with session.post(url, json={"messaging_product": "whatsapp", **payload}, headers=headers, timeout=20) as r:
        body = await r.text()
        if r.status >= 400:
            # the token is never logged; the body is Meta's error object
            _LOGGER.error("WhatsApp API %s: %s", r.status, body[:500])
            raise HomeAssistantError(f"WhatsApp API error {r.status}: {body[:300]}")
        return json.loads(body or "{}")


async def send_text(hass: HomeAssistant, rt: Runtime, to: str, text: str, reply_to: str | None = None) -> None:
    text = (text or "").strip() or "…"
    chunks = [text[i:i + MAX_TEXT] for i in range(0, len(text), MAX_TEXT)]
    for i, chunk in enumerate(chunks):
        payload = {"recipient_type": "individual", "to": to, "type": "text", "text": {"body": chunk, "preview_url": False}}
        if reply_to and i == 0:
            payload["context"] = {"message_id": reply_to}
        await graph_post(hass, rt, payload)


def _one_line(text: str, limit: int = 900) -> str:
    """Template parameters may not contain new lines, tabs or 4+ spaces."""
    t = " · ".join(x.strip() for x in (text or "").replace("\t", " ").splitlines() if x.strip())
    while "    " in t:
        t = t.replace("    ", "   ")
    return t[:limit]


async def send_alert(hass: HomeAssistant, rt: Runtime, to: str, title: str, message: str,
                     buttons: list[tuple[str, str]] | None = None) -> str:
    """Returns 'text', 'buttons' or 'template'. Free-form when the person wrote in the last ~24 h.

    buttons = [(phone action id, button title)] from a phone notification: inside the window they become
    WhatsApp reply buttons; a tap fires the same event as tapping the button on the phone.
    """
    buttons = buttons or []
    if rt.in_window(to):
        text = f"*{title}*\n{message}" if title else message
        try:
            if buttons:
                await send_buttons(hass, rt, to, text, buttons)
                return "buttons"
            await send_text(hass, rt, to, text)
            return "text"
        except HomeAssistantError as err:
            if "131047" not in str(err):  # 131047 = outside the 24 h window -> fall back to the template
                raise
    if buttons:
        message = f"{message} {rt.t['buttons_in_app']}"
    param = _one_line(f"{title} – {message}" if title else message) or "…"
    lang = rt.opt(CONF_TEMPLATE_LANGUAGE) or rt.opt(CONF_LANGUAGE, DEFAULT_LANGUAGE)
    await graph_post(hass, rt, {"to": to, "type": "template", "template": {
        "name": rt.opt(CONF_TEMPLATE_NAME, DEFAULT_TEMPLATE_NAME), "language": {"code": lang},
        "components": [{"type": "body", "parameters": [{"type": "text", "text": param}]}]}})
    return "template"


async def send_buttons(hass: HomeAssistant, rt: Runtime, to: str, text: str,
                       buttons: list[tuple[str, str]]) -> None:
    """Interactive message with up to 3 reply buttons (free-form: only inside the 24 h window)."""
    now = time.time()
    rt.buttons = {k: v for k, v in rt.buttons.items() if now - v[3] < WINDOW_SECONDS}
    shown = buttons[:MAX_BUTTONS]
    if len(buttons) > MAX_BUTTONS:
        text = f"{text}\n\n{rt.t['buttons_more']}"
    reply = []
    for action, title in shown:
        bid = f"{ACTION_ID_PREFIX}{hashlib.sha256(f'{to}|{action}|{now}'.encode()).hexdigest()[:16]}"
        rt.buttons[bid] = (to, action, title, now)
        reply.append({"type": "reply", "reply": {"id": bid, "title": (title or action)[:20]}})
    await graph_post(hass, rt, {"recipient_type": "individual", "to": to, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": text[:1024]}, "action": {"buttons": reply}}})


# ---------------------------------------------------------------- phone notifications -> WhatsApp


@callback
def _is_phone_notify(event_data) -> bool:
    return event_data.get("domain") == "notify" and str(event_data.get("service", "")).startswith("mobile_app_")


def phone_services_by_person(hass: HomeAssistant) -> dict[str, str]:
    """notify service name ('mobile_app_dana_phone') -> person entity, via the phone's device tracker."""
    tracker_person: dict[str, str] = {}
    for st in hass.states.async_all("person"):
        for tracker in st.attributes.get("device_trackers") or []:
            tracker_person[tracker] = st.entity_id
    ent_reg = er.async_get(hass)
    out: dict[str, str] = {}
    for ce in hass.config_entries.async_entries("mobile_app"):
        name = ce.data.get("device_name")
        if not name:
            continue
        for ent in er.async_entries_for_config_entry(ent_reg, ce.entry_id):
            if ent.domain == "device_tracker" and ent.entity_id in tracker_person:
                out[f"mobile_app_{slugify(name)}"] = tracker_person[ent.entity_id]
    return out


def _phone_copy_listener(hass: HomeAssistant):
    async def handle(event: Event) -> None:
        rt = hass.data.get(DOMAIN, {}).get("rt")
        if rt is None:
            return
        data = event.data.get("service_data") or {}
        message = str(data.get("message") or "").strip()
        if not message or message in MIRROR_SKIP or message.startswith("command_"):
            return
        person = phone_services_by_person(hass).get(event.data.get("service", ""))
        to = {p: n for n, p in rt.senders.items()}.get(person) if person else None
        if not to:
            return  # that phone belongs to nobody on the allowed list
        title = str(data.get("title") or "").strip()
        now = time.time()
        rt.recent = {k: v for k, v in rt.recent.items() if now - v < MIRROR_DEDUP_SECONDS}
        key = (to, f"{title}|{message}")
        if key in rt.recent:
            return
        rt.recent[key] = now
        actions = (data.get("data") or {}).get("actions") or []
        buttons = [(str(a.get("action")), str(a.get("title") or a.get("action")))
                   for a in actions if isinstance(a, dict) and a.get("action")
                   and str(a.get("action")).upper() not in ("URI", "REPLY") and not a.get("behavior")]
        try:
            how = await send_alert(hass, rt, to, title, message, buttons)
            _LOGGER.debug("WhatsApp: phone notification copied to %s as %s", person, how)
        except Exception as err:  # noqa: BLE001 - the phone got it anyway
            _LOGGER.warning("WhatsApp: could not copy a phone notification to %s: %s", person, err)
    return handle


async def mark_read_typing(hass: HomeAssistant, rt: Runtime, message_id: str) -> None:
    """Blue ticks + 'typing…' while the agent works (best effort)."""
    try:
        await graph_post(hass, rt, {"status": "read", "message_id": message_id, "typing_indicator": {"type": "text"}})
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("read/typing failed: %s", err)


# ---------------------------------------------------------------- webhook


class WhatsAppWebhookView(HomeAssistantView):
    url = WEBHOOK_PATH
    name = "api:whatsapp_assist:webhook"
    requires_auth = False  # Meta cannot send a HA token; every POST is verified with the app-secret signature

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    def _rt(self) -> Runtime | None:
        return self.hass.data.get(DOMAIN, {}).get("rt")

    async def get(self, request: web.Request):
        """Meta's one-time verification handshake."""
        rt = self._rt()
        q = request.query
        token = str(rt.opt(CONF_VERIFY_TOKEN, "")) if rt else ""
        if rt and len(token) >= 16 and q.get("hub.mode") == "subscribe" and hmac.compare_digest(
                q.get("hub.verify_token", ""), token):
            _LOGGER.info("WhatsApp webhook verified by Meta")
            return web.Response(text=q.get("hub.challenge", "")[:200], content_type="text/plain")
        return web.Response(status=403)

    async def post(self, request: web.Request):
        rt = self._rt()
        if rt is None:
            return web.Response(status=503)
        secret = str(rt.opt(CONF_APP_SECRET, "") or "")
        if not secret:
            return web.Response(status=401)  # never accept unsigned traffic
        raw = await request.read()
        sig = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not sig or not hmac.compare_digest(sig, expected):
            _LOGGER.warning("WhatsApp webhook: bad or missing signature - ignored")
            return web.Response(status=401)
        try:
            data = json.loads(raw)
        except ValueError:
            return web.Response(status=400)
        # answer Meta at once; the agent can take seconds
        self.hass.async_create_background_task(handle_payload(self.hass, rt, data), f"{DOMAIN}_message")
        return web.Response(status=200)


async def handle_payload(hass: HomeAssistant, rt: Runtime, data: dict) -> None:
    for e in data.get("entry", []):
        for ch in e.get("changes", []):
            value = ch.get("value", {})
            if str(value.get("metadata", {}).get("phone_number_id", "")) != str(rt.opt(CONF_PHONE_NUMBER_ID)):
                continue
            for st in value.get("statuses", []):
                if st.get("status") == "failed":
                    _LOGGER.warning("WhatsApp delivery failed: %s", st.get("errors"))
            for msg in value.get("messages", []):
                try:
                    await handle_message(hass, rt, msg)
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("WhatsApp message handling failed")


async def handle_message(hass: HomeAssistant, rt: Runtime, msg: dict) -> None:
    now = time.time()
    t = rt.t
    mid, sender, mtype = msg.get("id", ""), msg.get("from", ""), msg.get("type")
    rt.seen = {k: v for k, v in rt.seen.items() if now - v < 3600}
    if not mid or mid in rt.seen:
        return  # Meta re-delivery
    rt.seen[mid] = now
    try:
        sent_at = int(msg.get("timestamp", now))
    except (TypeError, ValueError):
        sent_at = 0
    if now - sent_at > MAX_MESSAGE_AGE:
        _LOGGER.info("WhatsApp: dropped a message older than %s s", MAX_MESSAGE_AGE)
        return

    person = rt.senders.get(sender)
    if person is None:
        _LOGGER.warning("WhatsApp: message from a number that is not allowed - ignored")
        hass.bus.async_fire(EVENT_MESSAGE, {"allowed": False, "type": mtype})
        return
    user_id = await _linked_user(hass, person)
    if not user_id:
        # never run the agent without a user: it would act with full (system) permissions.
        # A user that was deactivated in Home Assistant is not served either.
        _LOGGER.warning("WhatsApp: %s has no linked, active Home Assistant user - message ignored", person)
        return
    rt.touch(sender, now)

    heard = ""  # what was understood from a voice note
    if mtype == "text":
        text = msg.get("text", {}).get("body", "").strip()
    elif mtype == "button":
        text = msg.get("button", {}).get("text", "").strip()
    elif mtype == "interactive":
        it = msg.get("interactive", {})
        bid = str((it.get("button_reply") or {}).get("id", ""))
        if bid.startswith(ACTION_ID_PREFIX):
            await _phone_button(hass, rt, sender, user_id, bid, mid)
            return
        text = (it.get("button_reply") or it.get("list_reply") or {}).get("title", "").strip()
    elif mtype == "audio" and rt.opt(CONF_VOICE, DEFAULT_VOICE):
        status, text = await _voice_text(hass, rt, msg.get("audio") or {}, mid)
        if status != voice.OK:
            await send_text(hass, rt, sender, t[_VOICE_REPLIES[status]], reply_to=mid)
            return
        heard = text
    else:
        await send_text(hass, rt, sender, t["text_only"], reply_to=mid)
        return
    if not text:
        return

    context = Context(user_id=user_id)
    hass.bus.async_fire(EVENT_MESSAGE, {"person": person, "allowed": True, "type": mtype, "text": text}, context=context)

    # speech-to-text engines end a sentence with a full stop: "New chat." is still the reset word
    if (text.rstrip(" .!?") if heard else text).lower() in RESET_WORDS:
        rt.sessions.pop(sender, None)
        await send_text(hass, rt, sender, t["new_chat"], reply_to=mid)
        return

    await mark_read_typing(hass, rt, mid)
    conv_id, last = rt.sessions.get(sender, (None, 0))
    if conv_id is None or now - last > 60 * int(rt.opt(CONF_SESSION_MINUTES, DEFAULT_SESSION_MINUTES)):
        # Own (non-ULID) id: HA keeps it as is, so after a failure we can look into that exact turn.
        conv_id = f"wa-{hashlib.sha256(sender.encode()).hexdigest()[:8]}-{int(now)}"
    rt.sessions[sender] = (conv_id, time.time())
    prompt = " ".join(p for p in (t["prompt"], t["prompt_voice"] if heard else "", t["prompt_schedule"],
                                  rt.opt(CONF_EXTRA_PROMPT)) if p).strip()
    before = {s.entity_id: s.state for s in hass.states.async_all()}  # for the truth check

    async def run(agent: str | None, cid: str) -> tuple[bool, str]:
        result = await conversation.async_converse(
            hass, text, cid, context,
            language=rt.opt(CONF_LANGUAGE, DEFAULT_LANGUAGE),
            agent_id=agent,
            extra_system_prompt=prompt,
        )
        sp = result.response.speech.get("plain", {}).get("speech", "") if result.response.speech else ""
        return result.response.response_type != intent.IntentResponseType.ERROR, sp

    def turn_results(cid: str) -> list[tuple[str, object]] | None:
        """(tool_name, tool_result) of the non-read-only tools of the last turn; None if unknown."""
        try:
            from homeassistant.components.conversation.chat_log import DATA_CHAT_LOGS, ToolResultContent
            log = (hass.data.get(DATA_CHAT_LOGS) or {}).get(cid)
            if log is None:
                return []
            start = getattr(log, "turn_start", None)
            if start is None:  # Home Assistant versions without it: the turn starts after the last user message
                start = max((i for i, c in enumerate(log.content) if getattr(c, "role", "") == "user"), default=-1) + 1
            # newer Home Assistant: the data is in c.result.data (c.tool_result is deprecated there)
            return [(c.tool_name, c.result.data if hasattr(c, "result") else c.tool_result)
                    for c in log.content[start:]
                    if isinstance(c, ToolResultContent) and not is_read_only(c.tool_name)]
        except Exception:  # noqa: BLE001
            _LOGGER.exception("WhatsApp: could not inspect the failed turn - not retrying")
            return None

    def actions_in_turn(cid: str) -> list[str]:
        res = turn_results(cid)
        return ["unknown"] if res is None else [name for name, _ in res]

    primary = rt.opt(CONF_AGENT_ID) or None
    fallback = rt.opt(CONF_FALLBACK_AGENT_ID) or None
    if fallback and hass.states.get(fallback) is None:
        fallback = None
    rt.active[context.id] = (sender, user_id)  # the bridge's AI tools work only while this message is answered
    try:
        res = await converse_with_fallback(run, actions_in_turn, primary, fallback, conv_id,
                                           msg_busy=t["busy"], msg_acted=t["acted"],
                                           before_attempt=lambda: mark_read_typing(hass, rt, mid))
    finally:
        rt.active.pop(context.id, None)
    speech = res["speech"]
    if res["label"] == "acted":
        summary = summarize_actions(turn_results(conv_id) or [], t)
        if summary:
            speech = summary
    if res["label"] in ("primary", "retry", "fallback"):
        speech = await _truth_check(hass, turn_results(conv_id) or [], before, speech, t)
    rt.sessions[sender] = (conv_id, time.time())
    if res["label"] != "primary":
        _LOGGER.warning("WhatsApp %s: primary agent failed (%s) -> %s via %s, tried %s, actions %s",
                        person, (res["error"] or "")[:300], res["label"], res["agent"], res["tried"], res["actions"])
        hass.bus.async_fire(EVENT_FALLBACK, {"person": person, "label": res["label"], "agent": res["agent"],
                                             "error": (res["error"] or "")[:300], "actions": res["actions"]})
    speech = speech or t["done"]
    if heard and rt.opt(CONF_VOICE_ECHO, DEFAULT_VOICE_ECHO):
        # the person sees what was understood, so a wrong word is noticed at once
        speech = f"{t['voice_heard'].format(text=heard)}\n\n{speech}"
    await send_text(hass, rt, sender, speech)
    _LOGGER.debug("WhatsApp %s: %r -> %r", person, text[:200], speech[:200])


_VOICE_REPLIES = {voice.NO_ENGINE: "text_only", voice.TOO_LONG: "voice_too_long", voice.FAILED: "voice_failed"}


async def _voice_text(hass: HomeAssistant, rt: Runtime, audio: dict, mid: str) -> tuple[str, str]:
    """A voice note -> (status, text). Runs only after the sender passed the same checks as for a text message.

    The audio is fetched from Meta into memory and handed to Home Assistant's speech-to-text engine.
    """
    language = rt.opt(CONF_LANGUAGE, DEFAULT_LANGUAGE)
    engine, engine_language = voice.find_engine(hass, rt.opt(CONF_STT_ENTITY) or None, language)
    if engine is None:
        _LOGGER.warning("WhatsApp: a voice note arrived, but Home Assistant has no speech-to-text engine "
                        "(add one under Settings > Voice assistants)")
        return voice.NO_ENGINE, ""
    if engine_language is None:
        _LOGGER.warning("WhatsApp: the speech-to-text engine does not support the language '%s'", language)
        return voice.NO_ENGINE, ""
    await mark_read_typing(hass, rt, mid)
    try:
        data, mime = await api.media(async_get_clientsession(hass), rt.opt(CONF_GRAPH_VERSION, DEFAULT_GRAPH_VERSION),
                                     rt.opt(CONF_ACCESS_TOKEN), str(audio.get("id") or ""), voice.MAX_VOICE_BYTES)
    except api.MediaTooLarge:
        return voice.TOO_LONG, ""
    except Exception as err:  # noqa: BLE001 - network, Meta, an unexpected answer: the person gets a clear reply
        # an error of ours carries Meta's status; anything else may carry an address, so only its kind is logged
        _LOGGER.warning("WhatsApp: could not download a voice note: %s",
                        str(err)[:200] if isinstance(err, HomeAssistantError) else type(err).__name__)
        return voice.FAILED, ""
    return await voice.to_text(hass, data, mime or str(audio.get("mime_type") or ""), engine, engine_language)


async def _truth_check(hass: HomeAssistant, results: list, before: dict[str, str], speech: str, t: dict[str, str]) -> str:
    """Compare the AI's answer with the real states: 'already off', 'still off', 'AC only got a temperature'."""
    try:
        if not results:
            return speech
        if truth.needs_after_check(results):
            await asyncio.sleep(2)  # let local devices report their new state
        after = {s.entity_id: s.state for s in hass.states.async_all()}
        ent_reg = er.async_get(hass)
        names = {}
        for ent in ent_reg.entities.values():
            alias = next((a for a in (ent.aliases or ()) if isinstance(a, str) and a.strip()), None)
            if alias:
                names[ent.entity_id] = alias
        notes, all_noop = truth.truth_notes(results, before, after, t, names)
        if notes:
            _LOGGER.info("WhatsApp truth check: %s", "; ".join(notes))
        return truth.apply_notes(speech, notes, all_noop, t)
    except Exception:  # noqa: BLE001 - never lose the answer because of the check
        _LOGGER.exception("WhatsApp: truth check failed")
        return speech


async def _phone_button(hass: HomeAssistant, rt: Runtime, sender: str, user_id: str, bid: str, mid: str) -> None:
    """A WhatsApp reply button that stands for a phone-notification action: fire the same event the phone app fires.

    Only buttons this integration sent to this very person in the last ~24 h are accepted.
    """
    known = rt.buttons.get(bid)
    if not known or known[0] != sender or time.time() - known[3] > WINDOW_SECONDS:
        await send_text(hass, rt, sender, rt.t["button_expired"], reply_to=mid)
        return
    _, action, title, _ = known
    hass.bus.async_fire(EVENT_PHONE_ACTION, {"action": action, "source": DOMAIN}, context=Context(user_id=user_id))
    await send_text(hass, rt, sender, rt.t["chosen"].format(title=title), reply_to=mid)
