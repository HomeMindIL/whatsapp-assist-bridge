"""Retry + backup agent (no Home Assistant imports, so it can be tested on its own).

Order: primary agent -> (only on a transient error such as HTTP 503 "high demand") one retry after a short pause
-> backup agent (optional). Before every retry / backup it checks whether the failed turn already ran a tool that
is NOT read-only (turned something on, started a robot ...). If it did, nothing is re-sent, so an action is never
executed twice. Raw provider error text is never sent to the user.
"""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

TRANSIENT = (
    "503", "unavailable", "high demand", "overload", "429", "resource_exhausted", "resource exhausted",
    "500", "internal", "deadline", "timeout", "timed out", "try again", "busy", "connection", "temporarily",
)
READ_ONLY_PREFIXES = ("Get", "HassGet", "todo_get", "calendar_get")
# Newer Home Assistant versions prefix every tool name with its integration: "intent__HassTurnOn".
READ_ONLY_NAMES = {"calendar__get_events", "todo__get_items", "WhatsappAssistGetScheduledActions"}
USER_NAMED = ("script", "intent_script")  # the user picks these names: "script__get_ready" still acts


def is_transient(err: str) -> bool:
    e = (err or "").lower()
    return any(t in e for t in TRANSIENT)


def is_read_only(tool_name: str, extra: set[str] | None = None) -> bool:
    if tool_name in READ_ONLY_NAMES or tool_name in (extra or set()):
        return True
    namespace, sep, base = tool_name.partition("__")
    if not sep:
        return tool_name.startswith(READ_ONLY_PREFIXES)
    return namespace not in USER_NAMED and base.startswith(READ_ONLY_PREFIXES)


async def converse_with_fallback(
    run: Callable[[str | None, str], Awaitable[tuple[bool, str]]],
    actions_in_turn: Callable[[str], list[str]],
    primary: str | None,
    fallback: str | None,
    conv_id: str,
    *,
    msg_busy: str,
    msg_acted: str,
    before_attempt: Callable[[], Awaitable[None]] | None = None,
    retry_delay: float = 3,
    primary_timeout: float = 40,
    retry_timeout: float = 35,
    fallback_timeout: float = 50,
) -> dict:
    """run(agent_id, conv_id) -> (ok, speech). actions_in_turn(conv_id) -> non-read-only tools run in the last turn."""
    plan = [("primary", primary, primary_timeout), ("retry", primary, retry_timeout), ("fallback", fallback, fallback_timeout)]
    last_err = ""
    tried: list[str] = []
    for label, agent, tmo in plan:
        if label == "retry" and not is_transient(last_err):
            continue
        if label == "fallback" and (not fallback or fallback == primary):
            break
        if label != "primary":
            acted = actions_in_turn(conv_id)
            if acted:
                return {"speech": msg_acted, "agent": None, "label": "acted", "error": last_err, "actions": acted, "tried": tried}
            if label == "retry":
                await asyncio.sleep(retry_delay)
            if before_attempt is not None:
                try:
                    await before_attempt()
                except Exception:  # noqa: BLE001 - typing indicator is cosmetic
                    pass
        tried.append(label)
        try:
            ok, speech = await asyncio.wait_for(run(agent, conv_id), timeout=tmo)
        except asyncio.TimeoutError:
            ok, speech = False, "timeout"
        except Exception as err:  # noqa: BLE001
            ok, speech = False, f"{type(err).__name__}: {err}"
        if ok:
            return {"speech": speech, "agent": agent, "label": label, "error": last_err, "actions": [], "tried": tried}
        last_err = speech or "empty error"
    acted = actions_in_turn(conv_id)
    return {"speech": msg_acted if acted else msg_busy, "agent": None, "label": "failed", "error": last_err,
            "actions": acted, "tried": tried}


def summarize_actions(results: list[tuple[str, object]], t: dict[str, str]) -> str | None:
    """results = [(tool_name, tool_result)] of the non-read-only tools of the failed turn.

    Returns a report of what was done, or None when any outcome is unknown or failed
    (then the generic "check the home" message is used). t = texts for the user's language.
    """
    if not results:
        return None
    lines: list[str] = []
    for name, res in results:
        base = name.split("__", 1)[-1]
        if not isinstance(res, dict):
            return None
        if base.startswith("Hass"):
            data = res.get("data") or {}
            ok = [s.get("name") or s.get("id") for s in data.get("success") or [] if isinstance(s, dict)]
            bad = data.get("failed") or []
            if res.get("response_type") == "error" or bad or not ok:
                return None
            lines.append(f"✅ {t.get(base, t['verb_default'])}:")
            lines.extend(f"{n}" for n in ok)
        else:
            if res.get("error") or res.get("success") is False:
                return None
            inner = res.get("result")
            if isinstance(inner, dict) and (inner.get("ok") is False or inner.get("ok") == 0):
                return None
            msg = None
            if isinstance(inner, dict):
                msg = inner.get("message") or next(
                    (v for k, v in inner.items() if k.startswith("message_") and isinstance(v, str)), None)
            lines.append(f"✅ {msg}" if msg else f"✅ {t['action_done']}")
    return t["summary_head"] + "\n" + "\n".join(lines)
