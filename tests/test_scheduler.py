"""Scheduled actions inside Home Assistant: the AI tools, the timers, storage and the WhatsApp reports.

The tools are called the way a conversation agent calls them (through the Assist API), so the tests cover
what an AI really gets. They run on current Home Assistant (tools from llm.py) and on older versions
(the same logic registered as intents).
"""

import asyncio
from dataclasses import fields
from datetime import timedelta
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent, llm
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

import custom_components.whatsapp_assist as bridge
from custom_components.whatsapp_assist import scheduler
from custom_components.whatsapp_assist.const import (
    CONF_ACCESS_TOKEN, CONF_APP_SECRET, CONF_LANGUAGE, CONF_MIRROR_PHONE, CONF_PHONE_NUMBER_ID, CONF_SENDERS,
    CONF_VERIFY_TOKEN, DOMAIN,
)

SENDER = "15550001111"  # a fictional number
OTHER = "15550002222"
LEGACY = hasattr(llm, "AssistAPI")  # older Home Assistant: the tools are intents
BOILER, LAMP, HIDDEN = "input_boolean.boiler", "input_boolean.lamp", "input_boolean.hidden"


@pytest.fixture
def sent():
    """Every payload the bridge posts to WhatsApp."""
    payloads: list[dict] = []

    async def fake_post(hass, rt, payload):
        payloads.append(payload)
        return {}

    with patch.object(bridge, "graph_post", fake_post), patch.object(scheduler, "VERIFY_WAIT", 0), \
            patch.object(scheduler, "OVERDUE_WAIT", 1):
        yield payloads


def texts_of(payloads: list[dict]) -> list[str]:
    return [p["text"]["body"] for p in payloads if p.get("type") == "text"]


@pytest.fixture
async def home(hass: HomeAssistant, hass_admin_user, sent, freezer):
    await hass.config.async_set_time_zone("Asia/Jerusalem")
    freezer.move_to("2026-12-12 15:40:20+00:00")  # 17:40:20 local
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {
        "boiler": {"name": "Boiler"}, "lamp": {"name": "Lamp"}, "hidden": {"name": "Hidden"}}})
    assert await async_setup_component(hass, "person", {"person": [
        {"id": "alex", "name": "Alex", "user_id": hass_admin_user.id}]})
    await hass.async_block_till_done()
    for entity_id, exposed in ((BOILER, True), (LAMP, True), (HIDDEN, False)):
        async_expose_entity(hass, "conversation", entity_id, exposed)
    entry = MockConfigEntry(domain=DOMAIN, data={
        CONF_PHONE_NUMBER_ID: "100", CONF_ACCESS_TOKEN: "test-token", CONF_APP_SECRET: "test-secret",
        CONF_VERIFY_TOKEN: "test-verify", CONF_SENDERS: f"{SENDER}=person.alex", CONF_LANGUAGE: "en",
        CONF_MIRROR_PHONE: False})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.user_id = hass_admin_user.id
    hass.entry = entry
    return hass


def rt_of(hass):
    return hass.data[DOMAIN]["rt"]


def whatsapp_turn(hass, sender: str = SENDER) -> Context:
    """A context that the bridge treats as 'a WhatsApp message of this person is being answered now'."""
    ctx = Context(user_id=hass.user_id)
    rt_of(hass).active[ctx.id] = (sender, hass.user_id)
    rt_of(hass).touch(sender, time.time())  # they just wrote: the 24 h window for free-form replies is open
    return ctx


async def assist_api(hass, ctx):
    kwargs = {"platform": "test", "context": ctx, "language": "en", "assistant": "conversation", "device_id": None}
    if "user_prompt" in {f.name for f in fields(llm.LLMContext)}:
        kwargs["user_prompt"] = None
    return await llm.async_get_api(hass, "assist", llm.LLMContext(**kwargs))


def find_tool(api, suffix: str):
    return next((t for t in api.tools if t.name.endswith(suffix)), None)


async def call(hass, ctx, suffix: str, **args) -> tuple[bool, str, dict]:
    """Call one of the bridge's tools like an AI would. Returns (ok, message or error, raw data)."""
    api = await assist_api(hass, ctx)
    tool = find_tool(api, suffix)
    assert tool is not None, f"{suffix} is not offered: {[t.name for t in api.tools]}"
    try:
        res = await api.async_call_tool(llm.ToolInput(tool_name=tool.name, tool_args=args))
    except HomeAssistantError as err:  # older versions: a refused intent raises
        return False, str(err), {}
    data = getattr(res, "data", res)
    if LEGACY:
        return True, data["speech"]["plain"]["speech"], data
    if not data.get("success"):
        return False, data["error"], data
    return True, data["result"]["message"], data


async def forward(hass, freezer, **delta) -> None:
    freezer.tick(timedelta(**delta))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    await hass.async_block_till_done()


async def turn(hass, entity_id: str, on: bool) -> None:
    await hass.services.async_call("input_boolean", "turn_on" if on else "turn_off", {"entity_id": entity_id},
                                   blocking=True)


async def test_tools_are_offered_only_while_a_whatsapp_message_is_answered(home):
    api = await assist_api(home, whatsapp_turn(home))
    names = [t.name for t in api.tools]
    for suffix in ("ScheduleAction", "GetScheduledActions", "CancelScheduledActions"):
        assert find_tool(api, suffix) is not None, names
    other_chat = Context(user_id=home.user_id)
    if not LEGACY:
        assert not [t.name for t in (await assist_api(home, other_chat)).tools if "Schedule" in t.name]
    ok, error, _ = await call_outside(home, other_chat)
    assert not ok and "WhatsApp" in error


