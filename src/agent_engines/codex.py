"""Codex CLI (`codex exec --json`) as a standalone one-shot driver (host.OneShotDriver): the process for a SessionSpec
and the reply read back from it. The call runs in Codex's read-only sandbox and never asks for an approval, fresh or
resumed. Codex takes no system prompt of its own here, so a spec's system prompt and JSON Schema go into the message."""

from __future__ import annotations

import json
from typing import Any

from . import limits as recognise
from . import wording
from .caps import CAPS
from .host import AskResult, Completed, Host, Invocation, LocalHost, SessionSpec, ask
from .oneshot import add_structured, checked, message
from .text import usage_limit_at

SIGNATURES = wording.SIGNATURES["codex"]  # what an account that stops Codex says (wording.py)

# a read-only one-shot call: nothing may lift the sandbox (no approval question, no reviewer model deciding one)
NO_ESCALATION = ["-c", "approval_policy=never", "-c", "sandbox_mode=read-only"]
CODEX_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")  # model_reasoning_effort


def codex_effort(effort: Any) -> str:
    """An effort as codex model_reasoning_effort takes it: passed through (the model clamps what it lacks), "high" for
    anything else."""
    e = str(effort or "").strip().lower()
    return e if e in CODEX_EFFORTS else "high"


class Codex:
    caps = CAPS["codex"]

    def invocation(self, spec: SessionSpec, host: Host) -> Invocation:
        """`codex exec --json` in Codex's read-only sandbox, no saved session, the prompt on stdin ("-"). A spec without
        a model leaves Codex its own. A spec with a session_id resumes that session, still read-only."""
        checked(session_id=spec.session_id, model=spec.model)
        exe = host.which("codex")
        if not exe:
            raise RuntimeError("codex was not found on this PC")
        argv = [
            exe,
            "exec",
            *(["resume", spec.session_id] if spec.session_id else []),
            "--json",
            *(["-m", spec.model] if spec.model else []),
            "-c",
            f"model_reasoning_effort={codex_effort(spec.effort)}",
            "--skip-git-repo-check",
            *NO_ESCALATION,
        ]
        if spec.session_id:
            argv += ["-"]  # exec resume takes no -s/-C: the sandbox by config (NO_ESCALATION)
        else:
            argv += ["-s", "read-only", "-C", spec.cwd, "--ephemeral", "-"]
        stdin = message(spec.prompt, spec.system_prompt, spec.json_schema)
        return Invocation(argv, spec.cwd, stdin=stdin, timeout=spec.timeout)

    def reply(self, spec: SessionSpec, done: Completed) -> AskResult:
        """The reply from `codex exec --json`: the last agent message, the turn's token use and cost, and a usage
        limit or an account notice as the error."""
        final = ""
        info: dict[str, Any] = {}
        failed = ""  # why the turn failed, when Codex said so (turn.failed)
        for line in (done.stdout or "").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            it = ev.get("item")
            it = it if isinstance(it, dict) else {}
            if ev.get("type") == "item.completed" and it.get("type") == "agent_message" and it.get("text"):
                final = str(it["text"])
            if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
                info["usage"] = ev["usage"]
            if ev.get("type") == "turn.failed":
                err = ev.get("error")
                failed = str((err.get("message") if isinstance(err, dict) else err) or "codex turn failed")
            if ev.get("type") == "result" and ev.get("total_cost_usd") is not None:
                info["cost_usd"] = ev["total_cost_usd"]
        if failed or done.returncode:
            final = ""  # a turn that failed is no answer, whatever it said before it failed
        if not final:
            tail = (done.stdout or "")[-8000:] + "\n" + (done.stderr or "")[-8000:]
            limit = usage_limit_at(tail)
            sig = recognise.classify("codex", failed or (done.stderr or "").strip())
            if limit or wording.SAYS_USAGE_LIMIT.search(tail) or sig.get("kind") in ("limit", "quota"):
                info["usage_limit"], info["error"] = limit or sig.get("when") or "unknown time", "usage limit"
            else:
                if sig:
                    info["account"] = sig["kind"]
                info["error"] = (
                    failed[:300]
                    if failed
                    else f"codex exited with code {done.returncode}"
                    if done.returncode
                    else "codex gave no answer"
                )
        else:
            add_structured(info, final, spec.json_schema)
        return AskResult(final, info)

    def ask(
        self, prompt: str, cwd: str, *, effort: str = "low", model: str = "", host: Host | None = None
    ) -> tuple[str, dict[str, Any]]:
        """The read-only one-shot call as (reply, info), through host (a LocalHost when none is given)."""
        spec = SessionSpec(prompt=prompt, cwd=cwd, model=model, effort=effort)
        return ask(self, spec, host if host is not None else LocalHost()).pair()


ENGINE = Codex()
