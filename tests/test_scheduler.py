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
    assert "5 minutes" in tool.description


async def test_boiler_for_five_minutes(home, sent, freezer):
    """The case from the field: 'turn on the boiler for 5 minutes' must end with the boiler off."""
    ctx = whatsapp_turn(home)
    await turn(home, BOILER, True)  # the AI's normal "turn on" tool
    ok, message, data = await call(home, ctx, "ScheduleAction", action="turn_off", name="Boiler", delay_minutes=5)
    assert ok, message
    assert message == "Scheduled: turn off Boiler at 17:45."
    if not LEGACY:
        assert data["time"] == "17:45" and data["devices"] == ["Boiler"] and data["minutes_from_now"] == 5

    await forward(home, freezer, minutes=4, seconds=50)
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == []

    await forward(home, freezer, seconds=15)
    assert home.states.get(BOILER).state == "off"
    assert texts_of(sent) == ["⏰ As scheduled, I turned off Boiler."]
    assert sent[-1]["to"] == SENDER
    assert rt_of(home).scheduler.jobs == {}


async def test_action_runs_as_the_person_who_asked(home, freezer):
    events = []
    home.bus.async_listen("state_changed", lambda e: events.append(e) if e.data["entity_id"] == BOILER else None)
    await call(home, whatsapp_turn(home), "ScheduleAction", action="turn_on", name="Boiler", delay_minutes=2)
    await forward(home, freezer, minutes=2, seconds=1)
    assert home.states.get(BOILER).state == "on"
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
    {"action": "turn_off", "name": "Boiler", "at_time": "soon"},
    {"action": "turn_off", "delay_minutes": 5},  # no device
    {"action": "turn_off", "area": "Kitchen", "delay_minutes": 5},  # a whole area needs a device type
])
async def test_requests_that_cannot_be_scheduled(home, args):
    ok, error, _ = await call(home, whatsapp_turn(home), "ScheduleAction", **args)
    assert not ok and error
    assert rt_of(home).scheduler.jobs == {}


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