async def call_outside(hass, ctx):
    """A call that does not come from a WhatsApp turn (a voice assistant, another chat)."""
    if LEGACY:
        return await call(hass, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    res = await scheduler.tool_schedule(hass, ctx, {"action": "turn_off", "name": "Boiler", "delay_minutes": 5})
    return res["success"], res.get("error", ""), res


async def test_tool_parameters_can_be_sent_to_an_ai(home):
    """The schema of the tool converts to JSON schema the same way the AI integrations do it."""
    api = await assist_api(home, whatsapp_turn(home))
    tool = find_tool(api, "ScheduleAction")
    if LEGACY:
        from voluptuous_openapi import convert
        spec = convert(tool.parameters, custom_serializer=api.custom_serializer)
    else:
        import probatio
        spec = probatio.to_openapi(tool.parameters, custom_serializer=api.custom_serializer)
    assert spec["required"] == ["action"]
    assert spec["properties"]["action"]["enum"] == ["turn_on", "turn_off"]
    assert spec["properties"]["delay_minutes"]["type"] == "number"
    assert spec["properties"]["at_time"]["type"] == "string"
    assert spec["properties"]["for_minutes"]["type"] == "number"
    assert spec["properties"]["until_time"]["type"] == "string"
    assert "for 30 minutes" in tool.description and "for an hour" in tool.description


async def test_boiler_for_five_minutes(home, sent, freezer):
    """The case from the field: 'turn on the boiler for 5 minutes' must end with the boiler off.

    Here in two steps (the normal turn-on tool, then a scheduled turn-off); the tests below do it in one call.
    """
    ctx = whatsapp_turn(home)
    await turn(home, BOILER, True)  # the AI's normal "turn on" tool
    ok, message, data = await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    assert ok, message
    assert message == "Scheduled: turn off Boiler at 17:45."
    if not LEGACY:
        assert data["devices"] == ["Boiler"] and "now" not in data
        assert data["scheduled"] == [
            {"action": "turn_off", "devices": ["Boiler"], "time": "17:45", "minutes_from_now": 5}]

    await forward(home, freezer, minutes=4, seconds=50)
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == []

    await forward(home, freezer, seconds=15)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent) == ["⏰ As scheduled, I turned off Boiler."]
    assert sent[-1]["to"] == SENDER
    assert rt_of(home).scheduler.jobs == {}


async def test_on_for_a_limited_time_in_one_call(home, sent, freezer):
    """'turn on the boiler for half an hour': one call turns it on now and plans the turn-off."""
    ok, message, data = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler",
                                   for_minutes=30)
    assert ok, message
    assert message == "Turned on Boiler.\nScheduled: turn off Boiler at 18:10."
    assert home.states.get(BOILER).state == "on"
    if not LEGACY:
        assert data["scheduled"] == [
            {"action": "turn_off", "devices": ["Boiler"], "time": "18:10", "minutes_from_now": 30}]
        assert data["now"]["action"] == "turn_on" and data["now"]["outcome"] == {"Boiler": "done"}
        assert data["now"]["targets"] == [{"id": BOILER, "name": "Boiler"}]
    await forward(home, freezer, minutes=29, seconds=50)
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == []
    await forward(home, freezer, seconds=15)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent) == ["⏰ As scheduled, I turned off Boiler."]
    assert rt_of(home).scheduler.jobs == {}


async def test_off_for_a_limited_time(home, sent, freezer):
    """The opposite request, 'turn off the lamp for an hour': off now, on again by itself."""
    await turn(home, LAMP, True)
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Lamp",
                                for_minutes=60)
    assert ok and message == "Turned off Lamp.\nScheduled: turn on Lamp at 18:40."
    assert home.states.get(LAMP).state == "off"
    await forward(home, freezer, minutes=59, seconds=50)
    assert home.states.get(LAMP).state == "off"
    await forward(home, freezer, seconds=15)
    assert home.states.get(LAMP).state == "on"
    assert texts_of(sent) == ["⏰ As scheduled, I turned on Lamp."]


async def test_later_and_for_a_limited_time(home, sent, freezer):
    """Two kinds of time in one request, 'turn on the lamp in half an hour, for 40 minutes': nothing happens now."""
    ctx = whatsapp_turn(home)
    ok, message, data = await call(home, ctx, "ScheduleAction", action="turn_on", name="Lamp", delay_minutes=30,
                                   for_minutes=40)
    assert ok and message == "Scheduled: turn on Lamp at 18:10.\nScheduled: turn off Lamp at 18:50."
    if not LEGACY:
        assert "now" not in data
        assert [(x["action"], x["minutes_from_now"]) for x in data["scheduled"]] == [("turn_on", 30), ("turn_off", 70)]
    assert home.states.get(LAMP).state == "off"
    assert (await call(home, ctx, "GetScheduledActions"))[1] == (
        "Scheduled:\nTurn on Lamp at 18:10\nTurn off Lamp at 18:50")

    await forward(home, freezer, minutes=30, seconds=1)
    assert home.states.get(LAMP).state == "on"
    assert texts_of(sent) == ["⏰ As scheduled, I turned on Lamp."]
    await forward(home, freezer, minutes=39)
    assert home.states.get(LAMP).state == "on"
    await forward(home, freezer, minutes=1, seconds=1)
    assert home.states.get(LAMP).state == "off"
    assert texts_of(sent)[-1] == "⏰ As scheduled, I turned off Lamp."
    assert rt_of(home).scheduler.jobs == {}


