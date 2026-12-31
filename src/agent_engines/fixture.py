"""The zero-cost replay fixture agent as a standalone one-shot driver (host.OneShotDriver). It starts the shipped
fixture_cli.py with this interpreter in its --ask mode: deterministic, free, and speaking the same stream-json result
lines as a real CLI, so a caller can test its own loop without an account. Asking for the driver is the opt-in."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

from . import limits as recognise
from . import wording
from .caps import CAPS
from .host import AskResult, Completed, Host, Invocation, LocalHost, SessionSpec, ask
from .oneshot import add_structured, checked, message

DEFAULT_MODEL = "fixture-mixed"
SCRIPT = pathlib.Path(__file__).resolve().parent / "fixture_cli.py"  # the CLI this package ships
DECISION_ENV = "BOARD_FIXTURE_DECISION"  # the decision policy (auto, allow, ask-user, ...), as fixture_cli.py reads it


class FixtureAgent:
    caps = CAPS["fixture-agent"]

    def invocation(self, spec: SessionSpec, host: Host) -> Invocation:
        """fixture_cli.py in --ask mode, started by this interpreter, the prompt on stdin. The decision policy comes
        from BOARD_FIXTURE_DECISION in the spec's or the host's environment (else auto). Its ask mode keeps no
        conversation, so a spec that asks to resume one is refused."""
        if spec.session_id:
            raise RuntimeError("fixture-agent can't resume a conversation in a one-shot call")
        if not SCRIPT.is_file():
            raise RuntimeError("fixture_cli.py was not found")
        decision = str(spec.env.get(DECISION_ENV) or host.environment().get(DECISION_ENV) or "auto").strip().lower()
        checked(model=spec.model, effort=spec.effort, decision=decision)
        argv = [
            sys.executable,
            "-I",
            str(SCRIPT),
            "--ask",
            "--output-format",
            "stream-json",
            "--model",
            spec.model or DEFAULT_MODEL,
            "--effort",
            spec.effort or "low",
            "--decision",
            decision,
        ]
        if spec.json_schema is not None:
            argv.extend(["--json-schema", json.dumps(spec.json_schema, sort_keys=True)])
        stdin = message(spec.prompt, spec.system_prompt)
        return Invocation(argv, spec.cwd, stdin=stdin, timeout=spec.timeout)

    def reply(self, spec: SessionSpec, done: Completed) -> AskResult:
        """The reply from fixture_cli.py's result event; it costs nothing."""
        final = ""
        info: dict[str, Any] = {"cost_usd": 0.0, "mode": "subprocess"}
        for raw in (done.stdout or "").splitlines():
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("event") == "result":
                body = ev.get("result")
                body = body if isinstance(body, dict) else {}
                if body.get("status", "SUCCESS") == "SUCCESS":
                    final = str(body.get("response") or "")
                else:
                    final, info["error"] = "", str(body.get("error") or body.get("response") or "fixture error")[:300]
        said = str(info.get("error") or "") or ("" if final else (done.stderr or "").strip()[-300:])
        # a replayed account notice ("You have hit your 5-hour limit, resets 4:30am") is read as the real CLIs are
        when = recognise.notice(said) if said else ""
        if not final and said and (when or wording.SAYS_LIMIT.search(said)):
            info["usage_limit"], info["error"] = when or "unknown time", "usage limit"
        if not final and not info.get("error"):
            info["error"] = (
                f"fixture-agent exited with code {done.returncode}"
                if done.returncode
                else "fixture-agent gave no answer"
            )
        if final:
            add_structured(info, final, spec.json_schema)
        return AskResult(final, info)

    def ask(
        self, prompt: str, cwd: str, *, effort: str = "low", model: str = "", host: Host | None = None
    ) -> tuple[str, dict[str, Any]]:
        """The read-only one-shot call as (reply, info), through host (a LocalHost when none is given)."""
        spec = SessionSpec(prompt=prompt, cwd=cwd, model=model, effort=effort)
        return ask(self, spec, host if host is not None else LocalHost()).pair()


ENGINE = FixtureAgent()
