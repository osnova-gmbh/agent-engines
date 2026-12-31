"""Pi (`pi -p --mode json`) as a standalone one-shot driver (host.OneShotDriver): the process for a SessionSpec and the
reply read back from it. Read-only tools, no extensions or skills from the folder, no saved session. The program is
PI_PROGRAM (or BOARD_PI) in the host's environment (Pi's cli.js, started with node, or a program), else `pi` on PATH."""

from __future__ import annotations

import json
import pathlib
from typing import Any

from . import limits as recognise
from . import wording
from .caps import CAPS
from .host import AskResult, Completed, Host, Invocation, LocalHost, SessionSpec, ask
from .oneshot import PI_READ_TOOLS, add_structured, checked, message, thinking

SIGNATURES = wording.SIGNATURES["pi"]  # the provider's limit wording (wording.py)
PROGRAM_ENV = ("PI_PROGRAM", "BOARD_PI")  # the environment variables that may name Pi's program, in this order


class Pi:
    caps = CAPS["pi"]

    def program(self, host: Host) -> list[str]:
        """The command that starts Pi on this host: node and Pi's cli.js, or Pi's own program."""
        env = host.environment()
        raw = next((str(env.get(k) or "").strip() for k in PROGRAM_ENV if str(env.get(k) or "").strip()), "")
        raw = raw or host.which("pi")
        if not raw:
            raise RuntimeError("pi was not found on this PC")
        if pathlib.Path(raw).suffix.lower() in (".js", ".cjs", ".mjs"):
            node = host.which("node")
            if not node:
                raise RuntimeError("node was not found on this PC (the Pi program named is Pi's cli.js)")
            return [node, raw]
        return [raw]

    def invocation(self, spec: SessionSpec, host: Host) -> Invocation:
        """One `pi -p --mode json` run, no saved session, read-only tools, the prompt on stdin. A spec without a model
        leaves Pi its own; a spec's system prompt is appended to Pi's own (--append-system-prompt), its JSON Schema goes
        into the message. Pi's print mode keeps no conversation, so a spec that asks to resume one is refused."""
        if spec.session_id:
            raise RuntimeError("pi can't resume a conversation in a one-shot call")
        checked(model=spec.model, effort=thinking(spec.effort))
        argv = [
            *self.program(host),
            "-p",
            "--mode",
            "json",
            "--no-session",
            *(["--model", spec.model] if spec.model else []),
            "--tools",
            PI_READ_TOOLS,
            "--no-extensions",
            "--no-skills",
            "--thinking",
            thinking(spec.effort),
            *(["--append-system-prompt", spec.system_prompt] if spec.system_prompt else []),
        ]
        stdin = message(spec.prompt, json_schema=spec.json_schema, system_in_message=False)
        return Invocation(argv, spec.cwd, stdin=stdin, timeout=spec.timeout)

    def reply(self, spec: SessionSpec, done: Completed) -> AskResult:
        """The reply from `pi -p --mode json`: the last assistant message's text, the run's cost, and a model error
        (stopReason "error") as the error, read as a usage limit or an account notice when it is one."""
        final, cost = "", 0.0
        info: dict[str, Any] = {}
        for line in (done.stdout or "").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            m = ev.get("message") if isinstance(ev, dict) and ev.get("type") == "message_end" else None
            if not isinstance(m, dict) or m.get("role") != "assistant":
                continue
            c = ((m.get("usage") or {}).get("cost") or {}).get("total")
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
        sig = recognise.classify("pi", info.get("error")) if info.get("error") else {}
        if sig.get("kind") in ("limit", "quota"):
            info["usage_limit"], info["error"] = sig.get("when") or "unknown time", "usage limit"
        elif sig:
            info["account"] = sig["kind"]
        if not final and not info.get("error"):
            info["error"] = f"pi exited with code {done.returncode}" if done.returncode else "pi gave no answer"
        if final:
            add_structured(info, final, spec.json_schema)
        return AskResult(final, info)

    def ask(
        self, prompt: str, cwd: str, *, effort: str = "low", model: str = "", host: Host | None = None
    ) -> tuple[str, dict[str, Any]]:
        """The read-only one-shot call as (reply, info), through host (a LocalHost when none is given)."""
        spec = SessionSpec(prompt=prompt, cwd=cwd, model=model, effort=effort)
        return ask(self, spec, host if host is not None else LocalHost()).pair()


ENGINE = Pi()
