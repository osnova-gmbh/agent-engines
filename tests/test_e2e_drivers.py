"""Offline processes by default. Set AGENT_ENGINES_LIVE=1 and select -m live_e2e for paid calls."""

import json
import os
import shutil
import sys
from dataclasses import replace

import pytest

from agent_engines import LocalHost, SessionSpec, ask, get_driver, pi

ENGINES = ("claude", "codex", "pi", "antigravity")
SCHEMA = {
    "type": "object",
    "properties": {"go": {"type": "boolean"}},
    "required": ["go"],
    "additionalProperties": False,
}


def request(engine, cwd, host, schema=SCHEMA):
    spec = SessionSpec(prompt='Return {"go":true} only.', cwd=str(cwd), json_schema=schema, timeout=120)
    return ask(get_driver(engine), spec, host)


def test_fixture(tmp_path):
    properties = {
        "go": {"type": "boolean"},
        "count": {"type": "integer"},
        "ratio": {"type": "number"},
        "label": {"type": "string"},
        "items": {"type": "array", "items": {"enum": ["first", "second"]}},
        "fixed": {"const": False},
    }
    schema = {"type": "object", "properties": properties, "required": list(properties)}
    result = request("fixture-agent", tmp_path, LocalHost(), schema)
    expected = {"go": True, "count": 1, "ratio": 1.5, "label": "fixture", "items": ["first"], "fixed": False}
    assert result.info["structured_output"] == expected == json.loads(result.text)


class ScriptHost(LocalHost):
    def which(self, program):
        return sys.executable

    def execute(self, inv):
        return super().execute(replace(inv, argv=[sys.executable, "-I", "cli.py", *inv.argv[1:]]))


@pytest.mark.parametrize("engine", ["claude", "codex", "antigravity"])
def test_subprocess(tmp_path, engine):
    (tmp_path / "cli.py").write_text(
        """
import json, sys
args = sys.argv[1:]
prompt = sys.stdin.read()
assert "Return" in prompt
answer = '{"go":true}'
if "--json-schema" in args:
    assert json.loads(args[args.index("--json-schema")+1])["required"] == ["go"]
    event = {"structured_output": json.loads(answer), "usage": {"input_tokens": 12}}
elif "exec" in args:
    assert "--json" in args and "JSON Schema" in prompt
    event = {"type": "item.completed", "item": {"type": "agent_message", "text": answer}}
else:
    assert "--settings" in args and "JSON Schema" in json.loads(prompt)["message"]["content"]
    event = {"event": "result", "result": {"status": "SUCCESS", "response": answer}}
print(json.dumps(event))
""",
        encoding="utf-8",
    )
    result = request(engine, tmp_path, ScriptHost())
    assert result.info.get("structured_output") == {"go": True}, result.info
    if engine == "claude":
        assert result.info["usage"]["input_tokens"] == 12


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_pi_node(tmp_path):
    script = tmp_path / "cli.cjs"
    script.write_text(
        """
const prompt = require("fs").readFileSync(0, "utf8");
if (!prompt.includes("JSON Schema") || !process.argv.includes("--no-session")) process.exit(2);
console.log(JSON.stringify({type:"message_end",message:{role:"assistant",
  content:[{type:"text",text:JSON.stringify({go:true})}],usage:{input:7,cacheRead:2}}}));
""",
        encoding="utf-8",
    )
    shim = tmp_path / "pi.CMD"
    shim.write_text('node "%~dp0\\cli.cjs" %*', encoding="utf-8")
    result = request("pi", tmp_path, LocalHost({**os.environ, "PI_PROGRAM": str(shim)}))
    assert result.info.get("structured_output") == {"go": True}, result.info
    assert result.info["usage"]["cached_input_tokens"] == 2


@pytest.mark.parametrize(
    ("launcher", "relative"),
    [
        ("node", r"\..\global\v11\pkg\node_modules\@earendil-works\pi-coding-agent\dist\bundle\cli.js"),
        ('"%_prog%"', r"\node_modules\pi\cli.mjs"),
    ],
)
def test_shim(tmp_path, launcher, relative):
    folder = tmp_path / "bin"
    folder.mkdir()
    target = folder.joinpath(*relative[1:].split("\\")).resolve()
    target.parent.mkdir(parents=True)
    target.touch()
    prefix = "%~dp0" if launcher == "node" else "%dp0%"
    shim = folder / "pi.bat"
    shim.write_text(f'@echo off\n{launcher}  "{prefix}{relative}" %*\n', encoding="utf-8")
    host = LocalHost({})
    host.which = lambda program: str(shim) if program == "pi" else sys.executable
    assert pi.ENGINE.program(host) == [sys.executable, str(target)]


def _pnpm_layout(tmp_path, destination):
    """pnpm_home/bin/pi.CMD -> global/v11/node_modules/pkg (a symlink to `destination`) -> cli.js."""
    (tmp_path / "bin").mkdir()
    package = tmp_path / "global" / "v11" / "node_modules" / "pkg"
    package.parent.mkdir(parents=True)
    (destination / "dist").mkdir(parents=True)
    (destination / "dist" / "cli.js").touch()
    try:
        package.symlink_to(destination, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    shim = tmp_path / "bin" / "pi.CMD"
    shim.write_text('node "%~dp0\\..\\global\\v11\\node_modules\\pkg\\dist\\cli.js" %*', encoding="utf-8")
    return shim, destination / "dist" / "cli.js"


def test_pnpm_store_symlink(tmp_path):
    shim, target = _pnpm_layout(tmp_path, tmp_path / "store" / "v11" / "links" / "pkg")
    host = LocalHost({"PI_PROGRAM": str(shim)})
    host.which = lambda program: sys.executable
    assert pi.ENGINE.program(host) == [sys.executable, str(target.resolve())]


def test_pnpm_symlink_escape_refused(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    shim, _ = _pnpm_layout(home, tmp_path / "elsewhere" / "pkg")
    with pytest.raises(RuntimeError, match="unsafe"):
        pi.ENGINE.program(ScriptHost({"PI_PROGRAM": str(shim)}))


@pytest.mark.parametrize(
    "line",
    [
        'node "%~dp0\\..\\cli.js" %*',
        'node "%~dp0\\cli.js" %* & echo bad',
        'node "%~dp0\\missing.js" %*',
        'node "%~dp0\\cli.exe" %*',
        'cmd /c "%~dp0\\cli.js" %*',
        'node "%~dp0\\cli.js" %*\nnode "%~dp0\\other.js" %*',
    ],
)
def test_refuse_shim(tmp_path, line):
    folder = tmp_path / "bin"
    folder.mkdir()
    for path in (tmp_path / "cli.js", folder / "cli.js", folder / "other.js", folder / "cli.exe"):
        path.touch()
    shim = folder / "pi.cmd"
    shim.write_text(line, encoding="utf-8")
    with pytest.raises(RuntimeError, match="unsafe"):
        pi.ENGINE.program(ScriptHost({"PI_PROGRAM": str(shim)}))


@pytest.mark.live_e2e
@pytest.mark.skipif(os.getenv("AGENT_ENGINES_LIVE") != "1", reason="requires explicit live opt-in")
@pytest.mark.parametrize("engine", ENGINES)
def test_live(tmp_path, engine):
    result = request(engine, tmp_path, LocalHost())
    assert result.info.get("structured_output") == {"go": True}, result.info
