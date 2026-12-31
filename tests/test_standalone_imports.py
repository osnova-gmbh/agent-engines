"""Every module of agent_engines imports in a fresh `python -I` with no board module and no third-party package.

Each check starts a new interpreter that installs an import hook refusing any `board` module and any top-level module
outside the standard library and agent_engines itself, then imports the module. A module that reaches for either fails
here with the name it reached for. The source is also read: no `board` import may stand anywhere in it, not even inside
a function, where an import-time check would not see it.
Run:  python -I tests/test_standalone_imports.py
"""

import ast
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
SRC = HERE / "src"
PACKAGE = SRC / "agent_engines"

# The pure modules taken from the board (docs/engines.md, Phase B, step 1).
STANDALONE_ENGINE_MODULES = (
    "base",
    "caps",
    "cloudreceipts",
    "codex_paths",
    "events",
    "gate",
    "git",
    "handover",
    "host",
    "limits",
    "oneshot",
    "pricing",
    "quota",
    "text",
    "usage",
    "wording",
)
# The standalone one-shot drivers and the fixture agent's own CLI.
DRIVER_MODULES = ("claude", "codex", "pi", "antigravity", "fixture", "fixture_cli")

PROBE = r"""
import importlib, importlib.abc, importlib.machinery, json, sys
sys.path[:0] = sys.argv[1].split(__import__("os").pathsep)
target = sys.argv[2]
stdlib = set(sys.stdlib_module_names) | set(sys.builtin_module_names)
before = set(sys.modules)
refused = []

class Guard(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target_=None):
        top = name.split(".")[0]
        if top in stdlib or top == "agent_engines":
            return None
        # a module outside the standard library: refused when this interpreter could load it (an optional import of
        # a module that exists nowhere, such as a compatibility probe in the standard library, fails as it would anyway)
        if top == "board" or importlib.machinery.PathFinder.find_spec(name, path) is not None:
            refused.append(name)
            raise ImportError(f"refused module {name}", name=name)
        return None

sys.meta_path.insert(0, Guard())
importlib.import_module(target)
foreign = sorted(k for k in set(sys.modules) - before if k.split(".")[0] not in stdlib
                 and k.split(".")[0] != "agent_engines")
print(json.dumps({"refused": refused, "foreign": foreign}))
"""


