"""The five drivers keep host.OneShotDriver: invocation() builds the one process for a SessionSpec from what the Host says
(its programs, its environment), reply() reads that process back, and host.ask() drives them with nothing but the
package. Run:  python -I tests/test_oneshot_drivers.py
"""

import json
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))

import agent_engines
from agent_engines import antigravity, claude, codex, fixture, get_driver, oneshot, pi
from agent_engines import fixture as fixture_agent
from agent_engines.host import AskResult, Completed, Invocation, LocalHost, OneShotDriver, SessionSpec, ask

TOOLS = pathlib.Path("/", "opt", "agent-tools")  # a synthetic program folder: nothing here is started


class FakeHost:
    """A Host that starts nothing: which() names a synthetic program, execute() returns a canned process and keeps what
    it was asked to start, record() keeps the call. suffix makes every program a .cmd shim (which LocalHost refuses)."""

    def __init__(
        self,
        done: Completed | None = None,
        *,
        suffix: str = "",
        missing: tuple[str, ...] = (),
        env: dict[str, str] | None = None,
        refuse_all: bool = False,
    ) -> None:
        self.done = done or Completed(0, "")
        self.suffix, self.missing, self.refuse_all = suffix, missing, refuse_all
        self.env = dict(env or {})
        self.started: list[Invocation] = []
        self.calls: list[tuple[str, SessionSpec, AskResult]] = []

    def which(self, program: str) -> str:
        return "" if program in self.missing else str(TOOLS / (program + self.suffix))

    def refused(self, exe: str) -> str:
        return "refused by this host" if self.refuse_all else LocalHost(env={}).refused(exe)

    def environment(self) -> dict[str, str]:
        return dict(self.env)

    def execute(self, inv: Invocation) -> Completed:
        self.started.append(inv)
        return self.done

    def record(self, engine: str, spec: SessionSpec, result: AskResult) -> None:
        self.calls.append((engine, spec, result))


def jl(*events) -> str:
    return "\n".join(json.dumps(e) for e in events) + "\n"


# per driver: its engine name, its program, a successful stdout, a usage-limit stdout and an account notice stdout
CLAUDE_OK = jl({"type": "result", "is_error": False, "result": "DECISION: continue", "total_cost_usd": 0.0123})
CLAUDE_LIMIT = jl(
    {"type": "result", "is_error": True, "result": "You've hit your 5-hour limit Â· resets 4:30am (Europe/Berlin)"}
)
CLAUDE_AUTH = jl({"type": "result", "is_error": True, "result": "Invalid API key Â· Please run /login"})

CODEX_OK = jl(
    {"type": "thread.started", "thread_id": "abc"},
    {"type": "item.completed", "item": {"type": "agent_message", "text": "DECISION: continue"}},
    {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}},
)
CODEX_LIMIT = jl(
    {"type": "error", "message": "You've hit your usage limit. Upgrade to Pro or try again at Dec 10th, 2026 10:40 AM."}
)


def pi_message(text="", *, error="", cost=0.0):
    m = {"role": "assistant", "content": [{"type": "text", "text": text}], "usage": {"cost": {"total": cost}}}
    if error:
        m.update(stopReason="error", errorMessage=error)
    return {"type": "message_end", "message": m}


PI_OK = jl(pi_message("DECISION: continue", cost=0.0004))
PI_LIMIT = jl(pi_message(error="You have hit your ChatGPT usage limit (plus plan). Try again in ~254 min."))
PI_AUTH = jl(pi_message(error='401: {"error":{"message":"No auth credentials found","code":401}}'))

AGY_OK = jl({"event": "result", "result": {"status": "SUCCESS", "response": "DECISION: continue"}})
AGY_LIMIT = jl(
    {
        "event": "result",
        "result": {"status": "ERROR", "error": "You've reached your quota limit. Resets 2026-12-18T22:34:56Z."},
    }
)
AGY_AUTH = jl(
    {
        "event": "result",
        "result": {"status": "ERROR", "error": "Error: authentication required: run agy once to sign in"},
    }
)
AGY_DENIED = jl(
    {"event": "result", "result": {"status": "SUCCESS", "response": "", "denied_actions": ["read_file(x)"]}}
)

FIXTURE_OK = jl({"event": "result", "result": {"status": "SUCCESS", "response": "DECISION: continue"}})
FIXTURE_ERR = jl({"event": "result", "result": {"status": "ERROR", "error": "fixture chaos"}})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = self.tmp.name

    def spec(self, **kw) -> SessionSpec:
        return SessionSpec(**{"prompt": "Should this go ahead?", "cwd": self.cwd, "timeout": 42.0, **kw})


DRIVERS = {
    "claude": (claude.ENGINE, "claude"),
    "codex": (codex.ENGINE, "codex"),
    "pi": (pi.ENGINE, "pi"),
    "antigravity": (antigravity.ENGINE, "agy"),
}


