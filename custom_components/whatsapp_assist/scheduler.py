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

VERIFY_WAIT = 3  # seconds, at most, for local devices to report their new state
VERIFY_STEP = 0.5
OVERDUE_WAIT = 30  # seconds after start before a job whose time passed while Home Assistant was down
SLOW_DOMAINS = ("climate",)  # cloud ACs can take a minute: never claim "still on" for them

SCHEDULE_DESCRIPTION = (
    "Turn a device on or off when the request includes a time: later, for a limited time, or both. "
    "Call it once per request, with the action the user asked for, and do not call another on/off tool for "
    "that request. delay_minutes or at_time = when the action starts; leave both out and it starts now. "
    "for_minutes (a length) or until_time (a clock time) = when it ends: then the opposite action is carried "
    "out automatically. "
    "Examples: 'turn on the boiler for 30 minutes' -> action turn_on, for_minutes 30. "
    "'turn off the light for an hour' -> action turn_off, for_minutes 60. "
    "'turn off the AC in 20 minutes' -> action turn_off, delay_minutes 20. "
    "'turn on the light in 30 minutes, for 40 minutes' -> action turn_on, delay_minutes 30, for_minutes 40. "
    "'turn on the heater at 06:30 for an hour' -> action turn_on, at_time 06:30, for_minutes 60. "
    "'turn on the boiler until 19:00' -> action turn_on, until_time 19:00. "
    "'turn on the AC from 20:00 until 22:00' -> action turn_on, at_time 20:00, until_time 22:00. "
    "Up to 24 hours ahead. The result says what was done now and gives the exact times of what was scheduled. "
    "The user gets a WhatsApp message when each scheduled action is carried out. Scheduling the same action "
    "for the same device again replaces the earlier one."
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
        v.Optional("name", description="Name of the device, written exactly like one of its names in the overview "
                                       "of the devices of this home, also when the user worded it differently"): str,
        v.Optional("area", description="Area name. Only together with domain, for all such devices in the area"): str,
        v.Optional("domain", description="Device type. Usually leave it out and pass just the name"):
            v.In(list(schedule.DOMAINS)),
        v.Optional("delay_minutes", description="The action starts this many minutes from now, for example 5, "
                                                "or 120 for 'in two hours'. Leave out to start now"):
            v.Coerce(float),
        v.Optional("at_time", description="The action starts at this 24-hour clock time HH:MM, for example 06:30: "
                                          "the next time the clock shows it"):
            str,
        v.Optional("for_minutes", description="Only for 'for N minutes / for an hour' requests: how many minutes "
                                              "the device stays on (turn_on) or off (turn_off). After that the "
                                              "opposite action is carried out automatically. Leave out when the "
                                              "device should simply stay that way"):
            v.Coerce(float),
        v.Optional("until_time", description="Only for 'until HH:MM' requests, instead of for_minutes: the 24-hour "
                                             "clock time at which the opposite action is carried out "
                                             "automatically, for example 19:00"):
            str,
    }


def cancel_fields(v: Any) -> dict:
    return {v.Optional("name", description="Device name. Leave out to cancel everything that is scheduled"): str}