def probe(target: str, extra: str = "") -> dict[str, list[str]]:
    with tempfile.TemporaryDirectory() as data:
        env = {"PATH": "", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
        r = subprocess.run(
            [sys.executable, "-I", "-c", PROBE, os.pathsep.join(filter(None, (str(SRC), extra))), target],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            cwd=data,
            check=False,
        )
    if r.returncode:
        raise AssertionError(f"importing {target} failed:\n{r.stderr[-2000:]}")
    result: dict[str, list[str]] = json.loads(r.stdout.strip().splitlines()[-1])
    return result


def imported_names(path: pathlib.Path) -> list[str]:
    """Every absolute module name an import statement in the file names, wherever it stands."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names.append(node.module)
    return names


class EnginesImportStandalone(unittest.TestCase):
    def test_every_listed_module_exists_and_every_module_is_listed(self) -> None:
        listed = {*STANDALONE_ENGINE_MODULES, *DRIVER_MODULES, "__init__"}
        on_disk = {p.stem for p in PACKAGE.glob("*.py")}
        self.assertEqual(on_disk, listed)
        self.assertTrue((PACKAGE / "py.typed").is_file())

    def test_the_package_and_every_module_import_with_nothing_but_the_standard_library(self) -> None:
        for name in ("agent_engines", *(f"agent_engines.{m}" for m in (*STANDALONE_ENGINE_MODULES, *DRIVER_MODULES))):
            with self.subTest(module=name):
                self.assertEqual(probe(name), {"refused": [], "foreign": []}, f"{name} reaches outside the stdlib")

    def test_no_board_import_anywhere_in_the_source(self) -> None:
        found = []
        for path in sorted(PACKAGE.rglob("*.py")):
            for name in imported_names(path):
                if name == "board" or name.startswith("board."):
                    found.append(f"{path.name}: {name}")
        self.assertEqual(found, [])

    def test_relative_imports_stay_inside_the_package(self) -> None:
        for path in sorted(PACKAGE.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level:
                    with self.subTest(file=path.name, module=node.module):
                        self.assertEqual(node.level, 1, "an import that climbs out of the package")

    def test_the_guard_refuses_an_installed_module_outside_the_standard_library(self) -> None:
        """The probe is real: a module outside the standard library that could be loaded is refused and reported."""
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "board").mkdir()
            (pathlib.Path(tmp) / "board" / "__init__.py").write_text("", encoding="utf-8")
            (pathlib.Path(tmp) / "thirdparty_stand_in.py").write_text("", encoding="utf-8")
            for name in ("board", "thirdparty_stand_in"):
                with self.subTest(module=name), self.assertRaisesRegex(AssertionError, f"refused module {name}"):
                    probe(name, extra=tmp)

    def test_no_runtime_dependency_is_declared(self) -> None:
        import tomllib

        project = tomllib.loads((HERE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["dependencies"], [])
        self.assertEqual(project["requires-python"], ">=3.11")

    def test_cloud_receipt_helpers_work_standalone(self) -> None:
        """The receipt names a cloud relay agrees on come from cloudreceipts.py, with nothing else loaded."""
        code = (
            "import sys, pathlib, json; sys.path.insert(0, sys.argv[1]); from agent_engines import cloudreceipts as c;"
            "g = c.guard_path(sys.argv[2], 'T1'); print(json.dumps({"
            "'guard': g.as_posix(), 'collected': c.collected(g, 'm1').as_posix(),"
            "'abandoned': c.abandoned_run(g, 'r1').as_posix(),"
            "'ids': c.check_ids('x Check Cloud thread s-1 (message m-2) y'),"
            "'none': c.check_ids('nothing'), 'linked_missing': c.linked(g),"
            "'board': sorted(k for k in sys.modules if k == 'board' or k.startswith('board.'))}))"
        )
        with tempfile.TemporaryDirectory() as data:
            r = subprocess.run(
                [sys.executable, "-I", "-c", code, str(SRC), data],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=data,
                check=False,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout)
            root = pathlib.Path(data).as_posix()
        import hashlib

        def h(s: str) -> str:
            return hashlib.sha256(s.encode()).hexdigest()

        self.assertEqual(got["guard"], f"{root}/cloud-requests/{h('T1')}")
        self.assertEqual(got["collected"], f"{root}/cloud-requests/collected/{h('T1')}-{h('m1')}.json")
        self.assertEqual(got["abandoned"], f"{root}/cloud-requests/abandoned/{h('T1')}-{h('r1')}")
        self.assertEqual(got["ids"], ["s-1", "m-2"])
        self.assertIsNone(got["none"])
        self.assertTrue(got["linked_missing"], "a path that cannot be read is never trusted")
        self.assertEqual(got["board"], [])

    def test_oneshot_reply_reads_an_account_notice_standalone(self) -> None:
        code = (
            "import sys, json\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from agent_engines import oneshot\n"
            "ev = {'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'error',\n"
            "      'errorMessage': 'You have hit your usage limit. Try again at 11:30 PM.'}}\n"
            "final, info = oneshot.reply(json.dumps(ev))\n"
            "print(json.dumps({'info': info, 'board': sorted(k for k in sys.modules if k.startswith('board'))}))\n"
        )
        with tempfile.TemporaryDirectory() as data:
            r = subprocess.run(
                [sys.executable, "-I", "-c", code, str(SRC)],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=data,
                env={"PATH": "", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
                check=False,
            )
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual(got["board"], [])
        self.assertEqual(got["info"].get("error"), "usage limit")
        self.assertTrue(got["info"].get("usage_limit"))


if __name__ == "__main__":
    unittest.main()
