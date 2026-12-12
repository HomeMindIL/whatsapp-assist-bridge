"""AI tools of the bridge: schedule turning a device on or off later, list and cancel such schedules.

Home Assistant loads this file by itself (the "llm tools platform") on versions that have it. The tools are
offered only while a WhatsApp message is being answered, so voice assistants and other chats do not see them.
On older Home Assistant versions the same logic is offered as intents (scheduler.async_register_legacy_intents).
"""
from __future__ import annotations

from typing import Any

import probatio

from homeassistant.components.llm import LLMTools
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.llm import LLM_API_ASSIST, LLMContext, Tool, ToolAnnotations, ToolInput, ToolResult

from . import scheduler
from .const import DOMAIN

TOOL_SCHEDULE = f"{DOMAIN}__ScheduleAction"
TOOL_LIST = f"{DOMAIN}__GetScheduledActions"
TOOL_CANCEL = f"{DOMAIN}__CancelScheduledActions"


def _result(data: dict) -> ToolResult:
    return ToolResult(data=data, error=not data.get("success"))


class _BridgeTool(Tool):
    integration = DOMAIN

    def _args(self, tool_input: ToolInput) -> dict[str, Any] | ToolResult:
        try:
            args = dict(tool_input.tool_args or {})
            domain = args.get("domain")
            if isinstance(domain, (list, tuple)):  # the built-in tools take a list here, so an AI may send one
                args.pop("domain")
                if len(domain) == 1:
                    args["domain"] = domain[0]
            return self.parameters(args)
        except Exception as err:  # noqa: BLE001 - tell the AI what was wrong instead of failing the whole turn
            return _result({"success": False, "error": f"Invalid arguments: {err}"})


class ScheduleActionTool(_BridgeTool):
    name = TOOL_SCHEDULE
    title = "Schedule turning a device on or off"
    description = scheduler.SCHEDULE_DESCRIPTION
    parameters = probatio.Schema(scheduler.schedule_fields(probatio))
    annotations = ToolAnnotations(destructive=False, idempotent=True, open_world=False)

    async def async_call(self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext) -> ToolResult:
        args = self._args(tool_input)
        if isinstance(args, ToolResult):
            return args
        return _result(await scheduler.tool_schedule(hass, llm_context.context, args, llm_context.assistant))


class GetScheduledActionsTool(_BridgeTool):
    name = TOOL_LIST
    title = "List scheduled actions"
    description = scheduler.LIST_DESCRIPTION
    annotations = ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False)

    async def async_call(self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext) -> ToolResult:
        return _result(await scheduler.tool_list(hass, llm_context.context))


class CancelScheduledActionsTool(_BridgeTool):
    name = TOOL_CANCEL
    title = "Cancel scheduled actions"
    description = scheduler.CANCEL_DESCRIPTION
    parameters = probatio.Schema(scheduler.cancel_fields(probatio))
    annotations = ToolAnnotations(idempotent=True, open_world=False)

    async def async_call(self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext) -> ToolResult:
        args = self._args(tool_input)
        if isinstance(args, ToolResult):
            return args
        return _result(await scheduler.tool_cancel(hass, llm_context.context, args, llm_context.assistant))


@callback
def async_get_tools(hass: HomeAssistant, llm_context: LLMContext, api_id: str) -> LLMTools | None:
    if api_id != LLM_API_ASSIST or not scheduler.is_whatsapp_turn(hass, llm_context.context):
        return None
    return LLMTools(tools=[ScheduleActionTool(), GetScheduledActionsTool(), CancelScheduledActionsTool()])