class EveryDriverKeepsTheProtocol(Base):
    def test_all_five_are_oneshot_drivers(self):
        for driver in (claude.ENGINE, codex.ENGINE, antigravity.ENGINE, pi.ENGINE, fixture_agent.ENGINE):
            with self.subTest(driver=driver.caps.name):
                self.assertIsInstance(driver, OneShotDriver)
                self.assertTrue(driver.caps.read_only)

    def test_ask_keeps_the_prompt_cwd_signature(self):
        import inspect

        for driver in (claude.ENGINE, codex.ENGINE, antigravity.ENGINE, pi.ENGINE, fixture_agent.ENGINE):
            with self.subTest(driver=driver.caps.name):
                params = inspect.signature(driver.ask).parameters
                self.assertEqual(list(params)[:2], ["prompt", "cwd"])

    def test_program_comes_from_the_host_and_runs_where_the_spec_says(self):
        for name, (driver, program) in DRIVERS.items():
            with self.subTest(driver=name):
                inv = driver.invocation(self.spec(), FakeHost())
                self.assertEqual(inv.argv[0], str(TOOLS / program))
                self.assertEqual(inv.cwd, self.cwd)
                self.assertEqual(inv.timeout, 42.0)
                self.assertIn("Should this go ahead?", inv.stdin or "")
                self.assertNotIn("Should this go ahead?", " ".join(inv.argv))  # the prompt never in the arguments

    def test_invocation_is_deterministic(self):
        for name, (driver, _program) in DRIVERS.items():
            with self.subTest(driver=name):
                a = driver.invocation(self.spec(model="m-1", effort="high"), FakeHost())
                b = driver.invocation(self.spec(model="m-1", effort="high"), FakeHost())
                self.assertEqual((a.argv, a.stdin, a.env, a.cwd), (b.argv, b.stdin, b.env, b.cwd))

    def test_missing_program_is_an_error_not_an_exception(self):
        for name, (driver, program) in DRIVERS.items():
            with self.subTest(driver=name):
                host = FakeHost(missing=(program,))
                with self.assertRaises(RuntimeError):
                    driver.invocation(self.spec(), host)
                res = ask(driver, self.spec(), host)
                self.assertEqual(res.text, "")
                self.assertIn("not found", res.info["error"])
                self.assertEqual(host.started, [])

    def test_refused_exe_is_never_started(self):
        for name, (driver, _program) in DRIVERS.items():
            with self.subTest(driver=name):
                host = FakeHost(Completed(0, "should not be read"), suffix=".cmd")
                res = ask(driver, self.spec(), host)
                self.assertEqual(res.text, "")
                self.assertIn(".cmd/.bat", res.info["error"])
                self.assertEqual(host.started, [])
                self.assertEqual(host.calls, [])

    def test_spec_env_is_added_under_the_drivers_own(self):
        for name, (driver, _program) in DRIVERS.items():
            with self.subTest(driver=name):
                host = FakeHost(Completed(0, ""))
                ask(driver, self.spec(env={"EXTRA_FLAG": "1"}), host)
                self.assertEqual(host.started[0].env.get("EXTRA_FLAG"), "1")

    def test_timeout_is_reported(self):
        for name, (driver, _program) in DRIVERS.items():
            with self.subTest(driver=name):
                res = ask(driver, self.spec(), FakeHost(Completed(-1, "", "", 42.0, timed_out=True)))
                self.assertIn("timed out", res.info["error"])


EXPECTED_USAGE = {
    "input_tokens": 1,
    "cached_input_tokens": 2,
    "cache_write_input_tokens": 3,
    "output_tokens": 4,
    "reasoning_output_tokens": 5,
}


