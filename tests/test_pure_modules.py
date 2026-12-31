"""The pure modules read what the CLIs print with nothing but the package: one event shape, limit and account wording,
prices (an unknown model is unpriced, never $0), the facts of a command line, the capability table and the hook
launchers. Run:  python -I tests/test_pure_modules.py
"""

import pathlib
import subprocess
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))
sys.path.insert(0, str(HERE / "tests"))

from agent_engines import antigravity, caps, claude, codex, events, fixture, gate, git, limits, pi, pricing, text, usage
from agent_engines.host import SessionSpec
from test_oneshot_drivers import FakeHost


class OneEventShape(unittest.TestCase):
    def test_a_claude_tool_call_is_a_shell_command_with_its_live_line(self):
        ev = {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]},
        }
        start, work = events.read(ev)
        self.assertEqual((start.kind, start.id, start.is_command, start.command), ("tool_start", "t1", True, "ls"))
        self.assertEqual((work.kind, work.text), ("work", "· running: ls"))

    def test_a_claude_result_is_a_turn_end(self):
        (end,) = events.read({"type": "result", "result": "hi", "total_cost_usd": 0.1, "session_id": "s"})
        self.assertEqual(end.kind, "turn_end")
        self.assertEqual((end.data["final"], end.data["cost"], end.data["session"]), ("hi", 0.1, "s"))

    def test_shapes(self):
        self.assertEqual(events.shape({"type": "item.completed"}), events.CODEX)
        self.assertEqual(events.shape({"type": "assistant"}), events.CLAUDE)
        self.assertEqual(events.shape({"type": "board.run"}), "")
        self.assertEqual(events.read("not an event"), [])


class LimitWording(unittest.TestCase):
    def test_each_engine_says_its_limit_and_its_sign_in(self):
        got = limits.classify("claude", "You've hit your 5-hour limit · resets 4:30am (Europe/Berlin)")
        self.assertEqual((got["kind"], got["when"]), ("limit", "4:30am (Europe/Berlin)"))
        self.assertEqual(limits.classify("codex", "Provided authentication token is expired.")["kind"], "auth")
        self.assertEqual(limits.classify("claude", "all good"), {})
        self.assertEqual(
            limits.notice("You've hit your 5-hour limit · resets 4:30am (Europe/Berlin)"), "4:30am (Europe/Berlin)"
        )
        self.assertEqual(limits.session_lost("No conversation found with session ID: abc")["kind"], "session")

    def test_codex_try_again_at(self):
        self.assertEqual(
            text.usage_limit_at("You've hit your usage limit. Upgrade to Pro or try again at Dec 10th, 2026 10:40 AM."),
            "Dec 10th, 2026 10:40 AM",
        )
        self.assertEqual(text.usage_limit_at("nothing"), "")

    def test_stamp_and_secs_round_trip(self):
        self.assertEqual(limits.secs(limits.stamp(1_800_000_000.0)), 1_800_000_000.0)


class Prices(unittest.TestCase):
    def test_an_unknown_model_is_unpriced_never_free(self):
        self.assertIsNone(pricing.usage_usd("claude-unknown-x", {"inputTokens": 1000}))

    def test_a_known_model_has_a_price(self):
        usd = pricing.usage_usd("claude-sonnet-4-5", {"inputTokens": 1_000_000})
        self.assertIsNotNone(usd)
        self.assertGreater(usd or 0, 0)


class CommandLineFacts(unittest.TestCase):
    def test_every_drivers_command_line_names_its_engine_model_and_effort(self):
        spec = SessionSpec("q", str(HERE), model="m1", effort="medium")
        for driver in (claude.ENGINE, codex.ENGINE, pi.ENGINE, antigravity.ENGINE, fixture.ENGINE):
            with self.subTest(driver=driver.caps.name):
                facts = usage.facts_of(driver.invocation(spec, FakeHost()).argv)
                self.assertEqual((facts["engine"], facts["model"], facts["effort"]), (driver.caps.name, "m1", "medium"))


class CapabilityTable(unittest.TestCase):
    def test_names_and_lookups(self):
        self.assertEqual(caps.names(work=True), ("claude", "codex", "pi", "antigravity"))
        self.assertEqual(caps.names(paid=True), ("pi",))
        self.assertIn("fixture-agent", caps.names(work=True, include_synthetic=True))
        self.assertEqual(caps.engine_of({"engine": "codex"}), "codex")
        self.assertEqual(caps.engine_of({"engine": "cloud"}), "claude")
        with self.assertRaises(KeyError):
            caps.caps_of("nope")


class Launchers(unittest.TestCase):
    def test_a_launcher_is_one_line_of_python_for_every_engine(self):
        for kind in ("claude", "pi", "agy", "codex"):
            with self.subTest(kind=kind):
                code = gate.launcher(kind)
                self.assertNotIn("\n", code)
                compile(code, "<launcher>", "exec")

    def test_agy_and_codex_read_the_launcher_as_one_command_line_so_it_has_no_double_quote(self):
        for kind in ("agy", "codex"):
            with self.subTest(kind=kind):
                self.assertNotIn('"', gate.launcher(kind))

    def test_git_safe_options_turn_off_what_runs_programs(self):
        self.assertIn("core.fsmonitor=false", git.GIT_SAFE)
        r = subprocess.run(["git", *git.GIT_SAFE, "--version"], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
