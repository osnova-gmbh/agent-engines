"""agent-engines: one contract for every agent CLI (Claude Code, Codex, Antigravity, Pi), the pure helpers that read
what they say, and a standalone one-shot driver per engine. Standard library only.

    from agent_engines import SessionSpec, ask, get_driver

    result = ask(get_driver("claude"), SessionSpec(prompt="Summarise README.md", cwd="."))
    print(result.text, result.info)

caps is the table of what each engine can do; host the contract a one-shot driver keeps (SessionSpec, Invocation,
Completed, AskResult, Host, LocalHost, OneShotDriver, ask); base the contract of a steerable run; the other modules
read an engine's stream, limits, usage, prices and quota windows."""

from __future__ import annotations

from . import (
    antigravity,
    base,
    caps,
    claude,
    cloudreceipts,
    codex,
    codex_paths,
    events,
    fixture,
    gate,
    git,
    handover,
    host,
    limits,
    oneshot,
    pi,
    pricing,
    quota,
    text,
    usage,
    wording,
)
from .antigravity import Antigravity as AntigravityDriver
from .caps import ANTIGRAVITY, CAPS, CLAUDE, CODEX, FIXTURE, PI, Capabilities, caps_of
from .claude import Claude as ClaudeDriver
from .codex import Codex as CodexDriver
from .fixture import FixtureAgent as FixtureDriver
from .host import AskResult, Completed, Host, Invocation, LocalHost, OneShotDriver, SessionSpec, ask
from .pi import Pi as PiDriver

__version__ = "0.1.0"

# one driver per engine name, the same objects each driver module calls ENGINE
DRIVERS: dict[str, OneShotDriver] = {
    CLAUDE: claude.ENGINE,
    CODEX: codex.ENGINE,
    ANTIGRAVITY: antigravity.ENGINE,
    PI: pi.ENGINE,
    FIXTURE: fixture.ENGINE,
}
ALIASES = {"agy": ANTIGRAVITY, "fixture": FIXTURE, "claude-code": CLAUDE}


def get_driver(name: str) -> OneShotDriver:
    """The one-shot driver of an engine by its name (claude, codex, antigravity, pi, fixture-agent; agy and fixture
    are accepted too). KeyError, naming the known engines, for any other name."""
    key = str(name or "").strip().lower()
    key = ALIASES.get(key, key)
    try:
        return DRIVERS[key]
    except KeyError:
        raise KeyError(f"no driver for engine {name!r} (known: {', '.join(DRIVERS)})") from None


__all__ = [
    "ANTIGRAVITY",
    "CAPS",
    "CLAUDE",
    "CODEX",
    "DRIVERS",
    "FIXTURE",
    "PI",
    "AntigravityDriver",
    "AskResult",
    "Capabilities",
    "ClaudeDriver",
    "CodexDriver",
    "Completed",
    "FixtureDriver",
    "Host",
    "Invocation",
    "LocalHost",
    "OneShotDriver",
    "PiDriver",
    "SessionSpec",
    "__version__",
    "antigravity",
    "ask",
    "base",
    "caps",
    "caps_of",
    "claude",
    "cloudreceipts",
    "codex",
    "codex_paths",
    "events",
    "fixture",
    "gate",
    "get_driver",
    "git",
    "handover",
    "host",
    "limits",
    "oneshot",
    "pi",
    "pricing",
    "quota",
    "text",
    "usage",
    "wording",
]