class ClaudeOneShot(Base):
    d = claude.ENGINE

    def test_invocation_is_read_only_and_saves_nothing(self):
        inv = self.d.invocation(self.spec(model="claude-sonnet-5-5", effort="low"), FakeHost())
        a = inv.argv
        self.assertEqual(a[a.index("--model") + 1], "claude-sonnet-5-5")
        self.assertEqual(a[a.index("--effort") + 1], "low")
        self.assertEqual(a[a.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("--no-session-persistence", a)
        self.assertIn("--strict-mcp-config", a)
        self.assertIn("Edit", a[a.index("--disallowedTools") + 1])
        self.assertEqual(a[a.index("--system-prompt") + 1], claude.DECIDER_SYSTEM)
        self.assertNotIn("--json-schema", a)
        self.assertEqual(inv.stdin, "Should this go ahead?")
        self.assertEqual(inv.env, claude.decider_env(step=False))

    def test_no_model_leaves_claude_its_own(self):
        self.assertNotIn("--model", self.d.invocation(self.spec(), FakeHost()).argv)

    def test_session_id_resumes(self):
        a = self.d.invocation(self.spec(session_id="sid-1"), FakeHost()).argv
        self.assertEqual(a[a.index("--resume") + 1], "sid-1")
        self.assertNotIn("--no-session-persistence", a)

    def test_success(self):
        host = FakeHost(Completed(0, CLAUDE_OK, secs=1.5))
        res = ask(self.d, self.spec(), host)
        self.assertEqual(res.text, "DECISION: continue")
        self.assertEqual(res.info, {"cost_usd": 0.0123, "secs": 1.5})
        self.assertEqual([c[0] for c in host.calls], ["claude"])

    def test_usage_limit(self):
        res = self.d.reply(self.spec(), Completed(1, CLAUDE_LIMIT))
        self.assertEqual(res.text, "")
        self.assertEqual(res.info["error"], "usage limit")
        self.assertEqual(res.info["usage_limit"], "4:30am (Europe/Berlin)")

    def test_usage_and_failure(self):
        usage = {
            "input_tokens": 1,
            "cache_read_input_tokens": 2,
            "cache_creation_input_tokens": 3,
            "output_tokens": 4,
            "reasoning_tokens": 5,
        }
        out = {"usage": usage, "errors": ["Bad model"], "structured_output": {"go": True}}
        result = self.d.reply(self.spec(json_schema=SCHEMA), Completed(1, jl(out)))
        self.assertEqual(result.text, "")
        self.assertNotIn("structured_output", result.info)
        self.assertEqual(result.info["usage"], EXPECTED_USAGE)
        self.assertEqual(result.info["error"], "Bad model")
        self.assertEqual(self.d.reply(self.spec(), Completed(1, "")).info["error"], "claude exited with code 1")

    def test_limit_on_stderr(self):
        res = self.d.reply(self.spec(), Completed(1, "", "Claude usage limit reached"))
        self.assertEqual(res.info["error"], "usage limit")

    def test_account_notice(self):
        res = self.d.reply(self.spec(), Completed(1, CLAUDE_AUTH))
        self.assertEqual(res.info["account"], "auth")
        self.assertNotIn("usage_limit", res.info)
        self.assertEqual(res.info["error"], json.loads(CLAUDE_AUTH)["result"])

    def test_error_and_empty(self):
        self.assertEqual(self.d.reply(self.spec(), Completed(2, "not json", "boom")).info["error"], "boom")
        self.assertEqual(self.d.reply(self.spec(), Completed(0, "")).info["error"], "claude gave no answer")


class CodexOneShot(Base):
    d = codex.ENGINE

    def test_invocation_is_read_only_and_ephemeral(self):
        a = self.d.invocation(self.spec(model="gpt-x", effort="medium"), FakeHost()).argv
        self.assertEqual(a[1], "exec")
        self.assertEqual(a[a.index("-m") + 1], "gpt-x")
        self.assertIn("model_reasoning_effort=medium", a)
        self.assertEqual(a[a.index("-s") + 1], "read-only")
        self.assertEqual(a[a.index("-C") + 1], self.cwd)
        self.assertIn("--ephemeral", a)
        self.assertEqual(a[-1], "-")

    def test_no_model_leaves_codex_its_own(self):
        self.assertNotIn("-m", self.d.invocation(self.spec(), FakeHost()).argv)

    def test_no_approval_can_lift_the_sandbox(self):
        """A user's approvals_reviewer must not approve a write: the call, fresh or resumed, never asks."""
        for spec in (self.spec(), self.spec(session_id="sid-3")):
            a = self.d.invocation(spec, FakeHost()).argv
            for pair in (["-c", "approval_policy=never"], ["-c", "sandbox_mode=read-only"]):
                self.assertTrue(any(a[i : i + 2] == pair for i in range(len(a))), (pair, a))

    def test_session_id_resumes_read_only(self):
        a = self.d.invocation(self.spec(session_id="sid-2"), FakeHost()).argv
        self.assertEqual(a[1:4], ["exec", "resume", "sid-2"])
        self.assertIn("sandbox_mode=read-only", a)
        self.assertNotIn("-C", a)

    def test_success(self):
        res = ask(self.d, self.spec(), FakeHost(Completed(0, CODEX_OK, secs=2.0)))
        self.assertEqual(res.text, "DECISION: continue")
        self.assertEqual(res.info["usage"], {"input_tokens": 10, "output_tokens": 2})
        self.assertEqual(res.info["secs"], 2.0)
        self.assertNotIn("error", res.info)

    def test_usage_limit(self):
        res = self.d.reply(self.spec(), Completed(1, CODEX_LIMIT))
        self.assertEqual(res.info, {"usage_limit": "Dec 10th, 2026 10:40 AM", "error": "usage limit"})

    def test_account_notice(self):
        res = self.d.reply(self.spec(), Completed(1, "", "Provided authentication token is expired."))
        self.assertEqual(res.info["account"], "auth")
        self.assertEqual(res.info["error"], "codex exited with code 1")

    def test_error_and_empty(self):
        self.assertEqual(self.d.reply(self.spec(), Completed(3, "")).info["error"], "codex exited with code 3")
        self.assertEqual(self.d.reply(self.spec(), Completed(0, "")).info["error"], "codex gave no answer")

    def test_partial_answer_then_failed_turn_is_no_answer(self):
        failed = CODEX_OK + jl({"type": "turn.failed", "error": {"message": "stream disconnected before completion"}})
        res = ask(self.d, self.spec(), FakeHost(Completed(0, failed)))
        self.assertEqual(res.text, "")
        self.assertEqual(res.info["error"], "stream disconnected before completion")

    def test_answer_with_a_nonzero_exit_is_no_answer(self):
        res = ask(self.d, self.spec(), FakeHost(Completed(1, CODEX_OK, "panic")))
        self.assertEqual(res.text, "")
        self.assertEqual(res.info["error"], "codex exited with code 1")

    def test_failed_turn_on_the_usage_limit(self):
        failed = CODEX_OK + jl(
            {
                "type": "turn.failed",
                "error": {
                    "message": "You've hit your usage limit. Upgrade to Pro or try again at Dec 10th, 2026 10:40 AM."
                },
            }
        )
        res = self.d.reply(self.spec(), Completed(1, failed))
        self.assertEqual(
            res.info,
            {
                "usage": {"input_tokens": 10, "output_tokens": 2},
                "usage_limit": "Dec 10th, 2026 10:40 AM",
                "error": "usage limit",
            },
        )


class PiOneShot(Base):
    d = pi.ENGINE

    def test_invocation_is_read_only_and_saves_nothing(self):
        a = self.d.invocation(self.spec(model="openrouter/x", effort="ultra"), FakeHost()).argv
        self.assertEqual(a[1:4], ["-p", "--mode", "json"])
        self.assertIn("--no-session", a)
        self.assertEqual(a[a.index("--model") + 1], "openrouter/x")
        self.assertEqual(a[a.index("--tools") + 1], "read,grep,find,ls")
        self.assertIn("--no-extensions", a)
        self.assertIn("--no-skills", a)
        self.assertEqual(a[a.index("--thinking") + 1], "max")

    def test_sum_usage(self):
        event = pi_message("ok")
        event["message"]["usage"] = {"input": 1, "cacheRead": 2, "cacheWrite": 3, "output": 4, "reasoning": 5}
        result = self.d.reply(self.spec(), Completed(0, jl(event, event)))
        self.assertEqual(result.info["usage"], {k: 2 * v for k, v in EXPECTED_USAGE.items()})

    def test_board_pi_cli_js_starts_with_node(self):
        script = str(TOOLS / "pi" / "cli.js")
        a = self.d.invocation(self.spec(), FakeHost(env={"BOARD_PI": script})).argv
        self.assertEqual(a[:2], [str(TOOLS / "node"), script])

    def test_board_pi_cli_js_without_node(self):
        host = FakeHost(env={"BOARD_PI": str(TOOLS / "cli.mjs")}, missing=("node",))
        with self.assertRaises(RuntimeError):
            self.d.invocation(self.spec(), host)

    def test_resume_is_refused(self):
        res = ask(self.d, self.spec(session_id="sid"), FakeHost())
        self.assertIn("can't resume", res.info["error"])

    def test_success(self):
        res = ask(self.d, self.spec(), FakeHost(Completed(0, PI_OK, secs=0.5)))
        self.assertEqual(res.text, "DECISION: continue")
        self.assertEqual(res.info, {"cost_usd": 0.0004, "secs": 0.5})

    def test_usage_limit(self):
        res = self.d.reply(self.spec(), Completed(0, PI_LIMIT))
        self.assertEqual(res.info["error"], "usage limit")
        self.assertTrue(res.info["usage_limit"])

    def test_account_notice(self):
        res = self.d.reply(self.spec(), Completed(0, PI_AUTH))
        self.assertEqual(res.info["account"], "auth")
        self.assertIn("401", res.info["error"])

    def test_error_and_empty(self):
        self.assertEqual(self.d.reply(self.spec(), Completed(4, "")).info["error"], "pi exited with code 4")
        self.assertEqual(self.d.reply(self.spec(), Completed(0, "")).info["error"], "pi gave no answer")


class AntigravityOneShot(Base):
    d = antigravity.ENGINE

    def test_invocation_is_one_headless_turn_with_decider_permissions(self):
        inv = self.d.invocation(self.spec(), FakeHost())
        a = inv.argv
        self.assertEqual(a[-1], "-p=")
        self.assertIn("--disable-slash-commands", a)
        settings = json.loads(a[a.index("--settings") + 1])
        for action in antigravity.DECIDER_DENY_ACTIONS:
            self.assertIn(action, settings["permissions"]["deny"])
        self.assertEqual(settings["trustedWorkspaces"], [self.cwd])
        line = json.loads(inv.stdin)
        self.assertEqual(line["event"], "user")
        self.assertTrue(line["message"]["content"].endswith("Should this go ahead?"))
        self.assertNotIn("--effort", a)  # agy's own model and effort, as Engine.ask runs it

    def test_model_and_effort(self):
        a = self.d.invocation(self.spec(model="gemini-x", effort="ultra"), FakeHost()).argv
        self.assertEqual(a[a.index("--model") + 1], "gemini-x")
        self.assertEqual(a[a.index("--effort") + 1], "max")
        b = self.d.invocation(self.spec(model="gemini-x-low", effort="high"), FakeHost()).argv
        self.assertNotIn("--effort", b)

    def test_session_id_resumes(self):
        a = self.d.invocation(self.spec(session_id="c-1"), FakeHost()).argv
        self.assertEqual(a[a.index("--conversation") + 1], "c-1")

    def test_success(self):
        res = ask(self.d, self.spec(), FakeHost(Completed(0, AGY_OK, secs=3.0)))
        self.assertEqual(res.text, "DECISION: continue")
        self.assertEqual(res.info, {"secs": 3.0})

    def test_usage_limit(self):
        res = self.d.reply(self.spec(), Completed(1, AGY_LIMIT))
        self.assertEqual(res.info["error"], "usage limit")
        self.assertTrue(res.info["usage_limit"])

    def test_account_notice(self):
        res = self.d.reply(self.spec(), Completed(1, AGY_AUTH))
        self.assertEqual(res.info["account"], "auth")

    def test_denied_and_errors(self):
        self.assertIn("denied actions", self.d.reply(self.spec(), Completed(0, AGY_DENIED)).info["error"])
        self.assertEqual(self.d.reply(self.spec(), Completed(5, "")).info["error"], "exit 5")
        self.assertEqual(self.d.reply(self.spec(), Completed(0, "")).info["error"], "Antigravity gave no answer")
        self.assertEqual(self.d.reply(self.spec(), Completed(1, "", "crashed")).info["error"], "crashed")


class AntigravityGitMetadataGrants(Base):
    """decider_permissions grants read_file only to git metadata git itself tied to the folder: a .git file that
    anybody can write never opens an unrelated folder."""

    def perms(self, cwd: pathlib.Path) -> dict:
        return antigravity.decider_permissions(str(cwd))

    def posix(self, p: pathlib.Path) -> str:
        return p.resolve().as_posix()

    def test_a_crafted_git_file_opens_nothing_unrelated(self):
        root = pathlib.Path(self.cwd).resolve()  # Windows may hand out an 8.3 short temp path
        secret = root / "elsewhere" / "secret"
        secret.mkdir(parents=True)
        (secret / "HEAD").write_text("ref: refs/heads/x\n", encoding="utf-8")
        (secret / "commondir").write_text(str(root / "elsewhere"), encoding="utf-8")
        work = root / "work"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {secret}\n", encoding="utf-8")
        allow = self.perms(work)["allow"]
        self.assertNotIn(f"read_file({self.posix(secret)})", allow)
        self.assertNotIn(f"read_file({self.posix(root / 'elsewhere')})", allow)
        self.assertEqual(allow, [f"read_file({(work / '.git').as_posix()})"])

    def test_a_fake_worktree_folder_without_its_back_reference_opens_nothing(self):
        root = pathlib.Path(self.cwd).resolve()  # Windows may hand out an 8.3 short temp path
        other = root / "other-repo" / ".git" / "worktrees" / "wt"
        other.mkdir(parents=True)
        (other / "gitdir").write_text(str(root / "someone-else" / ".git"), encoding="utf-8")
        work = root / "work"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {other}\n", encoding="utf-8")
        self.assertEqual(self.perms(work)["allow"], [f"read_file({(work / '.git').as_posix()})"])

    def test_a_worktree_whose_commondir_points_away_keeps_only_its_own_folder(self):
        root = pathlib.Path(self.cwd).resolve()  # Windows may hand out an 8.3 short temp path
        common = root / "repo" / ".git"
        wt_dir = common / "worktrees" / "wt"
        wt_dir.mkdir(parents=True)
        work = root / "wt"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {wt_dir}\n", encoding="utf-8")
        (wt_dir / "gitdir").write_text(str(work / ".git"), encoding="utf-8")
        away = root / "away"
        away.mkdir()
        (wt_dir / "commondir").write_text(str(away), encoding="utf-8")
        allow = self.perms(work)["allow"]
        self.assertIn(f"read_file({self.posix(wt_dir)})", allow)
        self.assertNotIn(f"read_file({self.posix(away)})", allow)
        (wt_dir / "commondir").write_text("../..", encoding="utf-8")  # what git writes
        self.assertIn(f"read_file({self.posix(common)})", self.perms(work)["allow"])

    def test_a_real_git_worktree_and_a_submodule_layout_are_granted(self):
        import subprocess

        root = pathlib.Path(self.cwd).resolve()  # Windows may hand out an 8.3 short temp path
        repo = root / "repo"
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.com",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "init",
            ],
            check=True,
        )
        wt = root / "wt"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(wt), "-b", "feat/x"], check=True)
        allow = self.perms(wt)["allow"]
        self.assertIn(f"read_file({self.posix(repo / '.git' / 'worktrees' / 'wt')})", allow)
        self.assertIn(f"read_file({self.posix(repo / '.git')})", allow)
        mod = repo / ".git" / "modules" / "lib"
        mod.mkdir(parents=True)
        sub = repo / "lib"
        sub.mkdir()
        (sub / ".git").write_text("gitdir: ../.git/modules/lib\n", encoding="utf-8")
        self.assertIn(f"read_file({self.posix(mod)})", self.perms(sub)["allow"])


