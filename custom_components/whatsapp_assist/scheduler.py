"""Scheduled on/off actions: the Home Assistant side (storage, timers, carrying out, the logic of the AI tools).

The AI reaches this through tools: on current Home Assistant versions they come from llm.py (the "llm tools
platform"); on older versions every registered intent is offered to the AI, so the same logic is also
registered as intents (see async_register_legacy_intents). Both are thin wrappers around tool_schedule /
tool_list / tool_cancel below.

A job belongs to the person who asked for it in WhatsApp. It runs with that person's Home Assistant user,
only on devices exposed to Assist, and its result is reported back in the same chat.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import secrets
import time
from typing import Any, Awaitable, Callable

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import Context, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er, intent
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import schedule, truth
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

VERIFY_WAIT = 3  # seconds for local devices to report their new state
OVERDUE_WAIT = 30  # seconds after start before a job whose time passed while Home Assistant was down
SLOW_DOMAINS = ("climate",)  # cloud ACs can take a minute: never claim "still on" for them

SCHEDULE_DESCRIPTION = (
    "Turn a device on or off LATER: after a number of minutes (delay_minutes) or at a clock time (at_time), "
    "up to 24 hours ahead. Use it whenever the user wants something to happen later or only for a limited time. "
    "Example: 'turn on the boiler for 5 minutes' = turn the boiler on now with the normal tool, then call this "
    "tool with action turn_off and delay_minutes 5. The result gives the exact time. The user gets a WhatsApp "
    "message when the action is carried out. Scheduling the same action for the same device again replaces "
    "the earlier one."
)
LIST_DESCRIPTION = "List the user's scheduled on/off actions that were not carried out yet."
CANCEL_DESCRIPTION = (
    "Cancel scheduled on/off actions of the user: those of one device (name), or all of them when no name is given."
)
SUPPORTED = "lights, switches, fans, air conditioners, humidifiers and helpers (input_boolean)"


def schedule_fields(v: Any) -> dict:
    """Tool parameters. v = the schema library of this Home Assistant version (voluptuous or probatio)."""
    return {
        v.Required("action", description="turn_on or turn_off"): v.In(list(schedule.ACTIONS)),
        v.Optional("name", description="Name of the device, as the user said it"): str,
        v.Optional("area", description="Area name. Only together with domain, for all such devices in the area"): str,
        v.Optional("domain", description="Device type. Usually leave it out and pass just the name"):
            v.In(list(schedule.DOMAINS)),
        v.Optional("delay_minutes", description="Minutes from now, for example 5, or 120 for two hours"):
            v.Coerce(float),
        v.Optional("at_time", description="24-hour clock time HH:MM, for example 06:30: the next time the clock shows it"):
            str,
    }


def cancel_fields(v: Any) -> dict:
    return {v.Optional("name", description="Device name. Leave out to cancel everything that is scheduled"): str}


class Scheduler:
    """The pending jobs of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str, texts: Callable[[], dict[str, str]],
                 notify: Callable[[str, str], Awaitable[Any]]) -> None:
        self.hass = hass
        self.jobs: dict[str, schedule.Job] = {}
        self._unsub: dict[str, Callable[[], None]] = {}
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry_id}.scheduled")
        self._texts = texts
        self._notify = notify  # (wa_id, text) -> sends the WhatsApp report

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        for raw in saved.get("jobs") or []:
            job = schedule.Job.from_dict(raw) if isinstance(raw, dict) else None
            if job is not None:
                self.jobs[job.id] = job
                self._arm(job)
        if self.jobs:
            _LOGGER.info("WhatsApp: %d scheduled action(s) restored", len(self.jobs))

    @callback
    def async_unload(self) -> None:
        """Stop the timers. The jobs stay in storage and are armed again on the next setup."""
        for unsub in self._unsub.values():
            unsub()
        self._unsub.clear()

    async def _save(self) -> None:
        await self._store.async_save({"jobs": [j.as_dict() for j in self.jobs.values()]})

    @callback
    def _disarm(self, job_id: str) -> None:
        unsub = self._unsub.pop(job_id, None)
        if unsub is not None:
            unsub()

    @callback
    def _arm(self, job: schedule.Job) -> None:
        self._disarm(job.id)

        @callback
        def fire(_now: Any = None) -> None:
            self._unsub.pop(job.id, None)
            self.hass.async_create_task(self._run(job.id))

        if job.due > time.time():
            self._unsub[job.id] = async_track_point_in_utc_time(self.hass, fire, dt_util.utc_from_timestamp(job.due))
            return

        # Its time passed while Home Assistant was down: wait until the devices are back.
        @callback
        def started(_hass: HomeAssistant) -> None:
            self._unsub[job.id] = async_track_point_in_utc_time(
                self.hass, fire, dt_util.utcnow() + timedelta(seconds=OVERDUE_WAIT))

        unsub = async_at_started(self.hass, started)
        self._unsub.setdefault(job.id, unsub)  # when already started, `started` ran right away and set the timer

    def pending(self, sender: str) -> list[schedule.Job]:
        return sorted((j for j in self.jobs.values() if j.sender == sender), key=lambda j: j.due)

    async def async_add(self, job: schedule.Job) -> bool:
        """Returns True when it replaced an earlier job (same person, same action, same devices)."""
        replaced = False
        for old in list(self.jobs.values()):
            if old.same_target(job):
                self._disarm(old.id)
                self.jobs.pop(old.id, None)
                replaced = True
        self.jobs[job.id] = job
        self._arm(job)
        await self._save()
        return replaced

    async def async_cancel(self, jobs: list[schedule.Job]) -> None:
        for job in jobs:
            self._disarm(job.id)
            self.jobs.pop(job.id, None)
        await self._save()

    async def _run(self, job_id: str) -> None:
        job = self.jobs.pop(job_id, None)
        if job is None:
            return
        try:
            await self._save()  # first: a crash from here on must not repeat the action after the restart
            text = await self._carry_out(job)
            _LOGGER.info("WhatsApp scheduled %s of %s: %s", job.action, job.entity_ids, text.replace("\n", " | "))
            await self._notify(job.sender, text)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("WhatsApp: scheduled %s of %s failed", job.action, job.entity_ids)

    async def _carry_out(self, job: schedule.Job) -> str:
        hass, t, now = self.hass, self._texts(), time.time()
        if schedule.late_decision(job.action, job.due, now) == "skip":
            clock = dt_util.as_local(dt_util.utc_from_timestamp(job.due)).strftime("%H:%M")
            return schedule.missed_text(job.names, clock, t)

        want_on = job.action == "turn_on"

        def is_on(entity_id: str) -> bool | None:
            st = hass.states.get(entity_id)
            return truth._is_on(entity_id.split(".", 1)[0], st.state if st else None)  # noqa: SLF001

        # Checked again now: a device that was removed, or is no longer exposed to Assist, is not touched.
        allowed = [e for e in job.entity_ids
                   if hass.states.get(e) is not None and async_should_expose(hass, "conversation", e)]
        before = {e: is_on(e) for e in job.entity_ids}
        failed = False
        if allowed:
            try:
                # as the person who asked: their Home Assistant permissions apply, and the logbook shows who did it
                await hass.services.async_call("homeassistant", job.action, {"entity_id": allowed},
                                               blocking=True, context=Context(user_id=job.user_id))
            except Exception as err:  # noqa: BLE001
                failed = True
                _LOGGER.warning("WhatsApp: scheduled %s of %s raised %s: %s", job.action, allowed,
                                type(err).__name__, err)
            if not failed and any(before[e] is not want_on for e in allowed):
                await asyncio.sleep(VERIFY_WAIT)
        results = [
            (name, schedule.outcome(want_on, before[e], is_on(e), failed or e not in allowed,
                                    e.split(".", 1)[0] in SLOW_DOMAINS))
            for e, name in zip(job.entity_ids, job.names)
        ]
        return schedule.outcome_text(job.action, results, now - job.due > schedule.LATE_SECONDS, t)


