"""A break in the compatibility-controlled API must carry the version bump in the same change.

The fixture `public-api-abe104e.json` is the surface recorded at commit abe104e, the last 0.1.0
commit before `common.agent_tools.search` renamed `redis=` to `valkey=`. A consumer that pinned
abe104e with `==0.1.0` and moved its commit pin to a later 0.1.0 commit got
`TypeError: search() got an unexpected keyword argument 'redis'` with no version change.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from packaging.version import Version


if TYPE_CHECKING:
    from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]
ABE104E = json.loads((ROOT / "tests/fixtures/public-api-abe104e.json").read_text())


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_public_api", ROOT / "scripts/check-public-api.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _load_script()


@pytest.fixture(scope="module")
def surface() -> dict[str, dict[str, Any]]:
    return check.current_surface()


def _version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def test_the_recorded_surface_matches_the_code_and_the_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert check.main([]) == 0, capsys.readouterr().err
    recorded = json.loads((ROOT / "docs/public-api.json").read_text())
    assert recorded["version"] == _version()


def test_the_valkey_rename_breaks_the_surface_that_shipped_as_0_1_0(surface: dict[str, dict[str, Any]]) -> None:
    assert ABE104E["version"] == "0.1.0"
    assert "redis" in ABE104E["modules"]["common.agent_tools"]["search"]["signature"]

    blocking, _ = check.evaluate(ABE104E, surface, "0.1.0")

    assert "common.agent_tools.search: keyword argument 'redis' was removed" in blocking


def test_the_current_version_carries_the_bump_for_every_break_since_0_1_0(surface: dict[str, dict[str, Any]]) -> None:
    """Fails at 0.1.0: the code broke `search(redis=...)` and still claimed that version."""
    version = _version()

    blocking, _ = check.evaluate(ABE104E, surface, version)

    assert blocking == []
    assert Version(version) >= Version("0.2.0")


def test_the_distributions_require_each_other_at_the_bumped_version() -> None:
    agent_tools = tomllib.loads((ROOT / "agent-tools/pyproject.toml").read_text())["project"]
    assert agent_tools["version"] == _version()
    assert agent_tools["dependencies"] == [f"groovemap-runtime=={_version()}"]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("(*, pool, redis, q)", "(*, pool, valkey, q)", ["keyword argument 'redis' was removed", "parameter 'valkey' is now required"]),
        ("(a, b=...)", "(a, b=..., c=...)", []),
        ("(a, *, b=...)", "(a, *, b=..., c=...)", []),
        ("(a)", "(a, b)", ["parameter 'b' is now required"]),
        ("(a, b=...)", "(a, b)", ["parameter 'b' is now required"]),
        ("(a, b)", "(b, a)", ["positional parameter 'a' moved from position 1 to 2", "positional parameter 'b' moved from position 2 to 1"]),
        ("(a, b)", "(a)", ["positional parameter 2 ('b') was removed", "keyword argument 'b' was removed"]),
        ("(a, b)", "(a, *args, **kwargs)", []),
        ("(a, /, b)", "(x, /, b)", []),
        ("(a, b)", "(a, /, b)", ["parameter 'a' can no longer be passed by keyword"]),
        ("(a, b)", "(a, *, b)", ["positional parameter 2 ('b') was removed"]),
        ("(*args, **kwargs)", "(*args)", ["**kwargs is no longer accepted"]),
        ("(*args, **kwargs)", "(**kwargs)", ["*args is no longer accepted"]),
        ("(a)", "(a)", []),
        (None, "(a)", []),
        ("(a)", None, ["its signature can no longer be inspected"]),
    ],
)
def test_signature_breaks(old: str | None, new: str | None, expected: list[str]) -> None:
    assert check.signature_breaks(old, new) == expected


def test_removed_names_members_and_changed_kinds_break() -> None:
    old = {
        "common": {
            "gone": {"kind": "function", "signature": "()"},
            "Engine": {
                "kind": "class",
                "signature": "()",
                "members": {"run": {"kind": "method", "signature": "(self, x)"}, "size": {"kind": "property"}},
            },
            "LIMIT": {"kind": "value", "type": "int"},
            "build": {"kind": "function", "signature": "()"},
        }
    }
    new = {
        "common": {
            "Engine": {"kind": "class", "signature": "()", "members": {"run": {"kind": "method", "signature": "(self)"}}},
            "LIMIT": {"kind": "value", "type": "float"},
            "build": {"kind": "class", "signature": "()", "members": {}},
            "added": {"kind": "function", "signature": "()"},
        }
    }

    assert sorted(check.breaking_changes(old, new)) == [
        "common.Engine.run: keyword argument 'x' was removed",
        "common.Engine.run: positional parameter 2 ('x') was removed",
        "common.Engine.size was removed",
        "common.LIMIT changed type from int to float",
        "common.build changed from a function to a class",
        "common.gone was removed",
    ]
    assert check.breaking_changes(new, {"common": {**new["common"], "more": {"kind": "value", "type": "str"}}}) == []


@pytest.mark.parametrize(
    ("recorded", "current", "allowed"),
    [
        ("0.1.0", "0.1.0", False),
        ("0.1.0", "0.1.1", False),
        ("0.1.0", "0.2.0", True),
        ("0.9.3", "1.0.0", True),
        ("1.2.0", "1.3.0", False),
        ("1.2.0", "2.0.0", True),
    ],
)
def test_a_break_needs_the_minor_bump_on_0_x_and_the_major_bump_from_1_0(recorded: str, current: str, allowed: bool) -> None:
    assert check.allows_breaking(recorded, current) is allowed


def test_an_additive_change_or_a_bump_only_marks_the_recording_stale(surface: dict[str, dict[str, Any]]) -> None:
    version = _version()
    recorded = {"schema_version": 1, "version": version, "modules": surface}
    fewer = {**surface, "common.agent_tools": {name: entry for name, entry in surface["common.agent_tools"].items() if name != "media_of"}}

    assert check.evaluate(recorded, surface, version) == ([], [])
    assert check.evaluate({**recorded, "modules": fewer}, surface, version) == ([], ["the public surface changed since it was recorded"])
    bumped = str(Version(version).major) + "." + str(Version(version).minor + 1) + ".0"
    assert check.evaluate(recorded, surface, bumped) == ([], [f"the recording is for {version}, the distributions are {bumped}"])


def _with_recording(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, recording: dict[str, Any]) -> Path:
    path = tmp_path / "docs/public-api.json"
    path.parent.mkdir()
    path.write_text(json.dumps(recording))
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "SNAPSHOT", path)
    monkeypatch.setattr(check, "current_version", lambda: "0.1.0")
    return path


def test_check_and_write_refuse_a_break_without_the_bump(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _with_recording(monkeypatch, tmp_path, ABE104E)

    assert check.main([]) == 1
    assert check.main(["--write"]) == 1
    error = capsys.readouterr().err
    assert "breaks at version 0.1.0" in error
    assert "keyword argument 'redis' was removed" in error
    assert "just bump" in error
    assert json.loads(path.read_text()) == ABE104E


def test_write_records_a_compatible_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, surface: dict[str, dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    fewer = {**surface, "common.agent_tools": {name: entry for name, entry in surface["common.agent_tools"].items() if name != "media_of"}}
    path = _with_recording(monkeypatch, tmp_path, {"schema_version": 1, "version": "0.1.0", "modules": fewer})

    assert check.main([]) == 1
    assert "just public-api-record" in capsys.readouterr().err
    assert check.main(["--write"]) == 0
    assert json.loads(path.read_text()) == {"schema_version": 1, "version": "0.1.0", "modules": surface}
    assert check.main([]) == 0


def test_an_unknown_recording_schema_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _with_recording(monkeypatch, tmp_path, {"schema_version": 2, "version": "0.1.0", "modules": {}})

    assert check.main([]) == 2


def test_bump_re_records_the_surface_and_check_runs_the_guard() -> None:
    justfile = (ROOT / "Justfile").read_text()
    check_line = next(line for line in justfile.splitlines() if line.startswith("check: "))

    assert " public-api-check " in check_line
    assert "uv lock\n    uv run python scripts/check-public-api.py --write\n" in justfile
    assert "uv run cz --no-raise 3,21 bump --dry-run --changelog --yes --check-consistency" in justfile
