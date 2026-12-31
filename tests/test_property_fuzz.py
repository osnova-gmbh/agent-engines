import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given
from hypothesis import strategies as st

from agent_engines import LocalHost, limits, oneshot, pi, pricing, usage
from agent_engines.fixture_cli import schema_value

SCALARS = st.none() | st.booleans() | st.integers() | st.text()
VALUES = st.recursive(SCALARS, lambda s: st.lists(s) | st.dictionaries(st.text(), s), max_leaves=12)


@given(VALUES)
def test_structured(value):
    encoded = json.dumps(value)
    assert oneshot.structured(encoded) == (value, "")
    assert oneshot.structured(encoded + " garbage")[1]


def test_option_diagnostic():
    with pytest.raises(RuntimeError) as caught:
        oneshot.checked(model="-" + "x" * 100)
    shown = "-" + "x" * 59
    assert str(caught.value) == f"model {shown!r} is not a plain value (no leading '-', spaces or control characters)"


@given(st.text())
def test_checked(value):
    if value.startswith("-") or any(c.isspace() or not c.isprintable() for c in value):
        with pytest.raises(RuntimeError, match="model"):
            oneshot.checked(model=value)
    else:
        assert oneshot.checked(model=value) is None


@given(st.sampled_from(["pi", "claude", "codex", "antigravity"]), st.text(max_size=200))
def test_notices(engine, text):
    now = 1700000000.0
    assert isinstance(limits.classify(engine, text), dict)
    assert isinstance(limits.notice(text), str)
    assert limits.secs(limits.until(text, now=now, engine=engine)) > now


@given(VALUES, st.lists(st.text(), max_size=10))
def test_usage(value, argv):
    assert pricing.count(value) >= 0
    assert pricing.count(pricing.count(value)) == pricing.count(value)
    assert isinstance(usage.facts_of(argv), dict)


@given(st.dictionaries(st.text(), VALUES, max_size=5))
def test_fixture_schema(values):
    schema = {"type": "object", "properties": {k: {"const": v} for k, v in values.items()}}
    assert schema_value(schema) == values


@given(st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=12))
def test_shim_traversal(name):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "bin").mkdir()
        (root / f"x{name}.js").touch()
        shim = root / "bin" / "pi.cmd"
        shim.write_text(f'node "%~dp0/../x{name}.js" %*', encoding="utf-8")
        with pytest.raises(RuntimeError, match="unsafe"):
            pi.ENGINE.program(LocalHost({"PI_PROGRAM": str(shim)}))