async def test_later_and_for_a_limited_time_the_other_way(home, sent, freezer):
    """'turn off the lamp in 10 minutes, for half an hour'."""
    await turn(home, LAMP, True)
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Lamp",
                                delay_minutes=10, for_minutes=30)
    assert ok and message == "Scheduled: turn off Lamp at 17:50.\nScheduled: turn on Lamp at 18:20."
    await forward(home, freezer, minutes=10, seconds=1)
    assert home.states.get(LAMP).state == "off"
    await forward(home, freezer, minutes=30)
    assert home.states.get(LAMP).state == "on"
    assert texts_of(sent) == ["⏰ As scheduled, I turned off Lamp.", "⏰ As scheduled, I turned on Lamp."]


async def test_clock_time_and_length_count_from_the_start(home, sent, freezer):
    """Asked at 17:40: 'on at 17:00 for an hour' is tomorrow 17:00 to 18:00, never an 'off' today at 18:00."""
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Lamp",
                                at_time="17:00", for_minutes=60)
    assert ok and message == ("Scheduled: turn on Lamp at tomorrow 17:00.\n"
                              "Scheduled: turn off Lamp at tomorrow 18:00.")
    on_job, off_job = rt_of(home).scheduler.pending(SENDER)
    assert (on_job.action, off_job.action) == ("turn_on", "turn_off")
    assert off_job.due - on_job.due == 3600
    await forward(home, freezer, hours=1)  # today 18:40: nothing happened
    assert texts_of(sent) == [] and len(rt_of(home).scheduler.jobs) == 2


async def test_on_until_a_clock_time(home, sent, freezer):
    """'turn on the boiler until 19:00': on now, off at 19:00."""
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler",
                                until_time="19:00")
    assert ok and message == "Turned on Boiler.\nScheduled: turn off Boiler at 19:00."
    assert home.states.get(BOILER).state == "on"
    await forward(home, freezer, hours=1, minutes=19)  # 18:59
    assert home.states.get(BOILER).state == "on"
    await forward(home, freezer, minutes=1)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent) == ["⏰ As scheduled, I turned off Boiler."]


async def test_from_a_clock_time_until_a_clock_time(home, sent, freezer):
    """'turn on the lamp from 20:00 until 22:00'."""
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Lamp",
                                at_time="20:00", until_time="22:00")
    assert ok and message == "Scheduled: turn on Lamp at 20:00.\nScheduled: turn off Lamp at 22:00."
    assert home.states.get(LAMP).state == "off"
    await forward(home, freezer, hours=2, minutes=20)  # 20:00:20
    assert home.states.get(LAMP).state == "on"
    await forward(home, freezer, hours=2)
    assert home.states.get(LAMP).state == "off"
    assert texts_of(sent) == ["⏰ As scheduled, I turned on Lamp.", "⏰ As scheduled, I turned off Lamp."]


async def test_group_turned_off_for_a_while_brings_back_only_what_was_on(home, sent, freezer):
    """'turn off everything in the den for 15 minutes': a device that was off before is not turned on afterwards."""
    from homeassistant.helpers import area_registry as ar, entity_registry as er

    den = ar.async_get(home).async_create("Den")
    for entity_id in (BOILER, LAMP):
        er.async_get(home).async_update_entity(entity_id, area_id=den.id)
    await turn(home, BOILER, True)  # the lamp stays off
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", area="Den",
                                domain="input_boolean", for_minutes=15)
    assert ok and message == "Turned off Boiler.\nLamp was already off.\nScheduled: turn on Boiler at 17:55."
    await forward(home, freezer, minutes=15, seconds=1)
    assert (home.states.get(BOILER).state, home.states.get(LAMP).state) == ("on", "off")
    assert texts_of(sent) == ["⏰ As scheduled, I turned on Boiler."]

    # the other direction is the safe one: after "on for a while" everything is turned off
    await turn(home, BOILER, True)
    await turn(home, LAMP, False)
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", area="Den",
                                domain="input_boolean", for_minutes=15)
    assert ok and "was already on" in message and "Turned on Lamp." in message
    await forward(home, freezer, minutes=15, seconds=1)
    assert (home.states.get(BOILER).state, home.states.get(LAMP).state) == ("off", "off")


async def test_turned_off_for_a_while_when_it_was_already_off(home, sent, freezer):
    """One named device that was off already: it was asked for by name, so it is still turned on afterwards."""
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Lamp",
                                for_minutes=20)
    assert ok and message == "Lamp was already off.\nScheduled: turn on Lamp at 18:00."
    await forward(home, freezer, minutes=20, seconds=1)
    assert home.states.get(LAMP).state == "on"


def set_names(hass, entity_id: str, *aliases: str) -> None:
    from homeassistant.helpers import entity_registry as er

    er.async_get(hass).async_update_entity(entity_id, aliases=list(aliases))