# ---------------------------------------------------------------- the logic of the AI tools


def _fail(message: str) -> dict:
    return {"success": False, "error": message}


def _ok(message: str, **extra: Any) -> dict:
    # "result.message" is what the bridge shows when the AI service dies after the tool ran (see fallback.py)
    return {"success": True, "result": {"ok": True, "message": message}, **extra}


def _who(hass: HomeAssistant, context: Context | None) -> tuple[Any, str, str] | None:
    """(runtime, wa_id, user_id) when this tool call belongs to a WhatsApp conversation that is running now."""
    rt = hass.data.get(DOMAIN, {}).get("rt")
    if rt is None or getattr(rt, "scheduler", None) is None or context is None:
        return None
    who = rt.active.get(context.id)
    return (rt, who[0], who[1]) if who else None


def is_whatsapp_turn(hass: HomeAssistant, context: Context | None) -> bool:
    return _who(hass, context) is not None


def _clean(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _display_name(ent_reg: er.EntityRegistry, state: State) -> str:
    """The entity's first alias (usually in the user's language), else its name. Same rule as the truth check."""
    ent = ent_reg.async_get(state.entity_id)
    alias = next((a for a in ((ent.aliases if ent else None) or ()) if isinstance(a, str) and a.strip()), None)
    return alias or state.name


def _match(hass: HomeAssistant, name: str | None, area: str | None, domain: str | None,
           assistant: str) -> tuple[list[State], str | None]:
    """(matching exposed states, error text for the AI)."""
    result = intent.async_match_targets(hass, intent.MatchTargetsConstraints(
        name=name, area_name=area, domains=[domain] if domain else list(schedule.DOMAINS), assistant=assistant))
    if result.is_match:
        return [s for s in result.states if s.domain in schedule.DOMAINS], None
    reason = result.no_match_reason
    if reason == intent.MatchFailedReason.DUPLICATE_NAME:
        return [], f"More than one device is called {name}. Ask the user which one (for example by its area)."
    if reason == intent.MatchFailedReason.INVALID_AREA:
        return [], f"There is no area called {area}."
    return [], (f"No matching device is exposed to the assistant. Scheduling works for {SUPPORTED}. "
                "Tell the user it could not be scheduled; do not pretend it was.")


async def tool_schedule(hass: HomeAssistant, context: Context | None, args: dict[str, Any],
                        assistant: str = "conversation") -> dict:
    who = _who(hass, context)
    if who is None:
        return _fail("Scheduling is only available inside a WhatsApp conversation.")
    rt, sender, user_id = who
    action = _clean(args.get("action"))
    if action not in schedule.ACTIONS:
        return _fail("action must be turn_on or turn_off.")
    name, area, domain = _clean(args.get("name")), _clean(args.get("area")), _clean(args.get("domain"))
    if domain and domain not in schedule.DOMAINS:
        return _fail(f"Scheduling works only for {SUPPORTED}.")
    if not name and not (area and domain):
        return _fail("Pass the device name (or an area together with a domain).")
    now = dt_util.now()
    try:
        due = schedule.parse_when(args.get("delay_minutes"), args.get("at_time"), now)
    except schedule.ScheduleError as err:
        return _fail(str(err))
    states, error = _match(hass, name, area, domain, assistant)
    if error:
        return _fail(error)
    if not states or len(states) > schedule.MAX_TARGETS:
        return _fail("Too many devices match. Ask the user to name one device." if states else
                     f"No matching device. Scheduling works for {SUPPORTED}.")
    ent_reg = er.async_get(hass)
    job = schedule.Job(
        id=secrets.token_hex(6), sender=sender, user_id=user_id, action=action,
        entity_ids=[s.entity_id for s in states], names=[_display_name(ent_reg, s) for s in states],
        due=due.timestamp(), created=time.time())
    scheduler: Scheduler = rt.scheduler
    if (not any(old.same_target(job) for old in scheduler.jobs.values())
            and len(scheduler.pending(sender)) >= schedule.MAX_PENDING):
        return _fail("Too many actions are already scheduled. Cancel some first.")
    replaced = await scheduler.async_add(job)
    when = schedule.when_text(due, now, rt.t)
    return _ok(schedule.set_text(action, job.names, when, rt.t), action=action, devices=job.names, time=when,
               minutes_from_now=round((due - now).total_seconds() / 60, 1), replaced_earlier_schedule=replaced)


def _describe(rt: Any, jobs: list[schedule.Job]) -> list[tuple[str, list[str], str]]:
    now = dt_util.now()
    return [(j.action, j.names, schedule.when_text(dt_util.as_local(dt_util.utc_from_timestamp(j.due)), now, rt.t))
            for j in jobs]


async def tool_list(hass: HomeAssistant, context: Context | None) -> dict:
    who = _who(hass, context)
    if who is None:
        return _fail("Scheduling is only available inside a WhatsApp conversation.")
    rt, sender, _ = who
    items = _describe(rt, rt.scheduler.pending(sender))
    return _ok(schedule.list_text(items, rt.t),
               scheduled=[{"action": a, "devices": n, "time": w} for a, n, w in items])


async def tool_cancel(hass: HomeAssistant, context: Context | None, args: dict[str, Any],
                      assistant: str = "conversation") -> dict:
    who = _who(hass, context)
    if who is None:
        return _fail("Scheduling is only available inside a WhatsApp conversation.")
    rt, sender, _ = who
    jobs = rt.scheduler.pending(sender)
    name = _clean(args.get("name"))
    if name:
        states, _ = _match(hass, name, None, None, assistant)
        ids = {s.entity_id for s in states}
        wanted = name.casefold()
        jobs = [j for j in jobs if ids & set(j.entity_ids) or any(wanted == n.casefold() for n in j.names)]
    if not jobs:
        return _ok(rt.t["sched_cancel_none"], cancelled=[])
    items = _describe(rt, jobs)
    await rt.scheduler.async_cancel(jobs)
    text = rt.t["sched_cancelled"] + "\n" + "\n".join(schedule.list_text(items, rt.t).split("\n")[1:])
    return _ok(text, cancelled=[{"action": a, "devices": n, "time": w} for a, n, w in items])


# ---------------------------------------------------------------- older Home Assistant: the tools as intents

LEGACY_SCHEDULE = "WhatsappAssistScheduleAction"
LEGACY_LIST = "WhatsappAssistGetScheduledActions"
LEGACY_CANCEL = "WhatsappAssistCancelScheduledActions"


def _intent_response(intent_obj: intent.Intent, res: dict) -> intent.IntentResponse:
    if not res.get("success"):
        raise intent.IntentHandleError(res.get("error") or "Could not do that.")
    response = intent_obj.create_response()
    response.async_set_speech(res["result"]["message"])
    return response


def _args(intent_obj: intent.Intent) -> dict[str, Any]:
    return {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (intent_obj.slots or {}).items()}


def async_register_legacy_intents(hass: HomeAssistant) -> bool:
    """Register the tools as intents where the Assist API hands every registered intent to the AI.

    Newer versions only offer the tools of an integration's llm.py, so there this does nothing.
    """
    from homeassistant.helpers import llm as llm_helper  # noqa: PLC0415

    if not hasattr(llm_helper, "AssistAPI"):
        return False
    import voluptuous as vol  # noqa: PLC0415

    class ScheduleHandler(intent.IntentHandler):
        intent_type = LEGACY_SCHEDULE
        description = SCHEDULE_DESCRIPTION
        slot_schema = schedule_fields(vol)

        async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
            return _intent_response(intent_obj, await tool_schedule(
                intent_obj.hass, intent_obj.context, _args(intent_obj), intent_obj.assistant or "conversation"))

    class ListHandler(intent.IntentHandler):
        intent_type = LEGACY_LIST
        description = LIST_DESCRIPTION

        async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
            return _intent_response(intent_obj, await tool_list(intent_obj.hass, intent_obj.context))

    class CancelHandler(intent.IntentHandler):
        intent_type = LEGACY_CANCEL
        description = CANCEL_DESCRIPTION
        slot_schema = cancel_fields(vol)

        async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
            return _intent_response(intent_obj, await tool_cancel(
                intent_obj.hass, intent_obj.context, _args(intent_obj), intent_obj.assistant or "conversation"))

    for handler in (ScheduleHandler(), ListHandler(), CancelHandler()):
        intent.async_register(hass, handler)
    return True
