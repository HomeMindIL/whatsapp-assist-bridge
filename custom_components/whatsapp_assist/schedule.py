"""Scheduled on/off actions: the pure logic (no Home Assistant imports, so it can be tested on its own).

The built-in Assist tools act now; they cannot do something later. So "turn the boiler on for 5 minutes"
ended with a boiler that stayed on. The bridge gives the AI its own tool for that: it turns a device on
or off at a later time (in N minutes, or at HH:MM), keeps the job across restarts and reports in the
WhatsApp chat what really happened when the time came. The Home Assistant side is in scheduler.py.

One call of the tool describes a whole request, in the words people use:
  "turn on the boiler for half an hour"          -> turn_on, for 30        = on now, off in 30 minutes
  "turn off the light for an hour"               -> turn_off, for 60       = off now, on again in an hour
  "turn off the AC in 20 minutes"                -> turn_off, delay 20     = off in 20 minutes
  "turn on the light in half an hour, for 40"    -> turn_on, delay 30, for 40 = on in 30 minutes, off in 70
  "turn on the heater from 20:00 until 22:00"    -> turn_on, at 20:00, until 22:00
So the AI never has to remember a second step or add times up: the opposite action is planned here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from difflib import SequenceMatcher

ACTIONS = ("turn_on", "turn_off")
# Only devices whose on/off state the bridge can verify afterwards (same list as the truth check).
# Locks, gates, covers and alarms are left out on purpose: nothing risky happens while nobody is watching.
DOMAINS = ("light", "switch", "fan", "input_boolean", "climate", "humidifier")
MAX_DELAY_MINUTES = 24 * 60
MAX_PENDING = 20  # per person
MAX_TARGETS = 20  # devices in one job
LATE_SECONDS = 5 * 60  # later than this (Home Assistant was down): say so in the report
LATE_ON_SKIP_SECONDS = 15 * 60  # a turn-on this late is skipped; a turn-off is always carried out


class ScheduleError(ValueError):
    """A request that cannot be scheduled. The text is for the AI, which explains it to the user."""


@dataclass
class Job:
    id: str
    sender: str  # WhatsApp id of the person who asked
    user_id: str  # their Home Assistant user: the action runs with that user's permissions
    action: str  # turn_on / turn_off
    entity_ids: list[str]
    names: list[str]  # display names, same order as entity_ids
    due: float  # epoch seconds
    created: float
    closing: bool = False  # the turn-off that ends a "turn on for a while" request of the same person

    def as_dict(self) -> dict:
        return {"id": self.id, "sender": self.sender, "user_id": self.user_id, "action": self.action,
                "entity_ids": list(self.entity_ids), "names": list(self.names), "due": self.due, "created": self.created,
                "closing": self.closing}

    @classmethod
    def from_dict(cls, d: dict) -> "Job | None":
        try:
            job = cls(id=str(d["id"]), sender=str(d["sender"]), user_id=str(d["user_id"]), action=str(d["action"]),
                      entity_ids=[str(e) for e in d["entity_ids"]], names=[str(n) for n in d["names"]],
                      due=float(d["due"]), created=float(d.get("created", 0)), closing=d.get("closing") is True)
        except (KeyError, TypeError, ValueError):
            return None
        if job.action not in ACTIONS or not job.entity_ids or len(job.names) != len(job.entity_ids):
            return None
        return job

    def same_target(self, other: "Job") -> bool:
        return (self.sender == other.sender and self.action == other.action
                and set(self.entity_ids) == set(other.entity_ids))


def parse_when(delay_minutes: object, at_time: object, now: datetime) -> datetime:
    """Exactly one of delay_minutes (number) / at_time ('HH:MM', the next time the clock shows it) -> due time."""
    has_delay = delay_minutes not in (None, "")
    has_time = at_time not in (None, "")
    if has_delay == has_time:
        raise ScheduleError("Pass exactly one of delay_minutes or at_time.")
    if has_delay:
        try:
            minutes = float(delay_minutes)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ScheduleError("delay_minutes must be a number of minutes.") from None
        if not 0 < minutes <= MAX_DELAY_MINUTES:
            raise ScheduleError("delay_minutes must be more than 0 and at most 1440 (24 hours).")
        return now + timedelta(minutes=minutes)
    return _clock(at_time, now, "at_time")


def _clock(value: object, after: datetime, label: str) -> datetime:
    """'HH:MM' -> the next time the clock shows it after `after`."""
    parts = str(value).strip().split(":")
    try:
        if len(parts) not in (2, 3):
            raise ValueError
        hour, minute = int(parts[0]), int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except ValueError:
        raise ScheduleError(f"{label} must be a 24-hour clock time such as 06:30 or 18:05.") from None
    due = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due <= after:
        due += timedelta(days=1)
    return due


_PUNCTUATION = str.maketrans({c: " " for c in "\"'׳״.,;:!?()[]{}-_/\\"})


def _words(name: object) -> frozenset[str]:
    """The words of a device name for a tolerant comparison: case, punctuation and the Hebrew "the" do not count."""
    words = set()
    for word in str(name).casefold().translate(_PUNCTUATION).split():
        if len(word) > 2 and word[0] == "ה":
            word = word[1:]  # "המרפסת" = "מרפסת"
        words.add(word)
    return frozenset(words)


def resolve_name(wanted: str, devices: dict[str, list[str]], limit: int = 6) -> tuple[str | None, list[str]]:
    """Which device is meant by a name that is not written exactly like any device name.

    devices = {key: [the names of that device]}. Returns (key of the one device that is meant, or None;
    the closest device names, to offer the AI when no single device is meant).

    People say "the balcony light" for a device called "Light above the balcony door". A device is meant
    when its name has exactly the words that were said, or else when every word that was said appears in
    one of its names - and no other device fits the same way. Anything less clear is not guessed.
    """
    want = _words(wanted)
    if not want:
        return None, []
    same: set[str] = set()
    holds: set[str] = set()
    ranked: list[tuple[float, str, str]] = []  # (score, best name of the device, key)
    plain = " ".join(sorted(want))
    for key, names in devices.items():
        best: tuple[float, str] | None = None
        for name in names:
            words = _words(name)
            if not words:
                continue
            if words == want:
                same.add(key)
            if want <= words:
                holds.add(key)
            score = len(want & words) / len(want | words) + 0.5 * SequenceMatcher(
                None, plain, " ".join(sorted(words))).ratio()
            if best is None or score > best[0]:
                best = (score, name)
        if best is not None:
            ranked.append((*best, key))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    for fits in (same, holds):
        if len(fits) == 1:
            return next(iter(fits)), []
        if fits:  # more than one device fits: not guessed, those are offered
            return None, [name for _, name, key in ranked if key in fits][:limit]
    return None, [name for score, name, _ in ranked[:limit] if score >= 0.35]


def opposite(action: str) -> str:
    return "turn_off" if action == "turn_on" else "turn_on"


def _minutes(value: object, label: str) -> float | None:
    """A number of minutes, or None when the AI left it out (some models send 0 or "" for "not used")."""
    if value in (None, ""):
        return None
    try:
        minutes = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ScheduleError(f"{label} must be a number of minutes.") from None
    if minutes == 0:
        return None
    if not 0 < minutes <= MAX_DELAY_MINUTES:
        raise ScheduleError(f"{label} must be more than 0 and at most 1440 (24 hours).")
    return minutes


def plan(delay_minutes: object, at_time: object, for_minutes: object, until_time: object,
         now: datetime) -> tuple[datetime | None, datetime | None]:
    """(when the action starts, when the opposite action follows).

    start None = right now (only together with an end). end None = the device stays that way.
    The end is counted from the start, so "at 23:30 for an hour" ends at 00:30 of the next day,
    "at 09:00 for two hours", asked at 10:00, ends tomorrow at 11:00 and not today, and
    "from 22:00 until 06:00" ends on the morning after that 22:00.
    """
    delay = _minutes(delay_minutes, "delay_minutes")
    length = _minutes(for_minutes, "for_minutes")
    until = until_time not in (None, "")
    if length is not None and until:
        raise ScheduleError("Pass only one of for_minutes or until_time.")
    if delay is None and at_time in (None, ""):
        if length is None and not until:
            raise ScheduleError("Pass when the action should start (delay_minutes or at_time), "
                                "how long it should last (for_minutes or until_time), or both.")
        start = None
    else:
        start = parse_when(delay, at_time, now)
    if until:
        return start, _clock(until_time, start or now, "until_time")
    return start, ((start or now) + timedelta(minutes=length) if length is not None else None)


def late_decision(action: str, due: float, now: float) -> str:
    """'run' or 'skip' for a job whose time has come (possibly long ago, when Home Assistant was down)."""
    if action == "turn_on" and now - due > LATE_ON_SKIP_SECONDS:
        return "skip"
    return "run"


def when_text(due: datetime, now: datetime, t: dict[str, str]) -> str:
    """'18:05', or 'tomorrow 06:00' when it is not today."""
    clock = due.strftime("%H:%M")
    return clock if due.date() == now.date() else t["sched_tomorrow"].format(time=clock)


def set_text(action: str, names: list[str], when: str, t: dict[str, str]) -> str:
    key = "sched_set_on" if action == "turn_on" else "sched_set_off"
    return t[key].format(name=", ".join(names), time=when)


def list_text(jobs: list[tuple[str, list[str], str]], t: dict[str, str]) -> str:
    """jobs = [(action, names, when text)]."""
    if not jobs:
        return t["sched_none"]
    lines = [t["sched_item_on" if a == "turn_on" else "sched_item_off"].format(name=", ".join(n), time=w)
             for a, n, w in jobs]
    return t["sched_list_head"] + "\n" + "\n".join(lines)


def outcome(want_on: bool, before_on: bool | None, after_on: bool | None, failed: bool, slow_device: bool) -> str:
    """What happened to one device: done / already / error / sent / failed.

    before_on / after_on: True, False or None (unknown or unavailable).
    failed: the Home Assistant action raised an error. slow_device: its state may lag (cloud ACs).
    """
    if before_on is want_on and after_on is want_on:
        return "already"
    if after_on is want_on:
        return "done"
    if failed:
        return "error"
    if slow_device or after_on is None:
        return "sent"  # the command went out, the new state is not confirmed yet
    return "failed"


def outcome_text(action: str, results: list[tuple[str, str]], late: bool, t: dict[str, str]) -> str:
    """results = [(device name, outcome)] -> the WhatsApp report, one line per kind of outcome."""
    suffix = "on" if action == "turn_on" else "off"
    lines = []
    for kind in ("done", "already", "sent", "failed", "error"):
        names = [n for n, o in results if o == kind]
        if names:
            lines.append(t[f"sched_{kind}_{suffix}"].format(name=", ".join(names)))
    if late and lines:
        lines.append(t["sched_late"])
    return "\n".join(lines)


def now_text(action: str, results: list[tuple[str, str]], t: dict[str, str]) -> str:
    """results = [(device name, outcome)] of an action carried out right away -> what to tell the user."""
    suffix = "on" if action == "turn_on" else "off"
    lines = []
    for kind in ("done", "already", "sent", "failed", "error"):
        names = [n for n, o in results if o == kind]
        if names:
            lines.append(t[f"sched_now_{kind}_{suffix}"].format(name=", ".join(names)))
    return "\n".join(lines)


def already_then_text(action: str, names: list[str], when: str, t: dict[str, str]) -> str:
    """Asked to turn on 'for a while' what was already on (or off what was off): nothing was switched now, and the
    opposite still happens when the time is over. One plain sentence, so that it cannot be read as two things."""
    key = "sched_now_already_on_then" if action == "turn_on" else "sched_now_already_off_then"
    return t[key].format(name=", ".join(names), time=when)


def missed_text(names: list[str], when: str, t: dict[str, str]) -> str:
    return t["sched_missed_on"].format(name=", ".join(names), time=when)