class Scheduler:
    """The pending jobs of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str, texts: Callable[[], dict[str, str]],
                 notify: Callable[[str, str], Awaitable[Any]],
                 allowed: Callable[[str, str], Awaitable[bool]] | None = None) -> None:
        self.hass = hass
        self.jobs: dict[str, schedule.Job] = {}
        self._unsub: dict[str, Callable[[], None]] = {}
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry_id}.scheduled")
        self._texts = texts
        self._notify = notify  # (wa_id, text) -> sends the WhatsApp report
        self._allowed = allowed  # (wa_id, user id) -> still an allowed sender, linked to that same user?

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
            if self._allowed is not None and not await self._allowed(job.sender, job.user_id):
                # Taken off the allowed list, linked to another user, or their user was deactivated, after
                # asking: nothing more is done for that person and nothing is sent to that number. The one
                # exception is the turn-off that ends their own "turn on for a while", so that what they
                # turned on is not left on.
                if not job.closing:
                    _LOGGER.warning("WhatsApp: scheduled %s of %s dropped: the person who asked is no longer an "
                                    "allowed sender", job.action, job.entity_ids)
                    return
                text = await self._carry_out(job)
                _LOGGER.warning("WhatsApp scheduled %s of %s, asked by a person who is no longer an allowed "
                                "sender (no report sent): %s", job.action, job.entity_ids, text.replace("\n", " | "))
                return
            text = await self._carry_out(job)
            _LOGGER.info("WhatsApp scheduled %s of %s: %s", job.action, job.entity_ids, text.replace("\n", " | "))
            await self._notify(job.sender, text)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("WhatsApp: scheduled %s of %s failed", job.action, job.entity_ids)

    async def _carry_out(self, job: schedule.Job) -> str:
        t, now = self._texts(), time.time()
        if schedule.late_decision(job.action, job.due, now) == "skip":
            clock = dt_util.as_local(dt_util.utc_from_timestamp(job.due)).strftime("%H:%M")
            return schedule.missed_text(job.names, clock, t)
        results = await self.async_switch(job.action, job.entity_ids, job.names, job.user_id)
        return schedule.outcome_text(job.action, results, now - job.due > schedule.LATE_SECONDS, t)

    async def async_switch(self, action: str, entity_ids: list[str], names: list[str],
                           user_id: str) -> list[tuple[str, str]]:
        """Turn the devices on or off now and check what really happened: [(device name, outcome)]."""
        hass = self.hass
        want_on = action == "turn_on"

        def is_on(entity_id: str) -> bool | None:
            st = hass.states.get(entity_id)
            return truth._is_on(entity_id.split(".", 1)[0], st.state if st else None)  # noqa: SLF001

        # Checked again now: a device that was removed, or is no longer exposed to Assist, is not touched.
        allowed = [e for e in entity_ids
                   if hass.states.get(e) is not None and async_should_expose(hass, "conversation", e)]
        before = {e: is_on(e) for e in entity_ids}
        failed = False
        if allowed:
            try:
                # as the person who asked: their Home Assistant permissions apply, and the logbook shows who did it
                await hass.services.async_call("homeassistant", action, {"entity_id": allowed},
                                               blocking=True, context=Context(user_id=user_id))
            except Exception as err:  # noqa: BLE001
                failed = True
                _LOGGER.warning("WhatsApp: %s of %s raised %s: %s", action, allowed, type(err).__name__, err)
            waited = 0.0  # most devices report at once; only a slow or stuck one uses the whole wait
            while not failed and waited < VERIFY_WAIT and any(is_on(e) is not want_on for e in allowed):
                await asyncio.sleep(VERIFY_STEP)
                waited += VERIFY_STEP
        return [
            (name, schedule.outcome(want_on, before[e], is_on(e), failed or e not in allowed,
                                    e.split(".", 1)[0] in SLOW_DOMAINS))
            for e, name in zip(entity_ids, names)
        ]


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


def _all_names(hass: HomeAssistant, ent_reg: er.EntityRegistry, state: State) -> list[str]:
    """Every name Home Assistant itself accepts for this entity (its name and its aliases)."""
    ent = ent_reg.async_get(state.entity_id)
    names: list[Any] | None = None
    getter = getattr(intent, "async_get_entity_aliases", None)  # newer Home Assistant versions
    if getter is not None:
        try:
            # exactly Home Assistant's own list: an entity the user left without any name stays without one
            names = list(getter(hass, ent, state=state))
        except Exception:  # noqa: BLE001
            names = None
    if names is None:
        names = [state.name, getattr(ent, "name", None), *((ent.aliases if ent else None) or ())]
    return [n for n in names if isinstance(n, str) and n.strip()]


def _match(hass: HomeAssistant, name: str | None, area: str | None, domain: str | None,
           assistant: str) -> tuple[list[State], str | None]:
    """(matching exposed states, error text for the AI)."""
    every = list(schedule.DOMAINS)

    def find(wanted: str | None, domains: list[str]) -> intent.MatchTargetsResult:
        return intent.async_match_targets(hass, intent.MatchTargetsConstraints(
            name=wanted, area_name=area, domains=domains, assistant=assistant))

    result = find(name, [domain] if domain else every)
    close: list[str] = []
    not_found = (intent.MatchFailedReason.NAME, intent.MatchFailedReason.DOMAIN)
    if not result.is_match and name and result.no_match_reason in not_found:
        if domain:
            # The name is the stronger hint: an AI often says "light" for a light that is wired as a switch.
            result = find(name, every)
        other_kind = False
        if not result.is_match and result.no_match_reason == intent.MatchFailedReason.NAME:
            # A device of another kind (a TV, a cover ...) has exactly this name: that one was meant, so a
            # similar name of a device this tool can switch ("TV socket") is not taken instead.
            anywhere = intent.async_match_targets(hass, intent.MatchTargetsConstraints(name=name, assistant=assistant))
            other_kind = anywhere.is_match or anywhere.no_match_reason == intent.MatchFailedReason.DUPLICATE_NAME
        if other_kind:
            return [], (f"'{name}' is not a kind of device this tool can switch (it works for {SUPPORTED}), so nothing "
                        "was switched and nothing was scheduled. Tell the user it could not be scheduled; "
                        "do not pretend it was.")
        if not result.is_match and result.no_match_reason == intent.MatchFailedReason.NAME:
            # Home Assistant only accepts a name that is written exactly like the device's name or alias.
            # An AI may pass the user's words instead ("the balcony light"): find the one device that is meant.
            ent_reg = er.async_get(hass)
            devices = {s.entity_id: _all_names(hass, ent_reg, s) for s in hass.states.async_all(every)
                       if async_should_expose(hass, assistant, s.entity_id)}
            entity_id, close = schedule.resolve_name(name, devices)
            if entity_id:
                # an entity id is accepted as a name; the area and the exposure are checked again
                result = find(entity_id, every)
    if result.is_match:
        return [s for s in result.states if s.domain in schedule.DOMAINS], None
    reason = result.no_match_reason
    if close:
        return [], (f"No device is called '{name}', so nothing was switched and nothing was scheduled. The closest "
                    f"device names are: {'; '.join(close)}. If one of them is clearly what the user meant, call "
                    "this tool again with that name written exactly; otherwise ask the user which device they mean.")
    if reason == intent.MatchFailedReason.DUPLICATE_NAME:
        return [], f"More than one device is called {name}. Ask the user which one (for example by its area)."
    if reason == intent.MatchFailedReason.INVALID_AREA:
        return [], f"There is no area called {area}."
    return [], ("No matching device is exposed to the assistant, so nothing was switched and nothing was scheduled. "
                f"This tool works for {SUPPORTED}. Tell the user it could not be scheduled; do not pretend it was.")


def _logged(tool: str, args: dict[str, Any], res: dict) -> dict:
    """One debug line per tool call: what the AI asked for and what it got back."""
    _LOGGER.debug("WhatsApp tool %s %s -> %s", tool, {k: v for k, v in args.items() if v not in (None, "")},
                  (res.get("error") or (res.get("result") or {}).get("message") or "").replace("\n", " | "))
    return res


async def tool_schedule(hass: HomeAssistant, context: Context | None, args: dict[str, Any],
                        assistant: str = "conversation") -> dict:
    return _logged("ScheduleAction", args, await _schedule(hass, context, args, assistant))


async def _schedule(hass: HomeAssistant, context: Context | None, args: dict[str, Any], assistant: str) -> dict:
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
        start, end = schedule.plan(args.get("delay_minutes"), args.get("at_time"), args.get("for_minutes"),
                                   args.get("until_time"), now)
    except schedule.ScheduleError as err:
        return _fail(str(err))
    states, error = _match(hass, name, area, domain, assistant)
    if error:
        return _fail(error)
    if not states or len(states) > schedule.MAX_TARGETS:
        return _fail("Too many devices match. Ask the user to name one device." if states else
                     f"No matching device. Scheduling works for {SUPPORTED}.")
    ent_reg = er.async_get(hass)
    entity_ids = [s.entity_id for s in states]
    names = [_display_name(ent_reg, s) for s in states]
    # what happens later: the action itself (unless it starts now) and, for a limited time, its opposite
    steps = ([(action, start)] if start is not None else []) + (
        [(schedule.opposite(action), end)] if end is not None else [])
    jobs = [schedule.Job(id=secrets.token_hex(6), sender=sender, user_id=user_id, action=act,
                         entity_ids=list(entity_ids), names=list(names), due=due.timestamp(), created=time.time(),
                         closing=action == "turn_on" and act == "turn_off")
            for act, due in steps]
    scheduler: Scheduler = rt.scheduler
    added = sum(1 for job in jobs if not any(old.same_target(job) for old in scheduler.jobs.values()))
    if added and len(scheduler.pending(sender)) + added > schedule.MAX_PENDING:
        return _fail("Too many actions are already scheduled. Cancel some first.")

    lines: list[str] = []
    extra: dict[str, Any] = {}
    all_already = False  # asked "on for a while" for what was already on (or "off for a while" for what was off)
    if start is None:  # "for N minutes" / "until HH:MM" without a start time: the action itself happens now
        results = await scheduler.async_switch(action, entity_ids, names, user_id)
        if all(o == "error" for _, o in results):
            return _fail(f"Could not {action.replace('_', ' ')} {', '.join(names)}: Home Assistant refused the "
                         "command or the device is not available. Nothing was scheduled. Tell the user.")
        all_already = all(o == "already" for _, o in results)
        if not all_already:
            lines.append(schedule.now_text(action, results, rt.t))
        back = [i for i, (_, o) in enumerate(results) if o != "already"]
        if action == "turn_off" and 0 < len(back) < len(results):
            # several devices, some were off before: only what was really turned off comes back on
            for job in jobs:
                job.entity_ids, job.names = [entity_ids[i] for i in back], [names[i] for i in back]
        # "now" is read by the truth check (truth.py), like the result of the built-in on/off tools
        extra["now"] = {"action": action, "outcome": {n: o for n, o in results},
                        "targets": [{"id": e, "name": n} for e, n in zip(entity_ids, names)]}
    replaced = False
    scheduled = []
    for job, (act, due) in zip(jobs, steps):
        replaced = await scheduler.async_add(job) or replaced
        when = schedule.when_text(due, now, rt.t)
        lines.append(schedule.already_then_text(action, job.names, when, rt.t) if all_already else
                     schedule.set_text(act, job.names, when, rt.t))
        scheduled.append({"action": act, "devices": job.names, "time": when,
                          "minutes_from_now": round((due - now).total_seconds() / 60, 1)})
    return _ok("\n".join(lines), devices=names, scheduled=scheduled, replaced_earlier_schedule=replaced, **extra)


def _describe(rt: Any, jobs: list[schedule.Job]) -> list[tuple[str, list[str], str]]:
    now = dt_util.now()
    return [(j.action, j.names, schedule.when_text(dt_util.as_local(dt_util.utc_from_timestamp(j.due)), now, rt.t))
            for j in jobs]


async def tool_list(hass: HomeAssistant, context: Context | None) -> dict:
    return _logged("GetScheduledActions", {}, await _list(hass, context))


async def _list(hass: HomeAssistant, context: Context | None) -> dict:
    who = _who(hass, context)
    if who is None:
        return _fail("Scheduling is only available inside a WhatsApp conversation.")
    rt, sender, _ = who
    items = _describe(rt, rt.scheduler.pending(sender))
    return _ok(schedule.list_text(items, rt.t),
               scheduled=[{"action": a, "devices": n, "time": w} for a, n, w in items])


async def tool_cancel(hass: HomeAssistant, context: Context | None, args: dict[str, Any],
                      assistant: str = "conversation") -> dict:
    return _logged("CancelScheduledActions", args, await _cancel(hass, context, args, assistant))


async def _cancel(hass: HomeAssistant, context: Context | None, args: dict[str, Any], assistant: str) -> dict:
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