async def test_device_name_in_the_words_of_the_user(home, sent, freezer, caplog):
    """The light is called 'תאורת מרפסת' and 'אור מעל דלת המרפסת', the user says 'אור המרפסת'."""
    caplog.set_level("DEBUG", logger="custom_components.whatsapp_assist.scheduler")
    set_names(home, LAMP, "תאורת מרפסת", "אור מעל דלת המרפסת")
    ctx = whatsapp_turn(home)
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="אור המרפסת", for_minutes=1)
    assert ok, message
    assert "17:41" in message and "תאורת מרפסת" in message
    assert (home.states.get(LAMP).state, home.states.get(BOILER).state) == ("on", "off")
    assert "WhatsApp tool ScheduleAction" in caplog.text and "for_minutes" in caplog.text  # for field reports
    ok, message, _ = await call(home, ctx, "CancelScheduledActions", name="אור המרפסת")
    assert ok and message.startswith("Cancelled:") and rt_of(home).scheduler.jobs == {}
    # and written exactly like one of its names, as Home Assistant itself expects
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_off", name="תאורת מרפסת", delay_minutes=1)
    assert ok, message
    await forward(home, freezer, minutes=1, seconds=1)
    assert home.states.get(LAMP).state == "off"


async def test_wrong_device_type_next_to_a_good_name(home, sent, freezer):
    """An AI often says "light" for a light that is wired as a switch: the name decides."""
    ctx = whatsapp_turn(home)
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="Lamp", domain="light",
                                for_minutes=1)
    assert ok and message.startswith("Turned on Lamp."), message
    set_names(home, BOILER, "תאורת מרפסת", "אור מעל דלת המרפסת")
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="אור המרפסת", domain="switch",
                                for_minutes=1)
    assert ok and home.states.get(BOILER).state == "on", message
    if not LEGACY:  # the built-in tools take a list of types, so an AI may send one here too
        ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_off", name="Lamp",
                                    domain=["light"], delay_minutes=1)
        assert ok and message == "Scheduled: turn off Lamp at 17:41.", message


async def test_device_of_another_kind_is_not_swapped_for_a_similar_name(home, sent, freezer):
    """'Turn on the TV for an hour': the TV cannot be timed, and the 'TV socket' switch is not taken instead."""
    home.states.async_set("media_player.tv", "off", {"friendly_name": "TV"})
    async_expose_entity(home, "conversation", "media_player.tv", True)
    set_names(home, LAMP, "TV socket")
    ctx = whatsapp_turn(home)
    ok, error, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="TV", for_minutes=60)
    assert not ok and "not a kind of device" in error and "could not be scheduled" in error
    assert home.states.get(LAMP).state == "off" and rt_of(home).scheduler.jobs == {}
    # the socket itself, in the user's words, is still found
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="the TV socket", for_minutes=60)
    assert not ok  # "the" is an extra English word: not all the words are in the name, so it is not guessed
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="socket", for_minutes=60)
    assert ok and home.states.get(LAMP).state == "on", message


async def test_unclear_device_name_is_not_guessed(home, sent, freezer):
    ctx = whatsapp_turn(home)
    set_names(home, LAMP, "תאורת מרפסת")  # does not hold the word "אור"
    ok, error, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="אור המרפסת", for_minutes=1)
    assert not ok and "nothing was switched" in error and "תאורת מרפסת" in error
    assert "Boiler" not in error  # only names that are close are offered

    set_names(home, LAMP, "אור מרפסת קדמית")
    set_names(home, BOILER, "אור מרפסת אחורית")  # now two devices fit the words
    ok, error, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="אור המרפסת", delay_minutes=5)
    assert not ok and "אור מרפסת קדמית" in error and "אור מרפסת אחורית" in error

    set_names(home, HIDDEN, "אור מחסן")  # not exposed to the assistant: never found this way, never offered
    ok, error, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="המחסן", for_minutes=1)
    assert not ok and "אור מחסן" not in error
    assert {home.states.get(e).state for e in (BOILER, LAMP, HIDDEN)} == {"off"}
    assert rt_of(home).scheduler.jobs == {}


async def test_limited_time_when_it_was_already_on(home, sent, freezer):
    await turn(home, BOILER, True)
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler",
                                for_minutes=10)
    assert ok and message == "Boiler was already on.\nScheduled: turn off Boiler at 17:50."
    await forward(home, freezer, minutes=10, seconds=1)
    assert home.states.get(BOILER).state == "off"


async def test_limited_time_again_replaces_the_earlier_turn_off(home, sent, freezer):
    ctx = whatsapp_turn(home)
    await call(home, ctx, "ScheduleAction", action="turn_on", name="Boiler", for_minutes=30)
    await forward(home, freezer, minutes=10)
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="Boiler", for_minutes=60)
    assert ok and message == "Boiler was already on.\nScheduled: turn off Boiler at 18:50."
    assert len(rt_of(home).scheduler.jobs) == 1
    await forward(home, freezer, minutes=25)  # 18:15: the first turn-off (18:10) is gone
    assert home.states.get(BOILER).state == "on"
    await forward(home, freezer, minutes=36)
    assert home.states.get(BOILER).state == "off"
    assert len(texts_of(sent)) == 1