class FixtureAgentOneShot(Base):
    d = fixture_agent.ENGINE

    def test_invocation_runs_the_shipped_cli(self):
        inv = self.d.invocation(self.spec(), FakeHost())
        self.assertEqual(inv.argv[:3], [sys.executable, "-I", str(fixture_agent.SCRIPT)])
        a = inv.argv
        self.assertIn("--ask", a)
        self.assertEqual(a[a.index("--model") + 1], fixture_agent.DEFAULT_MODEL)
        self.assertEqual(a[a.index("--decision") + 1], "auto")
        self.assertEqual(inv.stdin, "Should this go ahead?")

    def test_decision_from_spec_then_host(self):
        a = self.d.invocation(
            self.spec(env={"BOARD_FIXTURE_DECISION": "Ask-User"}), FakeHost(env={"BOARD_FIXTURE_DECISION": "allow"})
        ).argv
        self.assertEqual(a[a.index("--decision") + 1], "ask-user")
        b = self.d.invocation(self.spec(), FakeHost(env={"BOARD_FIXTURE_DECISION": "allow"})).argv
        self.assertEqual(b[b.index("--decision") + 1], "allow")

    def test_resume_is_refused(self):
        self.assertIn("can't resume", ask(self.d, self.spec(session_id="s"), FakeHost()).info["error"])

    def test_refused_exe(self):
        host = FakeHost(refuse_all=True)
        res = ask(self.d, self.spec(), host)
        self.assertEqual(res.info["error"], "refused by this host")
        self.assertEqual(host.started, [])

    def test_success_error_and_empty(self):
        ok = ask(self.d, self.spec(), FakeHost(Completed(0, FIXTURE_OK, secs=0.1)))
        self.assertEqual(
            (ok.text, ok.info), ("DECISION: continue", {"cost_usd": 0.0, "mode": "subprocess", "secs": 0.1})
        )
        self.assertEqual(self.d.reply(self.spec(), Completed(0, FIXTURE_ERR)).info["error"], "fixture chaos")
        self.assertEqual(self.d.reply(self.spec(), Completed(2, "")).info["error"], "fixture-agent exited with code 2")
        self.assertEqual(self.d.reply(self.spec(), Completed(0, "")).info["error"], "fixture-agent gave no answer")
        self.assertEqual(self.d.reply(self.spec(), Completed(0, FIXTURE_OK)).info.get("usage_limit"), None)

    def test_usage_limit(self):
        limited = jl(
            {
                "event": "result",
                "result": {"status": "ERROR", "error": "You've hit your 5-hour limit Â· resets 4:30am (Europe/Berlin)"},
            }
        )
        res = ask(self.d, self.spec(), FakeHost(Completed(1, limited)))
        self.assertEqual(res.text, "")
        self.assertEqual(res.info["error"], "usage limit")
        self.assertEqual(res.info["usage_limit"], "4:30am (Europe/Berlin)")
        untimed = self.d.reply(self.spec(), Completed(1, "", "rate limit reached"))
        self.assertEqual((untimed.info["error"], untimed.info["usage_limit"]), ("usage limit", "unknown time"))
        other = self.d.reply(self.spec(), Completed(0, FIXTURE_ERR))
        self.assertNotIn("usage_limit", other.info)

    def test_a_failed_result_after_an_answer_is_no_answer(self):
        res = self.d.reply(self.spec(), Completed(0, FIXTURE_OK + FIXTURE_ERR))
        self.assertEqual((res.text, res.info["error"]), ("", "fixture chaos"))

    def test_real_process_through_a_standalone_local_host(self):
        """The fixture CLI is real and free: host.ask() starts it through LocalHost with no board setting read."""
        host = LocalHost()
        res = ask(self.d, self.spec(prompt="Should this go ahead?", timeout=60.0), host)
        self.assertNotIn("error", res.info, res.info)
        self.assertTrue(res.text.startswith("DECISION:"), res.text)
        self.assertEqual(res.info["cost_usd"], 0.0)
        self.assertEqual([c[0] for c in host.calls], ["fixture-agent"])


