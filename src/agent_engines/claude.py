"""Claude Code (`claude -p`) as a standalone one-shot driver (host.OneShotDriver): the process for a SessionSpec and the
reply read back from it. The program, the environment and the refused programs come from the Host; nothing here reads a
settings file or starts a process."""

from __future__ import annotations

import json
from typing import Any

from . import limits as recognise
from . import wording
from .caps import CAPS
from .host import AskResult, Completed, Host, Invocation, LocalHost, SessionSpec, ask
from .oneshot import ENGINE_READ_TOOLS, add_structured, add_usage, checked

SIGNATURES = wording.SIGNATURES["claude"]  # what an account that stops Claude says (wording.py)

CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")  # what claude --effort takes
ULTRACODE = "ultracode"  # an effort word: xhigh with ultracode on

# The one-shot call's own system prompt, in place of Claude Code's. Only how to answer: the message itself says what the
# call is about and holds everything an answer rests on. A role written here moves the answers.
ANSWER_ONLY = "Answer only in the format the message asks for, with nothing before or after it."
DECIDER_RULES = (
    "Never send work into a customer system. Never route around a refusal: if something was refused, "
    "do not find another way to the same end. State only facts that are in the message or the folder. "
)
DECIDER_SYSTEM = (
    "You may read files in the working folder with Read, Grep and Glob; you cannot change anything. "
    + DECIDER_RULES
    + ANSWER_ONLY
)
STEP_SYSTEM = ANSWER_ONLY
DISALLOWED = "Edit,MultiEdit,Write,NotebookEdit,SendMessage,ListAgents"


def claude_effort(effort: Any) -> str:
    """An effort as claude --effort takes it: always one, so the call says it."""
    e = str(effort or "").strip().lower()
    if e in CLAUDE_EFFORTS:
        return e
    return {ULTRACODE: "xhigh", "ultra": "max", "minimal": "low", "none": "low", "off": "low"}.get(e, "high")


def decider_env(step: bool) -> dict[str, str]:
    """The one-shot call's prompt cache and context, set through the CLI's environment: a call is written once and read
    at most by its own next turns, so the 5-minute cache instead of the one-hour one; a step check is one turn whose
    prompt is never read again, so no cache at all. CLAUDE.md files are left out: the caller's prompt says what applies."""
    env = {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"}
    if step:
        env["DISABLE_PROMPT_CACHING"] = "1"
    else:
        env.update(CLAUDE_CODE_PROMPT_CACHE_TTL="5m", FORCE_PROMPT_CACHING_5M="1")  # the second for older CLIs
    return env


class Claude:
    caps = CAPS["claude"]

    def invocation(self, spec: SessionSpec, host: Host) -> Invocation:
        """`claude -p` with the short system prompt (or the spec's own), read-only tools (Read, Grep, Glob), no MCP
        servers, JSON out, the prompt on stdin. A spec with a json_schema gets Claude Code's structured output
        (--json-schema). A spec with a session_id resumes that conversation; else none is saved."""
        checked(session_id=spec.session_id, model=spec.model)
        exe = host.which("claude")
        if not exe:
            raise RuntimeError("claude was not found on this PC")
        tools = ",".join(ENGINE_READ_TOOLS)
        argv = [
            exe,
            "-p",
            *(["--model", spec.model] if spec.model else []),
            "--effort",
            claude_effort(spec.effort),
            "--output-format",
            "json",
            *(["--resume", spec.session_id] if spec.session_id else ["--no-session-persistence"]),
            "--strict-mcp-config",
            "--permission-mode",
            "default",
            "--system-prompt",
            spec.system_prompt or DECIDER_SYSTEM,
            *(["--json-schema", json.dumps(spec.json_schema, sort_keys=True)] if spec.json_schema is not None else []),
            "--tools",
            tools,
            "--allowedTools",
            tools,
            "--disallowedTools",
            DISALLOWED,
        ]
        return Invocation(argv, spec.cwd, stdin=spec.prompt, env=decider_env(step=False), timeout=spec.timeout)

    def reply(self, spec: SessionSpec, done: Completed) -> AskResult:
        """The reply from `claude -p --output-format json`: its result, its cost, its structured output, and a usage
        limit or an account notice (a model the account refuses, a sign-in that no longer holds) as the error."""
        try:
            out = json.loads((done.stdout or "").strip().splitlines()[-1])
        except (IndexError, ValueError):
            out = {}
        if not isinstance(out, dict):
            out = {}
        said = str(out.get("result") or "")
        failed = bool(done.returncode or out.get("is_error"))
        errors = out.get("errors")
        if isinstance(errors, list):
            errors = " ".join(str(item) for item in errors if item)
        detail = said.strip() or str(errors or "").strip() or (done.stderr or "").strip()
        if not detail and not out:
            detail = (done.stdout or "").strip()
        final = "" if failed else said.strip()
        info: dict[str, Any] = {}
        add_usage(info, out.get("usage"))
        if out.get("total_cost_usd") is not None:
            info["cost_usd"] = out["total_cost_usd"]
        if spec.json_schema is not None and out.get("structured_output") is not None and not failed:
            info["structured_output"] = out["structured_output"]
            final = final or json.dumps(out["structured_output"], ensure_ascii=False)
        at_limit = (
            recognise.notice(detail)
            or recognise.notice((done.stderr or "").strip()[-300:])
            or (recognise.notice((done.stdout or "").strip()[-300:]) if not out else "")
        )
        if at_limit:
            final = ""
            info.pop("structured_output", None)
        if not final:
            tail = (done.stdout or "")[-8000:] + "\n" + (done.stderr or "")[-8000:]
            sig = recognise.classify("claude", detail)
            if at_limit or wording.SAYS_LIMIT.search(tail) or sig.get("kind") in ("limit", "quota"):
                info["usage_limit"], info["error"] = at_limit or sig.get("when") or "unknown time", "usage limit"
            else:
                if sig:
                    info["account"] = sig["kind"]
                fallback = f"claude exited with code {done.returncode}" if done.returncode else "claude gave no answer"
                info["error"] = detail[:300] or fallback
        else:
            add_structured(info, final, spec.json_schema)
        return AskResult(final, info)

    def ask(
        self, prompt: str, cwd: str, *, effort: str = "low", model: str = "", host: Host | None = None
    ) -> tuple[str, dict[str, Any]]:
        """The read-only one-shot call as (reply, info), through host (a LocalHost when none is given)."""
        spec = SessionSpec(prompt=prompt, cwd=cwd, model=model, effort=effort)
        return ask(self, spec, host if host is not None else LocalHost()).pair()


ENGINE = Claude()