async def test_nothing_is_scheduled_when_the_device_cannot_be_switched_now(home, sent, freezer):
    with patch("homeassistant.core.ServiceRegistry.async_call", side_effect=HomeAssistantError("boom")):
        ok, error, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler",
                                  for_minutes=10)
    assert not ok and "Nothing was scheduled" in error
    assert home.states.get(BOILER).state == "off"
    assert rt_of(home).scheduler.jobs == {}


async def test_zero_means_the_field_is_not_used(home, sent, freezer):
    """Some AI models fill the numbers they do not need with 0."""
    ctx = whatsapp_turn(home)
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="Boiler", delay_minutes=0,
                                for_minutes=10)
    assert ok and message == "Turned on Boiler.\nScheduled: turn off Boiler at 17:50."
    ok, message, _ = await call(home, ctx, "ScheduleAction", action="turn_on", name="Lamp", delay_minutes=5,
                                for_minutes=0)
    assert ok and message == "Scheduled: turn on Lamp at 17:45."
    assert home.states.get(LAMP).state == "off"


async def test_action_runs_as_the_person_who_asked(home, freezer):
    events = []
    home.bus.async_listen("state_changed", lambda e: events.append(e) if e.data["entity_id"] == BOILER else None)
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler", delay_minutes=2)
    await forward(home, freezer, minutes=2, seconds=1)
    assert home.states.get(BOILER).state == "on"
    assert events[-1].context.user_id == home.user_id
    # and so does the part of a "for N minutes" request that happens right away
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Boiler", for_minutes=5)
    assert home.states.get(BOILER).state == "off"
    assert events[-1].context.user_id == home.user_id


async def test_clock_time_tomorrow(home, sent, freezer):
    ok, message, _ = await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="boiler",
                                at_time="06:00")
    assert ok and message == "Scheduled: turn on Boiler at tomorrow 06:00."
    await forward(home, freezer, hours=12, minutes=19)
    assert home.states.get(BOILER).state == "off"
    await forward(home, freezer, minutes=1)
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == ["⏰ As scheduled, I turned on Boiler."]


async def test_device_that_is_not_exposed_is_refused(home):
    ctx = whatsapp_turn(home)
    for name in ("Hidden", "Garage door"):
        ok, error, _ = await call(home, ctx, "ScheduleAction", action="turn_off", name=name, delay_minutes=5)
        assert not ok and "could not be scheduled" in error
    assert rt_of(home).scheduler.jobs == {}


@pytest.mark.parametrize("args", [
    {"action": "turn_off", "name": "Boiler"},  # no time
    {"action": "turn_off", "name": "Boiler", "delay_minutes": 5, "at_time": "18:00"},  # two times
    {"action": "turn_off", "name": "Boiler", "delay_minutes": 5000},  # more than a day
    {"action": "turn_on", "name": "Boiler", "for_minutes": 5000},
    {"action": "turn_on", "name": "Boiler", "for_minutes": 30, "until_time": "19:00"},  # two ends
    {"action": "turn_on", "name": "Boiler", "until_time": "later"},
    {"action": "turn_on", "name": "Boiler", "delay_minutes": 0},  # "now" without a length: not for this tool
    {"action": "turn_on", "name": "Hidden", "for_minutes": 5},  # not exposed to the assistant
    {"action": "turn_off", "name": "Boiler", "at_time": "soon"},
    {"action": "turn_off", "delay_minutes": 5},  # no device
    {"action": "turn_off", "area": "Kitchen", "delay_minutes": 5},  # a whole area needs a device type
])
async def test_requests_that_cannot_be_scheduled(home, args):
    ok, error, _ = await call(home, whatsapp_turn(home), "ScheduleAction", **args)
    assert not ok and error
    assert rt_of(home).scheduler.jobs == {}
    assert {home.states.get(e).state for e in (BOILER, LAMP, HIDDEN)} == {"off"}  # and nothing was switched


async def test_same_request_again_replaces_the_earlier_one(home, sent, freezer):
    ctx = whatsapp_turn(home)
    await turn(home, BOILER, True)
    await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    ok, message, data = await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=10)
    assert ok and message.endswith("17:50.")
    assert len(rt_of(home).scheduler.jobs) == 1
    await forward(home, freezer, minutes=6)
    assert home.states.get(BOILER).state == "on"  # the 5-minute one is gone
    await forward(home, freezer, minutes=5)
    assert home.states.get(BOILER).state == "off"
    assert len(texts_of(sent)) == 1


async def test_list_and_cancel(home, sent, freezer):
    ctx = whatsapp_turn(home)
    ok, message, _ = await call(home, ctx, "GetScheduledActions")
    assert ok and message == "Nothing is scheduled."
    await turn(home, BOILER, True)
    await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    await call(home, ctx, "ScheduleAction", action="turn_on", name="Lamp", at_time="19:00")
    ok, message, _ = await call(home, ctx, "GetScheduledActions")
    assert message == "Scheduled:\nTurn off Boiler at 17:45\nTurn on Lamp at 19:00"

    # another person sees and cancels only their own
    theirs = whatsapp_turn(home, OTHER)
    assert (await call(home, theirs, "GetScheduledActions"))[1] == "Nothing is scheduled."
    assert (await call(home, theirs, "CancelScheduledActions"))[1] == "There was nothing scheduled to cancel."
    assert len(rt_of(home).scheduler.jobs) == 2

    ok, message, _ = await call(home, ctx, "CancelScheduledActions", name="boiler")
    assert ok and message == "Cancelled:\nTurn off Boiler at 17:45"
    await forward(home, freezer, minutes=6)
    assert home.states.get(BOILER).state == "on"  # cancelled: nothing happened
    ok, message, _ = await call(home, ctx, "CancelScheduledActions")
    assert message == "Cancelled:\nTurn on Lamp at 19:00"
    assert rt_of(home).scheduler.jobs == {}
    assert texts_of(sent) == []


