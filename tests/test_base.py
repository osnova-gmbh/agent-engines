"""The steerable-run contract (base.py) with no board: a RunContext needs a RunHost for run folders and runners, plans
with LocalHost otherwise, and plan_session() puts a standalone caller's spec on the thread a driver plans on.
Run:  python -I tests/test_base.py
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))

from agent_engines import base
from agent_engines.caps import CAPS
from agent_engines.host import Host, LocalHost, SessionSpec


class NotAHost:
    """Has no run folders or runners: not a RunHost."""


class MyRunHost(LocalHost):
    def __init__(self, root: pathlib.Path) -> None:
        super().__init__()
        self.root = root

    def run_dir(self, tid: str, run_id: str) -> pathlib.Path:
        return self.root / f"{tid}-{run_id}"

    def runner(self, name: str) -> str:
        return str(self.root / "runners" / name)

    def python(self) -> str:
        return "py-mine"


def context(host: object) -> base.RunContext:
    return base.RunContext(tid="T1", thread={}, message={}, run_id="r1", text="hi", host=host)  # type: ignore[arg-type]


class RunContexts(unittest.TestCase):
    def test_without_a_host_it_plans_with_a_local_host_but_keeps_no_run_folder(self):
        ctx = context(None)
        self.assertIsInstance(ctx.on(), LocalHost)
        self.assertIn(".cmd/.bat", ctx.refused("agent.cmd"))
        with self.assertRaises(TypeError):
            ctx.run_dir()

    def test_a_host_that_keeps_no_run_folders_is_refused(self):
        ctx = context(NotAHost())
        with self.assertRaises(TypeError):
            ctx.run_dir()
        with self.assertRaises(TypeError):
            ctx.runner_args("steer_runner.py", pathlib.Path("run.json"))

    def test_a_run_host_is_used_as_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = MyRunHost(pathlib.Path(tmp))
            self.assertIsInstance(host, base.RunHost)
            self.assertIsInstance(host, Host)
            ctx = context(host)
            self.assertEqual(ctx.run_dir(), pathlib.Path(tmp) / "T1-r1")
            self.assertEqual(
                ctx.runner_args("steer_runner.py", pathlib.Path("run.json")),
                ["py-mine", "-I", str(pathlib.Path(tmp) / "runners" / "steer_runner.py"), "run.json"],
            )


class StandInDriver:
    caps = CAPS["pi"]

    def plan_run(self, ctx: base.RunContext) -> base.RunPlan:
        ctx.thread.setdefault("pi_sid", "new-sid")
        return base.RunPlan(["agent", ctx.text], env={"OWN": "1", "SHARED": "driver"})


class PlanSession(unittest.TestCase):
    def test_the_spec_goes_on_the_thread_and_its_env_under_the_plans(self):
        spec = SessionSpec(
            "do it",
            "/work",
            model="m",
            effort="high",
            read_only=True,
            session_id="sid-1",
            env={"SHARED": "spec", "EXTRA": "x"},
        )
        plan, thread = base.plan_session(StandInDriver(), spec, tid="T1", run_id="r1", thread={"keep": 1})
        self.assertEqual(plan.args, ["agent", "do it"])
        self.assertEqual(plan.env, {"OWN": "1", "SHARED": "driver", "EXTRA": "x"})
        self.assertEqual(
            thread, {"keep": 1, "cwd": "/work", "model": "m", "effort": "high", "mode": "plan", "pi_sid": "sid-1"}
        )

    def test_a_driver_that_starts_a_conversation_leaves_its_id(self):
        _plan, thread = base.plan_session(StandInDriver(), SessionSpec("x", "/w", read_only=False), tid="T", run_id="r")
        self.assertEqual(thread["pi_sid"], "new-sid")
        self.assertNotIn("mode", thread)


class Helpers(unittest.TestCase):
    def test_json_line_keeps_unicode_and_replaces_lone_surrogates(self):
        self.assertEqual(base.json_line({"a": "ü"}), '{"a": "ü"}')
        self.assertEqual(json.loads(base.json_line({"a": "\ud800"})), {"a": "?"})

    def test_kill_child_tree_ends_a_real_process(self):
        kw = {"start_new_session": True} if sys.platform != "win32" else {}
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **kw)  # type: ignore[call-overload]
        base.kill_child_tree(child)
        self.assertIsNotNone(child.wait(timeout=20))


if __name__ == "__main__":
    unittest.main()
