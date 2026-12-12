"""Scheduled actions: the pure logic (times, late jobs, report texts) and the read-only tool names."""

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.whatsapp_assist import schedule
from custom_components.whatsapp_assist.fallback import is_read_only
from custom_components.whatsapp_assist.messages import texts

NOW = datetime(2026, 12, 12, 17, 40, 20, tzinfo=timezone(timedelta(hours=2)))
EN = texts("en")
HE = texts("he")


def test_delay_minutes():
    assert schedule.parse_when(5, None, NOW) == NOW + timedelta(minutes=5)
    assert schedule.parse_when("120", "", NOW) == NOW + timedelta(hours=2)
    assert schedule.parse_when(0.5, None, NOW) == NOW + timedelta(seconds=30)


def test_at_time_today_and_tomorrow():
    assert schedule.parse_when(None, "18:05", NOW) == NOW.replace(hour=18, minute=5, second=0)
    assert schedule.parse_when(None, "6:00", NOW) == (NOW + timedelta(days=1)).replace(hour=6, minute=0, second=0)
    # the minute that is running now means tomorrow, never "a few seconds ago"
    assert schedule.parse_when(None, "17:40", NOW) == (NOW + timedelta(days=1)).replace(second=0)


@pytest.mark.parametrize(("delay", "at"), [
    (None, None), (5, "18:00"), (0, None), (-3, None), (1441, None), ("soon", None),
    (None, "25:00"), (None, "18"), (None, "six"), (None, "18:61"),
])
def test_bad_times_are_refused(delay, at):
    with pytest.raises(schedule.ScheduleError):
        schedule.parse_when(delay, at, NOW)


def test_late_jobs():
    due = 1_000_000.0
    assert schedule.late_decision("turn_off", due, due + 6 * 3600) == "run"  # a boiler is never left on
    assert schedule.late_decision("turn_on", due, due + 60) == "run"
    assert schedule.late_decision("turn_on", due, due + 16 * 60) == "skip"


def test_outcome_of_one_device():
    assert schedule.outcome(False, True, False, False, False) == "done"
    assert schedule.outcome(False, False, False, False, False) == "already"
    assert schedule.outcome(False, True, True, False, False) == "failed"
    assert schedule.outcome(False, True, True, True, False) == "error"
    assert schedule.outcome(False, True, True, False, True) == "sent"  # cloud AC: state may lag
    assert schedule.outcome(True, False, None, False, False) == "sent"  # unavailable: not confirmed
    assert schedule.outcome(True, None, True, False, False) == "done"


def test_report_text():
    text = schedule.outcome_text("turn_off", [("Boiler", "done"), ("Lamp", "failed")], False, EN)
    assert text.splitlines() == [
        "⏰ As scheduled, I turned off Boiler.",
        "⚠️ I tried to turn off Lamp as scheduled, but it is still on. Please check.",
    ]
    late = schedule.outcome_text("turn_off", [("Boiler", "done")], True, EN)
    assert late.splitlines()[-1].startswith("(Carried out late")
    assert "הדוד" in schedule.outcome_text("turn_off", [("הדוד", "done")], False, HE)


def test_every_language_has_every_text():
    for lang in ("he",):
        from custom_components.whatsapp_assist.messages import TEXTS
        assert set(TEXTS["en"]) == set(TEXTS[lang])


def test_when_and_list_texts():
    assert schedule.when_text(NOW + timedelta(minutes=5), NOW, EN) == "17:45"
    assert schedule.when_text(NOW + timedelta(hours=13), NOW, EN) == "tomorrow 06:40"
    assert schedule.list_text([], EN) == "Nothing is scheduled."
    assert schedule.list_text([("turn_off", ["Boiler"], "17:45")], EN) == "Scheduled:\nTurn off Boiler at 17:45"


def test_job_round_trip_and_bad_storage():
    job = schedule.Job("a1", "15550001111", "user", "turn_off", ["switch.boiler"], ["Boiler"], 10.0, 1.0)
    assert schedule.Job.from_dict(job.as_dict()) == job
    assert schedule.Job.from_dict({"id": "x"}) is None
    assert schedule.Job.from_dict({**job.as_dict(), "action": "unlock"}) is None
    other = schedule.Job("b2", "15550001111", "user", "turn_off", ["switch.boiler"], ["Boiler"], 99.0, 2.0)
    assert job.same_target(other)
    assert not job.same_target(schedule.Job("c3", "15550002222", "u2", "turn_off", ["switch.boiler"], ["Boiler"], 99.0, 2.0))


def test_read_only_tool_names():
    for name in ("GetLiveContext", "homeassistant__GetLiveContext", "calendar__get_events", "todo_get_items",
                 "whatsapp_assist__GetScheduledActions", "WhatsappAssistGetScheduledActions", "llm__GetDateTime"):
        assert is_read_only(name), name
    for name in ("HassTurnOn", "intent__HassTurnOn", "whatsapp_assist__ScheduleAction",
                 "whatsapp_assist__CancelScheduledActions", "WhatsappAssistScheduleAction", "script__get_ready", "script__GetReady"):
        assert not is_read_only(name), name