async def test_already_off_is_reported_honestly(home, sent, freezer):
    ctx = whatsapp_turn(home)
    await turn(home, BOILER, True)
    await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    await turn(home, BOILER, False)  # someone turned it off by hand in the meantime
    await forward(home, freezer, minutes=5, seconds=1)
    assert texts_of(sent) == ["⏰ It was time to turn off Boiler, but it was already off."]


async def test_failure_is_reported(home, sent, freezer):
    ctx = whatsapp_turn(home)
    await turn(home, BOILER, True)
    await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    with patch("homeassistant.core.ServiceRegistry.async_call", side_effect=HomeAssistantError("boom")):
        await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == ["⚠️ I could not turn off Boiler as scheduled. Please check."]


async def test_device_hidden_from_assist_in_the_meantime_is_not_touched(home, sent, freezer):
    await turn(home, BOILER, True)
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    async_expose_entity(home, "conversation", BOILER, False)
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == ["⚠️ I could not turn off Boiler as scheduled. Please check."]


async def take_off_the_allowed_list(hass) -> None:
    """The owner replaces the allowed number by another one; the integration reloads."""
    hass.config_entries.async_update_entry(hass.entry, data={**hass.entry.data, CONF_SENDERS: f"{OTHER}=person.alex"})
    await hass.async_block_till_done()
    assert SENDER not in rt_of(hass).senders and len(rt_of(hass).scheduler.jobs) >= 1


async def test_nothing_is_turned_on_for_a_person_who_was_taken_off_the_allowed_list(home, sent, freezer, caplog):
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler", delay_minutes=5)
    allowed = rt_of(home).scheduler._allowed
    assert await allowed(SENDER, home.user_id)
    assert not await allowed(SENDER, "another-user")  # the person was linked to another user
    assert not await allowed(OTHER, home.user_id)
    await take_off_the_allowed_list(home)
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
    assert sent == [] and not rt_of(home).scheduler.jobs  # dropped, and nothing was sent to that number
    own = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("custom_components.whatsapp_assist"))
    assert "no longer an allowed sender" in own and SENDER not in own  # the bridge's log never holds a phone number


async def test_what_they_turned_on_for_a_while_is_still_turned_off(home, sent, freezer):
    """'On for 5 minutes', then the person is removed: the boiler must not stay on, and they get no report."""
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler", for_minutes=5)
    assert home.states.get(BOILER).state == "on"
    assert [j.closing for j in rt_of(home).scheduler.jobs.values()] == [True]
    await take_off_the_allowed_list(home)
    assert [j.closing for j in rt_of(home).scheduler.jobs.values()] == [True]  # kept across the reload
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
    assert sent == []


async def test_any_other_turn_off_is_dropped_for_a_person_who_was_taken_off_the_allowed_list(home, sent, freezer):
    """A turn-off that was asked for by itself ('turn off the camera plug at 03:00') is not a closing one."""
    await turn(home, BOILER, True)
    await turn(home, LAMP, True)
    ctx = whatsapp_turn(home)
    await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    await call(home, ctx, "ScheduleAction", action="turn_off", name="Lamp", for_minutes=5)  # off now, back on later
    assert home.states.get(LAMP).state == "off"
    assert [j.closing for j in rt_of(home).scheduler.jobs.values()] == [False, False]
    await take_off_the_allowed_list(home)
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "on" and home.states.get(LAMP).state == "off"
    assert sent == [] and not rt_of(home).scheduler.jobs


async def test_person_whose_user_was_deactivated_is_not_served(home, sent, freezer):
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler", delay_minutes=5)
    user = await home.auth.async_get_user(home.user_id)
    await home.auth.async_update_user(user, is_active=False)
    assert not await rt_of(home).scheduler._allowed(SENDER, home.user_id)
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off" and sent == []
    # and a message from them does not reach the agent
    message = {"id": "wamid.test9", "from": SENDER, "type": "text", "timestamp": str(int(time.time())),
               "text": {"body": "turn on the boiler"}}
    with patch.object(bridge.conversation, "async_converse", side_effect=AssertionError("the agent was called")):
        await bridge.handle_message(home, rt_of(home), message)
    assert sent == [] and home.states.get(BOILER).state == "off"


async def test_report_never_goes_to_a_number_that_is_not_allowed(home, sent):
    whatsapp_turn(home)  # the allowed person just wrote, so a free-form message can be sent to them
    await rt_of(home).scheduler._notify(OTHER, "text")
    assert sent == []
    await rt_of(home).scheduler._notify(SENDER, "text")
    assert texts_of(sent) == ["text"]


async def test_deleting_the_integration_leaves_nothing_in_storage(hass_storage, home, sent, freezer):
    await turn(home, BOILER, True)
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    assert f"{DOMAIN}.{home.entry.entry_id}.scheduled" in hass_storage
    assert await home.config_entries.async_remove(home.entry.entry_id)
    await home.async_block_till_done()
    assert not [key for key in hass_storage if key.startswith(f"{DOMAIN}.")]
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "on" and sent == []  # the schedule went with the integration


