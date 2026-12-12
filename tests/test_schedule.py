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


def test_plan_of_a_whole_request():
    def m(minutes):
        return NOW + timedelta(minutes=minutes)

    assert schedule.plan(None, None, 30, None, NOW) == (None, m(30))  # on for half an hour: now, and the opposite in 30
    assert schedule.plan(20, None, None, None, NOW) == (m(20), None)  # in 20 minutes, and it stays that way
    assert schedule.plan(30, None, 40, None, NOW) == (m(30), m(70))  # in half an hour, for 40 minutes
    start, end = schedule.plan(None, "23:30", 60, None, NOW)  # over midnight
    assert (start.hour, start.minute, end.hour, end.minute, end - start) == (23, 30, 0, 30, timedelta(hours=1))
    start, end = schedule.plan(None, "17:00", 120, None, NOW)  # 17:00 has passed today: both are tomorrow
    assert start.date() == end.date() == (NOW + timedelta(days=1)).date() and end - start == timedelta(hours=2)
    # 0 or "" = the AI did not use that field
    assert schedule.plan(0, "", 30, "", NOW) == (None, m(30))
    assert schedule.plan("20", None, 0, None, NOW) == (m(20), None)
    assert schedule.opposite("turn_on") == "turn_off" and schedule.opposite("turn_off") == "turn_on"


def test_plan_that_ends_at_a_clock_time():
    def at(hour, minute, days=0):
        return (NOW + timedelta(days=days)).replace(hour=hour, minute=minute, second=0)

    assert schedule.plan(None, None, None, "19:00", NOW) == (None, at(19, 0))  # on until 19:00: now, off at 19:00
    assert schedule.plan(None, None, None, "06:00", NOW) == (None, at(6, 0, 1))  # until tomorrow morning
    assert schedule.plan(None, "20:00", None, "22:00", NOW) == (at(20, 0), at(22, 0))  # from 20:00 until 22:00
    assert schedule.plan(None, "22:00", None, "06:00", NOW) == (at(22, 0), at(6, 0, 1))  # over the night
    # 09:00 has passed today, so the start is tomorrow and the end is after that start, never today at 11:00
    assert schedule.plan(None, "09:00", None, "11:00", NOW) == (at(9, 0, 1), at(11, 0, 1))
    start, end = schedule.plan(30, None, None, "19:00", NOW)  # in half an hour, until 19:00
    assert (start, end) == (NOW + timedelta(minutes=30), at(19, 0))


@pytest.mark.parametrize(("delay", "at", "length", "until"), [
    (None, None, None, None), (0, None, 0, ""), (0, "", None, None), (5, "18:00", 10, None), (None, None, -5, None),
    (None, None, 1441, None), (10, None, "long", None), (None, "soon", 10, None), (float("nan"), None, 10, None),
    (-1, None, 10, None), (None, None, 30, "19:00"), (None, None, None, "seven"), (10, None, None, "25:00"),
])
def test_plans_that_are_refused(delay, at, length, until):
    with pytest.raises(schedule.ScheduleError):
        schedule.plan(delay, at, length, until, NOW)


def test_text_of_what_was_done_right_away():
    assert schedule.now_text("turn_on", [("Boiler", "done")], EN) == "Turned on Boiler."
    assert schedule.now_text("turn_off", [("Lamp", "already"), ("Fan", "failed"), ("Bed", "already")], EN) == (
        "Lamp, Bed was already off.\nTried to turn off Fan, but it is still on.")
    assert schedule.now_text("turn_on", [("דוד", "done")], HE) == "הדלקתי את דוד."
    for kind in ("done", "already", "sent", "failed", "error"):
        for action in schedule.ACTIONS:
            assert schedule.now_text(action, [("X", kind)], HE) and schedule.now_text(action, [("X", kind)], EN)


