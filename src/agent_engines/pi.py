"""Pi (`pi -p --mode json`) as a standalone one-shot driver (host.OneShotDriver): the process for a SessionSpec and the
reply read back from it. Read-only tools, no extensions or skills from the folder, no saved session. The program is
PI_PROGRAM (or BOARD_PI) in the host's environment (Pi's cli.js, started with node, or a program), else `pi` on PATH."""

from __future__ import annotations

import pathlib
import re
from typing import Any

from . import oneshot, wording
from .caps import CAPS
from .host import AskResult, Completed, Host, Invocation, LocalHost, SessionSpec, ask
from .oneshot import PI_READ_TOOLS, add_structured, checked, message, thinking

SIGNATURES = wording.SIGNATURES["pi"]  # the provider's limit wording (wording.py)
PROGRAM_ENV = ("PI_PROGRAM", "BOARD_PI")  # the environment variables that may name Pi's program, in this order

# npm's cmd-shim ends with an optional scope teardown before the node invocation.
_SHIM = re.compile(
    r"(?:endlocal\s*&\s*goto\s+#_undefined_#\s+2>nul\s*\|\|\s*title\s+%comspec%\s*&\s*)?"
    r'@?(?:node(?:\.exe)?|"%_prog%"|"%~dp0[\\/]node\.exe")\s+'
    r'"(?:%~dp0|%dp0%)[\\/]?([a-z0-9_@.+ /\\-]+\.(?:mjs|cjs|js))"\s+%\*',
    re.I,
)


def _shim_target(path: pathlib.Path) -> str:
    """Read the launcher as data. Only pnpm's sibling global store may leave the shim directory."""
    error = "unsafe or missing Pi .cmd/.bat JavaScript target"
    try:
        if not path.is_file():
            raise RuntimeError(error)
        with path.open("rb") as stream:
            data = stream.read(65537)
        if len(data) > 65536:
            raise RuntimeError(error)
        targets = set()
        for line in data.decode("utf-8-sig").splitlines():
            match = _SHIM.fullmatch(line.strip())
            if match:
                targets.add(match[1].replace("\\", "/"))
            elif "%*" in line:
                raise RuntimeError(error)
        if len(targets) != 1:
            raise RuntimeError(error)
        parts = targets.pop().split("/")
        root = path.resolve(strict=True).parent
        allowed = [root]
        if parts[:2] == ["..", "global"] and root.name.lower() == "bin":
            pnpm_home = root.parent
            root = pnpm_home / "global"
            allowed = [root, pnpm_home / "store"]  # pnpm v11 links packages into the sibling store
            parts = parts[2:]
        if not parts or any(not part or part.endswith((".", " ")) for part in parts):
            raise RuntimeError(error)
        target = root.joinpath(*parts).resolve(strict=True)
        if (
            not any(target.is_relative_to(base) for base in allowed)
            or not target.is_file()
            or target.suffix.lower() not in (".js", ".cjs", ".mjs")
        ):
            raise RuntimeError(error)
        return str(target)
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(error) from exc


class Pi:
    caps = CAPS["pi"]

    def program(self, host: Host) -> list[str]:
        """The command that starts Pi on this host: node and Pi's cli.js, or Pi's own program."""
        env = host.environment()
        raw = next((str(env.get(k) or "").strip() for k in PROGRAM_ENV if str(env.get(k) or "").strip()), "")
        raw = raw or host.which("pi")
        if not raw:
            raise RuntimeError("pi was not found on this PC")
        if pathlib.Path(raw).suffix.lower() in (".cmd", ".bat"):
            raw = _shim_target(pathlib.Path(raw))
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
        final, info = oneshot.reply(done.stdout)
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