async def test_outside_the_24_hour_window_the_report_uses_the_template(home, sent, freezer):
    await turn(home, BOILER, True)
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    rt_of(home).last_inbound.clear()  # as if the person last wrote more than a day ago
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
    (payload,) = [p for p in sent if p.get("type") == "template"]
    assert payload["template"]["components"][0]["parameters"][0]["text"] == "⏰ As scheduled, I turned off Boiler."


async def test_jobs_survive_a_reload(home, sent, freezer):
    await turn(home, BOILER, True)
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    assert await home.config_entries.async_reload(home.entry.entry_id)
    await home.async_block_till_done()
    assert len(rt_of(home).scheduler.jobs) == 1
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent) == ["⏰ As scheduled, I turned off Boiler."]  # once, not from the old runtime too


async def test_home_assistant_was_down_at_the_time(home, sent, freezer):
    """A late turn-off is still carried out (and says so); a late turn-on is skipped and reported."""
    ctx = whatsapp_turn(home)
    await turn(home, BOILER, True)
    await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    await call(home, ctx, "ScheduleAction", action="turn_on", name="Lamp", at_time="18:00")
    assert await home.config_entries.async_unload(home.entry.entry_id)
    freezer.tick(timedelta(hours=2))  # "down" for two hours
    assert await home.config_entries.async_setup(home.entry.entry_id)
    await home.async_block_till_done()
    assert home.states.get(BOILER).state == "on"  # waits a moment for the devices to come back
    await forward(home, freezer, seconds=2)
    assert home.states.get(BOILER).state == "off"
    assert home.states.get(LAMP).state == "off"
    assert sorted(texts_of(sent)) == sorted([
        "⏰ As scheduled, I turned off Boiler.\n(Carried out late: Home Assistant was not running at the scheduled time.)",
        "⚠️ The scheduled turn-on of Lamp at 18:00 was skipped: Home Assistant was not running at that time.",
    ])
    assert rt_of(home).scheduler.jobs == {}


async def test_whole_message_flow(home, sent, freezer):
    """A WhatsApp message arrives -> the agent may use the tools during that turn only -> the job is the sender's."""
    seen = {}

    async def fake_agent(hass, text, conversation_id, context, language=None, agent_id=None, extra_system_prompt=None):
        seen["prompt"] = extra_system_prompt
        await turn(hass, BOILER, True)
        seen["result"] = await call(hass, context, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
        return SimpleNamespace(response=SimpleNamespace(
            speech={"plain": {"speech": "The boiler is on and will turn off at 17:45."}},
            response_type=intent.IntentResponseType.ACTION_DONE))

    message = {"id": "wamid.test1", "from": SENDER, "type": "text", "timestamp": str(int(time.time())),
               "text": {"body": "turn on the boiler for 5 minutes"}}
    with patch.object(bridge.conversation, "async_converse", fake_agent):
        await bridge.handle_message(home, rt_of(home), message)
    assert seen["result"][0], seen["result"]
    assert "ScheduleAction" in seen["prompt"]
    assert rt_of(home).active == {}  # the tools are closed again
    assert texts_of(sent) == ["The boiler is on and will turn off at 17:45."]
    (job,) = rt_of(home).scheduler.jobs.values()
    assert (job.sender, job.user_id, job.entity_ids) == (SENDER, home.user_id, [BOILER])
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent)[-1] == "⏰ As scheduled, I turned off Boiler."


# ---------------------------------------------------------------- a whole turn of a real conversation agent

from homeassistant.components import conversation  # noqa: E402
from homeassistant.components.conversation.const import DATA_COMPONENT  # noqa: E402
from homeassistant.const import MATCH_ALL  # noqa: E402

from custom_components.whatsapp_assist.const import CONF_AGENT_ID  # noqa: E402


class ScriptedAgent(conversation.ConversationEntity):
    """Does what an AI integration does (asks Assist for the tools, calls them, answers), with a fixed script."""

    _attr_name = "Scripted"
    _attr_unique_id = "scripted-agent"
    _attr_supported_languages = MATCH_ALL

    def __init__(self) -> None:
        self.tools: list[str] = []
        self.prompt = ""
        self.die_after_tools = False
        self.one_call = False  # the whole "for 5 minutes" request as one ScheduleAction call

    @property
    def supported_languages(self):
        return MATCH_ALL

    async def _async_handle_message(self, user_input, chat_log):
        await chat_log.async_provide_llm_data(user_input.as_llm_context("test"), "assist", None,
                                              user_input.extra_system_prompt)
        self.tools = [t.name for t in chat_log.llm_api.tools]
        self.prompt = chat_log.content[0].content
        turn_on = next(n for n in self.tools if n.endswith("HassTurnOn"))
        schedule_tool = next(n for n in self.tools if n.endswith("ScheduleAction"))
        calls = [llm.ToolInput(tool_name=turn_on, tool_args={"name": "Boiler"}),
                 llm.ToolInput(tool_name=schedule_tool,
                               tool_args={"action": "turn_off", "name": "Boiler", "delay_minutes": 5})]
        if self.one_call:
            calls = [llm.ToolInput(tool_name=schedule_tool,
                                   tool_args={"action": "turn_on", "name": "Boiler", "for_minutes": 5})]
        async for _ in chat_log.async_add_assistant_content(
                conversation.AssistantContent(agent_id=self.entity_id, content=None, tool_calls=calls)):
            pass
        if self.die_after_tools:
            raise HomeAssistantError("503 UNAVAILABLE: the model is overloaded")
        chat_log.async_add_assistant_content_without_tools(conversation.AssistantContent(
            agent_id=self.entity_id, content="The boiler is on and will turn off at 17:45."))
        return conversation.async_get_result_from_chat_log(user_input, chat_log)