def test_truth_check_reads_what_the_bridge_tool_did_right_away():
    from custom_components.whatsapp_assist import truth

    tool = "whatsapp_assist__ScheduleAction"
    res = {"success": True, "now": {"action": "turn_on", "targets": [{"id": "switch.boiler", "name": "Boiler"}]},
           "scheduled": [{"action": "turn_off", "devices": ["Boiler"], "time": "17:45"}]}
    # It was already on and a turn-off was scheduled: the tool said so to the AI itself. No note: "nothing was
    # changed" under an answer that has just scheduled a turn-off would contradict it.
    assert truth.truth_notes([(tool, res)], {"switch.boiler": "on"}, {"switch.boiler": "on"}, EN) == ([], False)
    notes, _ = truth.truth_notes([(tool, res)], {"switch.boiler": "off"}, {"switch.boiler": "off"}, EN)
    assert notes == [EN["truth_still_off"].format(name="Boiler")]
    assert truth.truth_notes([(tool, res)], {"switch.boiler": "off"}, {"switch.boiler": "on"}, EN) == ([], False)
    # scheduled for later only: nothing to compare now
    assert truth.truth_notes([(tool, {"success": True})], {}, {}, EN) == ([], False)
    # the built-in tool was a no-op next to something that did happen: said without "nothing was changed"
    done = {"data": {"success": [{"type": "entity", "id": "switch.boiler", "name": "Boiler"}]}}
    lamp = {"data": {"success": [{"type": "entity", "id": "light.lamp", "name": "Lamp"}]}}
    states = {"switch.boiler": "on", "light.lamp": "off"}
    assert truth.truth_notes([("intent__HassTurnOn", done), ("intent__HassTurnOn", lamp)], states,
                             {"switch.boiler": "on", "light.lamp": "on"}, EN) == (["Boiler was already on."], False)
    # the built-in tool keeps its meaning: everything was already on -> the note replaces the answer
    builtin = {"data": {"success": [{"type": "entity", "id": "switch.boiler", "name": "Boiler"}]}}
    assert truth.truth_notes([("intent__HassTurnOn", builtin)], {"switch.boiler": "on"}, {"switch.boiler": "on"},
                             EN)[1] is True


def test_device_meant_by_the_words_of_the_user():
    house = {"balcony": ["תאורת מרפסת", "אור מעל דלת המרפסת"], "living": ["אור סלון"], "boiler": ["דוד"],
             "ac": ["מזגן סלון"]}
    assert schedule.resolve_name("אור המרפסת", house) == ("balcony", [])  # said with "the", listed without it
    assert schedule.resolve_name("הדוד", house) == ("boiler", [])
    assert schedule.resolve_name("המזגן", house) == ("ac", [])  # there is only one
    assert schedule.resolve_name("אור הסלון!", house) == ("living", [])
    assert schedule.resolve_name("Living Room Lamp", {"a": ["living room lamp (corner)"], "b": ["Lamp"]})[0] == "a"
    # two devices fit: not guessed, both are offered
    key, close = schedule.resolve_name("אור", house)
    assert key is None and set(close) == {"אור סלון", "אור מעל דלת המרפסת"}
    # a name with exactly these words wins over a longer one
    assert schedule.resolve_name("אור הסלון", {"a": ["אור סלון"], "b": ["אור סלון פינתי"]}) == ("a", [])
    # no device holds all the words: nothing is guessed, the closest names are offered
    key, close = schedule.resolve_name("אור המרפסת", {"balcony": ["תאורת מרפסת"], "boiler": ["דוד"]})
    assert key is None and close == ["תאורת מרפסת"]
    assert schedule.resolve_name("", house) == (None, [])
    assert schedule.resolve_name("מקרר", house) == (None, [])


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
    closing = schedule.Job("a2", "15550001111", "user", "turn_off", ["switch.boiler"], ["Boiler"], 10.0, 1.0, True)
    assert schedule.Job.from_dict(closing.as_dict()).closing is True
    stored_by_an_earlier_build = {k: v for k, v in closing.as_dict().items() if k != "closing"}
    assert schedule.Job.from_dict(stored_by_an_earlier_build).closing is False
    assert schedule.Job.from_dict({**closing.as_dict(), "closing": "yes"}).closing is False  # only a real true counts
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