SCHEMA = {"type": "object", "properties": {"go": {"type": "boolean"}}, "required": ["go"]}


class SystemPromptAndSchema(Base):
    """SessionSpec.system_prompt and .json_schema: Claude takes both natively; Pi appends the system prompt to its own;
    Codex, Antigravity and the fixture agent get both in the message. Empty values change nothing."""

    def test_defaults_are_empty_and_change_no_invocation(self):
        spec = self.spec()
        self.assertEqual((spec.system_prompt, spec.json_schema), ("", None))
        for name, (driver, _program) in DRIVERS.items():
            with self.subTest(driver=name):
                inv = driver.invocation(spec, FakeHost())
                self.assertNotIn(oneshot.SCHEMA_NOTE.strip(), inv.stdin or "")
                self.assertNotIn(oneshot.MESSAGE_MARK.strip(), inv.stdin or "")

    def test_claude_takes_its_own_system_prompt_and_schema(self):
        a = claude.ENGINE.invocation(self.spec(system_prompt="Be terse.", json_schema=SCHEMA), FakeHost()).argv
        self.assertEqual(a[a.index("--system-prompt") + 1], "Be terse.")
        self.assertEqual(json.loads(a[a.index("--json-schema") + 1]), SCHEMA)
        self.assertNotIn("Be terse.", claude.ENGINE.invocation(self.spec(system_prompt="Be terse."), FakeHost()).stdin)

    def test_pi_appends_the_system_prompt_and_puts_the_schema_in_the_message(self):
        inv = pi.ENGINE.invocation(self.spec(system_prompt="Be terse.", json_schema=SCHEMA), FakeHost())
        self.assertEqual(inv.argv[inv.argv.index("--append-system-prompt") + 1], "Be terse.")
        self.assertTrue(inv.stdin.startswith("Should this go ahead?"))
        self.assertIn(json.dumps(SCHEMA, sort_keys=True), inv.stdin)
        self.assertNotIn("--append-system-prompt", pi.ENGINE.invocation(self.spec(), FakeHost()).argv)

    def test_engines_without_a_system_prompt_get_both_in_the_message(self):
        spec = self.spec(system_prompt="Be terse.", json_schema=SCHEMA)
        for driver in (codex.ENGINE, fixture.ENGINE):
            with self.subTest(driver=driver.caps.name):
                text = driver.invocation(spec, FakeHost()).stdin
                self.assertTrue(text.startswith("Be terse." + oneshot.MESSAGE_MARK + "Should this go ahead?"))
                if driver is fixture.ENGINE:
                    argv = driver.invocation(spec, FakeHost()).argv
                    self.assertEqual(json.loads(argv[argv.index("--json-schema") + 1]), SCHEMA)
                else:
                    self.assertTrue(text.endswith(oneshot.SCHEMA_NOTE + json.dumps(SCHEMA, sort_keys=True)))
                self.assertNotIn("Be terse.", " ".join(driver.invocation(spec, FakeHost()).argv))
        line = json.loads(antigravity.ENGINE.invocation(spec, FakeHost()).stdin)
        content = line["message"]["content"]
        self.assertTrue(content.startswith(antigravity.Antigravity.DECIDER_PREFIX + "Be terse." + oneshot.MESSAGE_MARK))
        self.assertIn(json.dumps(SCHEMA, sort_keys=True), content)

    def test_claude_structured_output_is_read_back(self):
        out = jl(
            {
                "type": "result",
                "is_error": False,
                "result": "",
                "structured_output": {"go": True},
                "total_cost_usd": 0.01,
            }
        )
        res = ask(claude.ENGINE, self.spec(json_schema=SCHEMA), FakeHost(Completed(0, out)))
        self.assertEqual(res.info["structured_output"], {"go": True})
        self.assertEqual(json.loads(res.text), {"go": True})
        self.assertNotIn("error", res.info)

    def test_a_json_reply_is_parsed_on_every_engine(self):
        replies = {
            "claude": jl({"type": "result", "is_error": False, "result": '{"go": false}'}),
            "codex": jl(
                {"type": "item.completed", "item": {"type": "agent_message", "text": '```json\n{"go": false}\n```'}}
            ),
            "pi": jl(pi_message('{"go": false}')),
            "antigravity": jl({"event": "result", "result": {"status": "SUCCESS", "response": '{"go": false}'}}),
            "fixture-agent": jl({"event": "result", "result": {"status": "SUCCESS", "response": '{"go": false}'}}),
        }
        for name, out in replies.items():
            with self.subTest(driver=name):
                res = get_driver(name).reply(self.spec(json_schema=SCHEMA), Completed(0, out))
                self.assertEqual(res.info.get("structured_output"), {"go": False}, res.info)

    def test_a_reply_that_is_no_json_keeps_its_text_and_says_so(self):
        res = codex.ENGINE.reply(self.spec(json_schema=SCHEMA), Completed(0, CODEX_OK))
        self.assertEqual(res.text, "DECISION: continue")
        self.assertIn("not one JSON value", res.info["schema_error"])
        self.assertNotIn("structured_output", res.info)
        self.assertNotIn("schema_error", codex.ENGINE.reply(self.spec(), Completed(0, CODEX_OK)).info)

    def test_a_failed_call_carries_no_structured_output(self):
        res = claude.ENGINE.reply(self.spec(json_schema=SCHEMA), Completed(1, CLAUDE_LIMIT))
        self.assertEqual(res.info["error"], "usage limit")
        self.assertNotIn("structured_output", res.info)
        self.assertNotIn("schema_error", res.info)

    def test_the_real_fixture_agent_with_a_system_prompt_and_schema(self):
        res = ask(fixture.ENGINE, self.spec(system_prompt="Be terse.", json_schema=SCHEMA, timeout=60.0), LocalHost())
        self.assertNotIn("error", res.info, res.info)
        self.assertEqual(res.info["structured_output"], {"go": True})
        self.assertNotIn("schema_error", res.info)