@pytest.fixture
async def agent(home):
    """The scripted agent as the bridge's agent. The clock of the tests is frozen, so real waits are skipped."""
    real_sleep = asyncio.sleep

    async def no_wait(delay, *args, **kwargs):
        await real_sleep(0)

    with patch("asyncio.sleep", no_wait):
        yield await _add_agent(home)


async def _add_agent(home):
    agent = ScriptedAgent()
    await home.data[DATA_COMPONENT].async_add_entities([agent])
    home.config_entries.async_update_entry(home.entry, data={**home.entry.data, CONF_AGENT_ID: agent.entity_id})
    await home.async_block_till_done()
    return agent


def incoming(text: str, mid: str = "wamid.test2") -> dict:
    return {"id": mid, "from": SENDER, "type": "text", "timestamp": str(int(time.time())), "text": {"body": text}}


async def test_agent_turn_boiler_for_five_minutes(home, agent, sent, freezer):
    await bridge.handle_message(home, rt_of(home), incoming("turn on the boiler for 5 minutes"))
    assert any(n.endswith("ScheduleAction") for n in agent.tools), agent.tools
    assert "ScheduleAction" in agent.prompt  # the instruction reached the system prompt
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == ["The boiler is on and will turn off at 17:45."]  # nothing to correct
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent)[-1] == "⏰ As scheduled, I turned off Boiler."


async def test_agent_turn_when_the_boiler_was_already_on(home, agent, sent, freezer):
    """The truth check still corrects the 'turned on', and the schedule stays."""
    await turn(home, BOILER, True)
    await bridge.handle_message(home, rt_of(home), incoming("turn on the boiler for 5 minutes"))
    assert texts_of(sent) == [
        "The boiler is on and will turn off at 17:45.\n\nChecked against the devices:\n"
        "Boiler was already on, nothing was changed."]
    assert len(rt_of(home).scheduler.jobs) == 1


async def test_agent_dies_after_scheduling(home, agent, sent, freezer):
    """The AI service fails after the tools ran: the boiler is never left with two turn-off jobs.

    Home Assistant versions that keep the log of a failed turn let the bridge see what was already done: it
    does not ask the AI again and tells the user what happened. Older versions drop that log, so the bridge
    retries; scheduling the same thing again just replaces the first job.
    """
    from homeassistant.components.conversation.chat_log import ChatLog

    agent.die_after_tools = True
    await bridge.handle_message(home, rt_of(home), incoming("turn on the boiler for 5 minutes"))
    assert len(rt_of(home).scheduler.jobs) == 1
    (reply,) = texts_of(sent)
    if "turn_start" in {f.name for f in fields(ChatLog)}:
        assert "Scheduled: turn off Boiler at 17:45." in reply, reply
    else:
        assert reply == "The AI service is busy right now and I could not answer. Please try again in a minute."
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"


async def test_agent_turn_one_call_for_five_minutes(home, agent, sent, freezer):
    agent.one_call = True
    await bridge.handle_message(home, rt_of(home), incoming("turn on the boiler for 5 minutes"))
    assert "for_minutes" in agent.prompt
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == ["The boiler is on and will turn off at 17:45."]  # nothing to correct
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent)[-1] == "⏰ As scheduled, I turned off Boiler."


async def test_agent_turn_one_call_when_the_boiler_was_already_on(home, agent, sent, freezer):
    """The truth check adds 'already on' under the AI's answer and keeps the answer: the schedule is real news."""
    agent.one_call = True
    await turn(home, BOILER, True)
    await bridge.handle_message(home, rt_of(home), incoming("turn on the boiler for 5 minutes"))
    expected = "The boiler is on and will turn off at 17:45."
    if not LEGACY:  # older versions hand the bridge only the tool's text, so there the AI's answer stands alone
        expected += "\n\nChecked against the devices:\nBoiler was already on, nothing was changed."
    assert texts_of(sent) == [expected]
    assert len(rt_of(home).scheduler.jobs) == 1


async def test_agent_dies_after_one_call(home, agent, sent, freezer):
    """Same as above for the one-call form: the boiler is on, exactly one turn-off is planned, and it happens."""
    from homeassistant.components.conversation.chat_log import ChatLog

    agent.one_call = True
    agent.die_after_tools = True
    await bridge.handle_message(home, rt_of(home), incoming("turn on the boiler for 5 minutes"))
    assert home.states.get(BOILER).state == "on"
    assert len(rt_of(home).scheduler.jobs) == 1
    (reply,) = texts_of(sent)
    if "turn_start" in {f.name for f in fields(ChatLog)}:
        assert "Turned on Boiler." in reply and "Scheduled: turn off Boiler at 17:45." in reply, reply
    await forward(home, freezer, minutes=5, seconds=1)
    assert home.states.get(BOILER).state == "off"
