# agent-engines

One contract for every agent CLI — Claude Code, Codex, Antigravity (`agy`) and Pi — with the pure helpers that read
what those CLIs print, and a standalone one-shot driver for each of them.

`agent-engines` is the engine layer shared by the Board orchestrator and `cogit.agent.sdk`: both drive the same CLIs
through the same drivers, so each engine's command line, output format, usage/cost reading and limit wording are
written down in exactly one place.

- **Python 3.11+, standard library only.** `dependencies = []`; every module imports under `python -I` with nothing
  else installed.
- **Typed** (`py.typed`), checked with strict `mypy` and `ruff`.
- **MIT licensed.**

## Install

The package is not on PyPI yet; install it from a checkout of this repository (or from the `v0.1.0` tag):

```sh
uv pip install .          # or: pip install .
uv sync --extra dev       # a development environment with pytest, ruff, mypy and build
```

## Quick start

A driver never starts a process itself. It turns a `SessionSpec` into one `Invocation`; a `Host` (by default
`LocalHost`: `PATH`, `os.environ`, `subprocess`) starts it; the driver reads the output back into an `AskResult`.
`ask()` does all three and never raises: a failure comes back as `result.info["error"]`.

```python
from agent_engines import SessionSpec, ask, get_driver

spec = SessionSpec(prompt="Summarise what README.md promises, in three bullets.", cwd=".")

result = ask(get_driver("claude"), spec)
print(result.text)  # the reply
print(result.info)  # cost_usd, secs, usage, and error / usage_limit / account when the call failed
```

The same spec runs on every engine:

```python
for name in ("claude", "codex", "pi", "antigravity"):
    result = ask(get_driver(name), spec)
    print(name, result.info.get("error") or result.text[:80])
```

A one-shot call is read-only (read-only tools or sandbox, no saved session unless `session_id` resumes one). A
`SessionSpec` also takes `model`, `effort`, `timeout`, `env`, a `system_prompt` (it replaces the driver's short
default; engines without a system prompt of their own get it at the top of the message) and a `json_schema`:

```python
spec = SessionSpec(
    prompt="Is the build green? Look at ci.log.",
    cwd="/path/to/repo",
    model="claude-sonnet-5-6",
    effort="low",
    system_prompt="Answer as a terse release manager.",
    json_schema={"type": "object", "properties": {"green": {"type": "boolean"}}, "required": ["green"]},
)
result = ask(get_driver("codex"), spec)
print(result.info.get("structured_output"))  # {'green': True}, or result.info["schema_error"]
```

Claude Code takes the schema natively (`--json-schema`); Codex, Pi, Antigravity and the fixture agent get it in the
message, and the reply is parsed as one JSON value.

`get_driver("fixture-agent")` is a deterministic, zero-cost stand-in that speaks the same protocol — use it to test
your own loop without an account.

### Your own host

Pass any object with `which`, `refused`, `environment`, `execute` and `record` (the `Host` protocol) to control which
programs may start, the environment they see, and where each call's cost is kept:

```python
from agent_engines import LocalHost, ask, get_driver


class LedgerHost(LocalHost):
    def record(self, engine, spec, result):
        print(engine, result.info.get("cost_usd"))


ask(get_driver("pi"), spec, LedgerHost())
```

`LocalHost` refuses `.cmd`/`.bat` programs (cmd.exe would read the prompt as commands) and strips the environment
variables that mark a parent agent session.

## API

| name | what it is |
|---|---|
| `CLAUDE`, `CODEX`, `ANTIGRAVITY`, `PI`, `FIXTURE` | engine names |
| `Capabilities`, `CAPS`, `caps_of` | what each engine can do |
| `SessionSpec`, `Invocation`, `Completed`, `AskResult` | one call: what is asked, what is started, what it printed, the reply |
| `Host`, `LocalHost`, `OneShotDriver`, `ask` | the contract and the one function that drives it |
| `ClaudeDriver`, `CodexDriver`, `AntigravityDriver`, `PiDriver`, `FixtureDriver` | the driver classes |
| `DRIVERS`, `get_driver(name)` | one driver instance per engine name (`agy` and `fixture` are accepted too) |

## Modules

| module | contents |
|---|---|
| `caps` | the capability table of every engine |
| `host` | `SessionSpec`, `Invocation`, `Completed`, `AskResult`, `Host`, `LocalHost`, `OneShotDriver`, `ask` |
| `base` | the contract of a steerable run: `RunContext`, `RunPlan`, `RunHost`, `plan_session`, `kill_child_tree` |
| `claude`, `codex`, `pi`, `antigravity`, `fixture` | the one-shot drivers |
| `fixture_cli` | the fixture agent's own CLI (`python -I -m agent_engines.fixture_cli --ask`) |
| `events` | one event shape for Claude's stream-json and the `codex exec --json` shape |
| `limits`, `wording` | what a run's end says about a usage limit, sign-in, model or session, per engine |
| `usage` | token and usage parsing from streams, logs, session files and command lines |
| `pricing` | API list prices and their provenance (an unknown model is unpriced, never $0) |
| `quota` | usage windows and their arithmetic: level, burn rate, spare allowance |
| `handover` | failover order and the hand-over note when work moves between engines |
| `oneshot` | pieces the one-shot calls share (read-only tool lists, effort mapping, JSON replies) |
| `gate` | the launchers of a per-tool-call permission hook, per engine |
| `cloudreceipts` | file names and wording of a cloud-session receipt guard |
| `codex_paths`, `git`, `text` | Codex install paths, safe git options, short text helpers |

## Development

```sh
uv sync --extra dev
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
uv run python -I tests/test_standalone_imports.py
uv run python -m build
```

CI runs the same on Ubuntu and Windows with Python 3.11 and 3.13, then installs the built wheel into a clean
environment and imports it under `python -I`.

## License

MIT — see [LICENSE](LICENSE).