class TheRegistry(Base):
    def test_every_engine_has_one_driver(self):
        self.assertEqual(set(agent_engines.DRIVERS), {"claude", "codex", "antigravity", "pi", "fixture-agent"})
        for name, driver in agent_engines.DRIVERS.items():
            with self.subTest(engine=name):
                self.assertIs(get_driver(name), driver)
                self.assertEqual(driver.caps.name, name)
                self.assertIsInstance(driver, OneShotDriver)

    def test_names_constants_and_classes(self):
        self.assertEqual(
            (
                agent_engines.CLAUDE,
                agent_engines.CODEX,
                agent_engines.ANTIGRAVITY,
                agent_engines.PI,
                agent_engines.FIXTURE,
            ),
            ("claude", "codex", "antigravity", "pi", "fixture-agent"),
        )
        self.assertIsInstance(get_driver("claude"), agent_engines.ClaudeDriver)
        self.assertIsInstance(get_driver("codex"), agent_engines.CodexDriver)
        self.assertIsInstance(get_driver("antigravity"), agent_engines.AntigravityDriver)
        self.assertIsInstance(get_driver("pi"), agent_engines.PiDriver)
        self.assertIsInstance(get_driver("fixture-agent"), agent_engines.FixtureDriver)

    def test_aliases_and_case(self):
        self.assertIs(get_driver("agy"), antigravity.ENGINE)
        self.assertIs(get_driver("fixture"), fixture.ENGINE)
        self.assertIs(get_driver(" Claude "), claude.ENGINE)

    def test_an_unknown_engine_is_a_key_error_naming_the_known_ones(self):
        for name in ("cloud", "gpt", ""):
            with self.subTest(name=name), self.assertRaisesRegex(KeyError, "known: claude, codex"):
                get_driver(name)

    def test_every_public_name_is_exported(self):
        for name in agent_engines.__all__:
            with self.subTest(name=name):
                self.assertTrue(hasattr(agent_engines, name))
        self.assertEqual(agent_engines.__version__, "0.1.0")


class PiProgram(Base):
    def test_pi_program_env_wins_over_path(self):
        a = pi.ENGINE.invocation(self.spec(), FakeHost(env={"PI_PROGRAM": str(TOOLS / "my-pi")})).argv
        self.assertEqual(a[0], str(TOOLS / "my-pi"))
        a = pi.ENGINE.invocation(self.spec(), FakeHost(env={"PI_PROGRAM": "", "BOARD_PI": str(TOOLS / "b-pi")})).argv
        self.assertEqual(a[0], str(TOOLS / "b-pi"))


class Efforts(unittest.TestCase):
    def test_effort_words_map_to_what_each_cli_takes(self):
        self.assertEqual(
            [claude.claude_effort(e) for e in ("low", "ultra", "ultracode", "none", "weird", "")],
            ["low", "max", "xhigh", "low", "high", "high"],
        )
        self.assertEqual([codex.codex_effort(e) for e in ("ultra", "minimal", "weird")], ["ultra", "minimal", "high"])
        self.assertEqual(
            [oneshot.thinking(e) for e in ("ultra", "none", "", "medium")], ["max", "off", "low", "medium"]
        )


if __name__ == "__main__":
    unittest.main()
