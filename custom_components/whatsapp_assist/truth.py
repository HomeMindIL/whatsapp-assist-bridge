"""Truth check: compare what the AI said it did with the real device states (no Home Assistant imports).

The built-in Assist intents report "success" when a command was sent, not what the device really did.
So an AI can say "turned off" for a heater that was already off, or "turned on" after only setting an
AC's temperature. The bridge takes a snapshot of all states when a message arrives and another one after
the AI answered, and this module turns the difference into short factual notes for the user.
"""
from __future__ import annotations

ON_OFF = {"HassTurnOn": "on", "HassTurnOff": "off"}
CHECKED = ("light", "switch", "fan", "input_boolean", "climate", "humidifier")
NO_STATE = ("unavailable", "unknown", None)


def _is_on(domain: str, state: str | None) -> bool | None:
    if state in NO_STATE:
        return None
    if domain == "climate":
        return state != "off"
    if state in ("on", "off"):
        return state == "on"
    return None


def _targets(res: object) -> list[tuple[str, str]]:
    """(entity_id, name) of the successful targets of a Hass* intent result."""
    if not isinstance(res, dict):
        return []
    data = res.get("data") or {}
    out = []
    for s in data.get("success") or []:
        if isinstance(s, dict) and s.get("type") == "entity" and isinstance(s.get("id"), str):
            out.append((s["id"], s.get("name") or s["id"]))
    return out


def _own_now(res: object) -> tuple[bool, list[tuple[str, str]]] | None:
    """(wanted on?, [(entity_id, name)]) when the bridge's own tool switched devices right away ("for N minutes")."""
    now = res.get("now") if isinstance(res, dict) else None
    if not isinstance(now, dict) or now.get("action") not in ("turn_on", "turn_off"):
        return None
    targets = [(x["id"], x.get("name") or x["id"]) for x in now.get("targets") or []
               if isinstance(x, dict) and isinstance(x.get("id"), str)]
    return now["action"] == "turn_on", targets


def needs_after_check(results: list[tuple[str, object]]) -> bool:
    """True when the turn switched or set something this module can check (then wait a moment before 'after')."""
    for name, res in results:
        base = name.split("__", 1)[-1]
        if base in ON_OFF or base == "HassClimateSetTemperature":
            if any(eid.split(".", 1)[0] in CHECKED for eid, _ in _targets(res)):
                return True
    return False


def truth_notes(results: list[tuple[str, object]], before: dict[str, str], after: dict[str, str],
                t: dict[str, str], names: dict[str, str] | None = None) -> tuple[list[str], bool]:
    """Returns (notes, all_noop).

    names: optional display names (e.g. the entity's first alias, usually in the user's language).
    notes: one line per finding (already on/off, still on/off, AC only got a temperature).
    all_noop: every action of the turn changed nothing because the devices were already in that state
              (then the AI's "done" text is misleading and the notes should replace it).
    """
    names = names or {}
    notes: list[str | tuple[bool, str]] = []  # a tuple = "was already on/off": (wanted on?, name)
    actions = 0
    noops = 0
    for name, res in results:
        base = name.split("__", 1)[-1]
        actions += 1
        own = None if base in ON_OFF else _own_now(res)
        found = own[1] if own else _targets(res)
        targets = [(e, names.get(e, n)) for e, n in found if e.split(".", 1)[0] in CHECKED]
        if (base in ON_OFF or own) and targets:
            want = own[0] if own else ON_OFF[base] == "on"
            already = [n for e, n in targets if _is_on(e.split(".", 1)[0], before.get(e)) is want]
            if len(already) == len(targets):
                if own and isinstance(res, dict) and res.get("scheduled"):
                    # The bridge's own tool told the AI itself "it was already on" and scheduled the opposite
                    # action: there is nothing to correct, and "nothing was changed" would contradict the answer.
                    continue
                noops += 1
                notes.extend((want, n) for n in already)
                continue
            for e, n in targets:
                dom = e.split(".", 1)[0]
                if dom == "climate":
                    continue  # cloud ACs can take a minute; only the "already" check is reliable for them
                now_on = _is_on(dom, after.get(e))
                if now_on is not None and now_on is not want and _is_on(dom, before.get(e)) is not want:
                    notes.append(t["truth_still_off" if want else "truth_still_on"].format(name=n))
        elif base == "HassClimateSetTemperature":
            for e, n in _targets(res):
                if e.startswith("climate.") and after.get(e) == "off":
                    notes.append(t["truth_climate_off"].format(name=names.get(e, n)))
    all_noop = actions > 0 and noops == actions
    lines: list[str] = []
    for note in notes:
        if isinstance(note, tuple):
            want, n = note
            full = "truth_already_on" if want else "truth_already_off"
            # "nothing was changed" is only true when nothing else happened in this turn
            short = "sched_now_already_on" if want else "sched_now_already_off"
            note = (t[full] if all_noop else t.get(short) or t[full]).format(name=n)
        lines.append(note)
    return lines, all_noop


def apply_notes(speech: str, notes: list[str], all_noop: bool, t: dict[str, str]) -> str:
    """Replace a misleading 'done' when nothing changed; otherwise add the notes under the AI's answer."""
    if not notes:
        return speech
    if all_noop:
        return "\n".join(notes)
    return (speech.rstrip() + "\n\n" if speech else "") + t["truth_head"] + "\n" + "\n".join(notes)
