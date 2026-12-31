"""Hardening: what reaches a command line can't become an option, a git metadata grant can't be widened by a link or a
look-alike folder, untrusted CLI output can't crash the limit reader or stall the Codex regex, and the hook launcher
fails closed. Run:  python -I tests/test_security.py
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))
sys.path.insert(0, str(HERE / "tests"))

from agent_engines import antigravity, claude, codex, fixture, gate, limits, pi, text
from agent_engines.host import Completed, SessionSpec, ask
from agent_engines.oneshot import checked
from test_oneshot_drivers import FakeHost

NOT_PLAIN = ("--last", "--dangerously-bypass-approvals-and-sandbox", "-x", "a b", "a\nb", "a\tb", "a\x00b")


class NoOptionInjection(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = self.tmp.name

    def spec(self, **kw: object) -> SessionSpec:
        return SessionSpec(**{"prompt": "q", "cwd": self.cwd, **kw})  # type: ignore[arg-type]

    def refused(self, driver: object, spec: SessionSpec, host: FakeHost | None = None) -> None:
        host = host or FakeHost(Completed(0, "should not be read"))
        res = ask(driver, spec, host)  # type: ignore[arg-type]
        self.assertEqual(res.text, "")
        self.assertIn("error", res.info)
        self.assertEqual(host.started, [], "nothing may be started with a value that reads as an option")

    def test_session_ids_that_read_as_options_are_refused(self) -> None:
        for driver in (claude.ENGINE, codex.ENGINE, antigravity.ENGINE):
            for bad in NOT_PLAIN:
                with self.subTest(driver=driver.caps.name, session_id=bad):
                    self.refused(driver, self.spec(session_id=bad))
                    with self.assertRaises(RuntimeError):
                        driver.invocation(self.spec(session_id=bad), FakeHost())

    def test_models_that_read_as_options_are_refused_on_every_driver(self) -> None:
        for driver in (claude.ENGINE, codex.ENGINE, antigravity.ENGINE, pi.ENGINE, fixture.ENGINE):
            for bad in NOT_PLAIN:
                with self.subTest(driver=driver.caps.name, model=bad):
                    self.refused(driver, self.spec(model=bad))

    def test_pi_and_fixture_efforts_and_the_fixture_decision_are_checked(self) -> None:
        self.refused(pi.ENGINE, self.spec(effort="--mode"))
        self.refused(fixture.ENGINE, self.spec(effort="--summary"))
        self.refused(fixture.ENGINE, self.spec(env={fixture.DECISION_ENV: "--corpus"}))
        self.refused(fixture.ENGINE, self.spec(), FakeHost(env={fixture.DECISION_ENV: "a b"}))

    def test_plain_values_still_pass(self) -> None:
        sid = "0b6f6c1e-8a1d-4c2f-9e55-2f1c3a7b9d10"
        a = codex.ENGINE.invocation(self.spec(session_id=sid, model="gpt-5.5-codex"), FakeHost()).argv
        self.assertEqual(a[1:4], ["exec", "resume", sid])
        a = claude.ENGINE.invocation(self.spec(session_id=sid, model="claude-sonnet-5-6[1m]"), FakeHost()).argv
        self.assertEqual(a[a.index("--resume") + 1], sid)
        a = antigravity.ENGINE.invocation(self.spec(session_id="c-1", model="gemini-x-high"), FakeHost()).argv
        self.assertEqual(a[a.index("--conversation") + 1], "c-1")
        a = pi.ENGINE.invocation(self.spec(model="openrouter/vendor/model:free"), FakeHost()).argv
        self.assertEqual(a[a.index("--model") + 1], "openrouter/vendor/model:free")
        checked(empty="", other="x-y_z.1")


def link_dir(target: pathlib.Path, link: pathlib.Path) -> str:
    """A directory link the way this platform makes one without privileges: a symlink, or a junction on Windows."""
    if sys.platform == "win32":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False)
        if r.returncode:
            raise AssertionError(r.stdout + r.stderr)
        return "junction"
    link.symlink_to(target, target_is_directory=True)
    return "symlink"


class GitGrantsAreNotWidened(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name).resolve()

    def allow(self, cwd: pathlib.Path) -> list[str]:
        return antigravity.decider_permissions(str(cwd))["allow"]

    def p(self, path: pathlib.Path) -> str:
        return path.resolve().as_posix()

    def test_a_linked_git_folder_grants_nothing(self) -> None:
        elsewhere = self.root / "elsewhere" / "secret-git"
        elsewhere.mkdir(parents=True)
        (elsewhere / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        work = self.root / "work"
        work.mkdir()
        kind = link_dir(elsewhere, work / ".git")
        with self.subTest(link=kind):
            self.assertEqual(self.allow(work), [])

    def test_a_symlinked_git_file_grants_nothing(self) -> None:
        if sys.platform == "win32":
            self.skipTest("a file symlink needs a privilege Windows runners do not give; the folder case runs there")
        repo = self.root / "repo"
        wt = repo / ".git" / "worktrees" / "wt"
        wt.mkdir(parents=True)
        real = self.root / "real.git-file"
        real.write_text(f"gitdir: {wt}\n", encoding="utf-8")
        work = self.root / "work"
        work.mkdir()
        (work / ".git").symlink_to(real)
        (wt / "gitdir").write_text(str(work / ".git"), encoding="utf-8")
        self.assertEqual(self.allow(work), [])

    def test_a_worktrees_folder_outside_git_does_not_grant_the_repository_root(self) -> None:
        repo = self.root / "repo"  # the repository's own files hold worktrees/x, written by anybody who can commit
        fake = repo / "worktrees" / "x"
        fake.mkdir(parents=True)
        work = repo / "sub"
        work.mkdir()
        (work / ".git").write_text(f"gitdir: {fake}\n", encoding="utf-8")
        (fake / "gitdir").write_text(str(work / ".git"), encoding="utf-8")
        (fake / "commondir").write_text("../..", encoding="utf-8")
        allow = self.allow(work)
        self.assertNotIn(f"read_file({self.p(repo)})", allow)
        self.assertNotIn(f"read_file({self.p(fake)})", allow)
        self.assertEqual(allow, [f"read_file({(work / '.git').as_posix()})"])

    def test_a_linked_modules_folder_grants_no_submodule(self) -> None:
        repo = self.root / "repo"
        (repo / ".git").mkdir(parents=True)
        outside = self.root / "outside-modules"
        (outside / "lib").mkdir(parents=True)
        kind = link_dir(outside, repo / ".git" / "modules")
        sub = repo / "lib"
        sub.mkdir()
        (sub / ".git").write_text("gitdir: ../.git/modules/lib\n", encoding="utf-8")
        with self.subTest(link=kind):
            self.assertNotIn(f"read_file({self.p(outside / 'lib')})", self.allow(sub))


class UntrustedOutputIsRead(unittest.TestCase):
    def test_a_date_no_clock_can_hold_names_no_reset_and_does_not_raise(self) -> None:
        now = time.time()
        self.assertEqual(limits.reset_at("resets 9999-99-99T99:99Z", now), 0.0)  # raised ValueError before
        for when in ("resets 9999-99-99T99:99Z", "resets 2026-13-40T25:61", "resets 2026-00-00T00:00+99:99"):
            with self.subTest(when=when):
                self.assertIsInstance(limits.reset_at(when, now), float)
                got = limits.classify("claude", "You've hit your 5-hour limit · " + when)
                self.assertEqual(got["kind"], "limit")

    def test_the_codex_try_again_pattern_is_linear(self) -> None:
        t0 = time.monotonic()
        self.assertEqual(text.usage_limit_at("usage limit try again at Dec " + "1" * 50_000), "")
        self.assertLess(time.monotonic() - t0, 0.5)
        for when in ("Dec 1, 2026 9:05 AM", "Dec 10th, 2026 10:40 AM", "Jan 2nd, 2027 1:00 PM"):
            with self.subTest(when=when):
                self.assertEqual(
                    text.usage_limit_at(f"You've hit your usage limit. Try again later or try again at {when}."), when
                )


class TheLauncherFailsClosed(unittest.TestCase):
    def run_launcher(self, kind: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", "-S", "-c", gate.launcher(kind), *args],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def test_missing_arguments_answer_as_a_changed_copy(self) -> None:
        for kind in ("claude", "pi", "agy", "codex"):
            with self.subTest(kind=kind):
                r = self.run_launcher(kind)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(json.loads(r.stdout), gate.DENY[kind](gate.CHANGED[kind]))

    def test_an_unreadable_check_answers_as_a_changed_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for kind in ("pi", "codex"):
                with self.subTest(kind=kind):
                    r = self.run_launcher(kind, os.path.join(tmp, "missing.py"), "0" * 64)
                    self.assertEqual(json.loads(r.stdout), gate.DENY[kind](gate.CHANGED[kind]))

    def test_the_checked_program_runs_with_its_own_errors_and_arguments(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            prog = pathlib.Path(tmp) / "check.py"
            prog.write_text("import sys\nprint('ran', sys.argv[1:])\nraise SystemExit(3)\n", encoding="utf-8")
            sha = hashlib.sha256(prog.read_bytes()).hexdigest()
            r = self.run_launcher("codex", str(prog), sha, "--extra")
            self.assertEqual((r.returncode, r.stdout.strip()), (3, "ran ['--extra']"))
            prog.write_text("raise ValueError('own error')\n", encoding="utf-8")
            r = self.run_launcher("codex", str(prog), hashlib.sha256(prog.read_bytes()).hexdigest())
            self.assertEqual(r.returncode, 1)
            self.assertIn("own error", r.stderr)
            self.assertEqual(r.stdout, "", "the check's own error is no deny answer from the launcher")


if __name__ == "__main__":
    unittest.main()
