"""Pieces of the read-only one-shot calls (Engine.ask) that more than one reader needs. Pure: no board imports at module
level, so the decision engine can read them without importing a driver."""

import json
from typing import Any

from .pricing import count

# the decision engine runs on Claude in -p mode: anything not allowed here is refused. No shell at all: even an exact
# `git status` runs the repository's core.fsmonitor program
ENGINE_READ_TOOLS: list[str] = ["Read", "Grep", "Glob"]
PI_READ_TOOLS = "read,grep,find,ls"  # no shell, no edits: Pi answers the decision like the others, read-only


def thinking(e: str) -> str:
    """An effort as pi --thinking takes it (off, minimal, low, medium, high, xhigh, max: pi 1.6 takes max and clamps
    it to what the model has)."""
    e = str(e or "").strip().lower()
    return {"ultra": "max", "none": "off"}.get(e, e) if e else "low"


def checked(**values: str) -> None:
    """Refuse a value that goes on a command line as an option's value or a positional argument when it could be read
    as an option or split into more than one: a leading '-', whitespace or a control character. RuntimeError names it.
    Empty values pass: they are left out of the command line."""
    for name, value in values.items():
        v = str(value)
        if v and (v.startswith("-") or any(c.isspace() or not c.isprintable() for c in v)):
            raise RuntimeError(f"{name} {v[:60]!r} is not a plain value (no leading '-', spaces or control characters)")


MESSAGE_MARK = "\n\nThe user's message:\n"  # where the caller's system prompt ends and its message begins
SCHEMA_NOTE = "\n\nReply with exactly one JSON value that matches this JSON Schema, with nothing before or after it:\n"


def message(
    prompt: str,
    system_prompt: str = "",
    json_schema: dict[str, Any] | None = None,
    *,
    system_in_message: bool = True,
    schema_in_message: bool = True,
) -> str:
    """The text a one-shot call sends: the caller's system prompt ahead of the message when the engine takes none of
    its own (system_in_message), and the JSON Schema the reply must match after it when the engine has no structured
    output of its own (schema_in_message)."""
    text = prompt
    if system_prompt and system_in_message:
        text = system_prompt + MESSAGE_MARK + text
    if json_schema is not None and schema_in_message:
        text += SCHEMA_NOTE + json.dumps(json_schema, ensure_ascii=False, sort_keys=True)
    return text


def structured(text: str) -> tuple[Any, str]:
    """(value, '') for a reply that is one JSON value (a ```json fence around it is taken off), else (None, why)."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        s = s.rsplit("```", 1)[0] if s.rstrip().endswith("```") else s
        s = s.strip()
    if not s:
        return None, "the reply holds no JSON value"
    try:
        return json.loads(s), ""
    except ValueError as e:
        return None, f"the reply is not one JSON value: {e}"[:300]


def add_structured(info: dict[str, Any], text: str, json_schema: dict[str, Any] | None) -> None:
    """For a call that asked for a JSON reply: info["structured_output"] when the reply is one JSON value, else
    info["schema_error"] (the reply itself is kept: the caller decides what an unreadable reply means)."""
    if json_schema is None or not text or "structured_output" in info:
        return
    value, why = structured(text)
    if why:
        info["schema_error"] = why
    else:
        info["structured_output"] = value


def add_usage(info: dict[str, Any], usage: Any, *, pi: bool = False) -> None:
    """Sum per-message counters, keeping cached and reasoning tokens separate."""
    if not isinstance(usage, dict):
        return
    fields = {
        "input_tokens": ("input",) if pi else ("input_tokens",),
        "cached_input_tokens": ("cacheRead",) if pi else ("cache_read_input_tokens", "cached_input_tokens"),
        "cache_write_input_tokens": ("cacheWrite",)
        if pi
        else ("cache_creation_input_tokens", "cache_write_input_tokens"),
        "output_tokens": ("output",) if pi else ("output_tokens",),
        "reasoning_output_tokens": ("reasoning",)
        if pi
        else ("reasoning_output_tokens", "reasoning_tokens", "thinking_tokens"),
    }
    for key, aliases in fields.items():
        for alias in aliases:
            if alias in usage:
                totals = info.setdefault("usage", dict.fromkeys(fields, 0))
                totals[key] += count(usage[alias])
                break


def reply(stdout: str) -> tuple[str, dict[str, Any]]:
    """(final text, info) from `pi -p --mode json` output: the last assistant message's text, the run's cost, and a
    model error (stopReason "error") as the error, read as an account notice when it is one."""
    from .limits import classify  # pure sibling: no board module is needed to read an account notice

    final, cost = "", 0.0
    info: dict[str, Any] = {}
    for line in (stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        m = ev.get("message") if isinstance(ev, dict) and ev.get("type") == "message_end" else None
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        usage = m.get("usage")
        add_usage(info, usage, pi=True)
        prices = usage.get("cost") if isinstance(usage, dict) else None
        c = prices.get("total") if isinstance(prices, dict) else None
        if isinstance(c, (int, float)):
            cost += float(c)
        if m.get("stopReason") == "error":
            final, info["error"] = "", str(m.get("errorMessage") or "pi model error")[:300]
            continue
        text = "".join(
            p.get("text") or "" for p in m.get("content") or [] if isinstance(p, dict) and p.get("type") == "text"
        )
        if text.strip():
            final = text.strip()
    if cost:
        info["cost_usd"] = round(cost, 8)
    sig = classify("pi", info.get("error")) if info.get("error") else {}
    if sig.get("kind") in ("limit", "quota"):
        info["usage_limit"], info["error"] = sig.get("when") or "unknown time", "usage limit"
    elif sig:
        info["account"] = sig["kind"]
    return final, info
