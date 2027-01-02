"""A break in the compatibility-controlled API must carry the version bump in the same change.

The fixture `public-api-abe104e.json` is the surface recorded at commit abe104e, the last 0.1.0
commit before `common.agent_tools.search` renamed `redis=` to `valkey=`. A consumer that pinned
abe104e with `==0.1.0` and moved its commit pin to a later 0.1.0 commit got
`TypeError: search() got an unexpected keyword argument 'redis'` with no version change.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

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
    assert "uv run python scripts/bump-preview.py" in justfile


# --- what the gate sees beyond names and parameters ---------------------------------------------


def _describe(value: Any) -> dict[str, Any]:
    return check.describe(value)


def _common[T: type](cls: T) -> T:
    """Present a class defined in a test as one of `common`'s own: its members count and its name is flat."""
    cls.__module__ = "common.scratch"
    cls.__qualname__ = cls.__name__
    return cls


def test_a_function_that_turns_async_breaks_its_callers() -> None:
    def get_url() -> str:
        return "x"

    async def get_url_async() -> str:
        return "x"

    assert check.entry_breaks("common.get_url", _describe(get_url), _describe(get_url_async)) == [
        "common.get_url changed from sync to coroutine: callers that await or iterate it break"
    ]


def test_a_method_that_turns_async_breaks_its_callers() -> None:
    @_common
    class Before:
        def run(self) -> None: ...

    @_common
    class After:
        async def run(self) -> None: ...

    problems = check.entry_breaks("common.Thing", _describe(Before), _describe(After))

    assert problems == ["common.Thing.run changed from sync to coroutine: callers that await or iterate it break"]


def test_a_dropped_base_class_breaks_the_code_that_catches_it() -> None:
    @_common
    class Outage(Exception): ...

    @_common
    class Open(Outage): ...

    @_common
    class OpenNow(Exception):
        """Same name in a scratch module, no longer an Outage."""

    OpenNow.__qualname__ = "Open"

    assert check.entry_breaks("common.Open", _describe(Open), _describe(OpenNow)) == ["common.Open no longer derives from Outage"]


def test_a_changed_constant_breaks() -> None:
    assert check.entry_breaks("common.LIMIT", _describe(500), _describe(5)) == ["common.LIMIT changed value from 500 to 5"]
    assert check.entry_breaks("common.LIMIT", _describe(500), _describe(500)) == []


def test_a_changed_enum_value_breaks() -> None:
    @_common
    class Before(StrEnum):
        ACK = "ack"

    @_common
    class After(StrEnum):
        ACK = "acknowledge"

    assert check.entry_breaks("common.Settlement", _describe(Before), _describe(After)) == [
        "common.Settlement.ACK changed value from 'ack' to 'acknowledge'"
    ]


def test_a_new_method_on_an_exported_protocol_breaks_its_implementers() -> None:
    @_common
    class Before(Protocol):
        def seen(self) -> None: ...

    @_common
    class After(Protocol):
        def seen(self) -> None: ...
        def extra(self) -> None: ...

    problems = check.entry_breaks("common.Observer", _describe(Before), _describe(After))

    assert problems == ["common.Observer is a Protocol and gained the member 'extra', which its implementers lack"]


def test_a_new_method_on_an_ordinary_class_is_compatible() -> None:
    @_common
    class Before:
        def seen(self) -> None: ...

    @_common
    class After:
        def seen(self) -> None: ...
        def extra(self) -> None: ...

    assert check.entry_breaks("common.Thing", _describe(Before), _describe(After)) == []


def test_a_recording_from_before_these_fields_does_not_break_on_them() -> None:
    old = {"kind": "function", "signature": "()"}
    new = {"kind": "function", "signature": "()", "call": "coroutine"}

    assert check.entry_breaks("common.f", old, new) == []


def test_the_live_exception_hierarchy_and_constants_are_pinned(surface: dict[str, dict[str, Any]]) -> None:
    common = surface["common"]

    assert common["CircuitOpenError"]["bases"] == ["DatabaseUnavailableError", "Exception", "BaseException"]
    assert common["ConnectionEstablishmentError"]["bases"][-2:] == ["Exception", "BaseException"]
    assert common["DEFAULT_MAX_REQUEUES"]["value"] == "500"
    assert common["Settlement"]["members"]["ACK"]["value"] == "'ack'"


def test_the_services_private_config_helpers_are_recorded(surface: dict[str, dict[str, Any]]) -> None:
    recorded = surface["common.config"]

    assert set(recorded) == set(check.SERVICE_IMPORTS["common.config"] or ())
    assert recorded["_build_valkey_url"]["signature"] == "()"


def test_a_public_config_helper_is_exported_and_has_its_private_alias() -> None:
    import common
    from common import config

    for public, private in (
        ("get_amqp_url", "_build_amqp_url"),
        ("get_neo4j_uri", "_build_neo4j_uri"),
        ("get_postgres_hostport", "_build_postgres_connstr"),
        ("get_valkey_url", "_build_valkey_url"),
    ):
        assert public in common.__all__
        assert callable(getattr(config, private))
    assert {"get_secret", "resolve_postgres_pool_sizes"} <= set(common.__all__)


# --- the comparison with the last release -------------------------------------------------------


def _released(version: str, surface: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    return f"v{version}", {"schema_version": check.SCHEMA_VERSION, "version": version, "modules": surface}


def _without_a_keyword(surface: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    changed = json.loads(json.dumps(surface))
    changed["common.agent_tools"]["search"]["signature"] = "(query)"
    return changed


def test_a_deleted_recording_cannot_hide_a_break_from_the_release(surface: dict[str, dict[str, Any]]) -> None:
    release = _released("0.3.3", surface)
    broken = _without_a_keyword(surface)

    blocking, stale = check.evaluate(None, broken, "0.3.3", release)

    assert any("common.agent_tools.search" in problem and "against the release v0.3.3" in problem for problem in blocking)
    assert stale == ["docs/public-api.json is missing"]


def test_a_hand_edited_recording_cannot_hide_a_break_from_the_release(surface: dict[str, dict[str, Any]]) -> None:
    broken = _without_a_keyword(surface)
    edited = {"schema_version": check.SCHEMA_VERSION, "version": "0.3.3", "modules": broken}

    blocking, _ = check.evaluate(edited, broken, "0.3.3", _released("0.3.3", surface))

    assert blocking
    assert all("against the release v0.3.3" in problem for problem in blocking)


def test_the_bump_past_the_release_allows_the_break(surface: dict[str, dict[str, Any]]) -> None:
    broken = _without_a_keyword(surface)

    blocking, _ = check.evaluate(None, broken, "0.4.0", _released("0.3.3", surface))

    assert blocking == []


def test_write_refuses_while_the_recording_is_missing_but_the_release_has_one(
    monkeypatch: pytest.MonkeyPatch, surface: dict[str, dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "SNAPSHOT", ROOT / "docs/missing-public-api.json")
    monkeypatch.setattr(check, "release_snapshot", lambda: _released("0.3.3", surface))

    assert check.main(["--write"]) == 1

    assert "git checkout v0.3.3 -- " in capsys.readouterr().err
    assert not (ROOT / "docs/missing-public-api.json").exists()


def test_release_snapshot_reads_the_newest_reachable_tag(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
        subprocess.run(["git", *identity, *args], cwd=tmp_path, check=True, capture_output=True)  # noqa: S603, S607

    git("init", "-q")
    (tmp_path / "docs").mkdir()
    for version in ("0.9.0", "0.10.0"):
        (tmp_path / "docs/public-api.json").write_text(json.dumps({"version": version, "modules": {}}))
        git("add", ".")
        git("commit", "-q", "-m", version)
        git("tag", f"v{version}")

    assert check.release_snapshot(tmp_path) == ("v0.10.0", {"version": "0.10.0", "modules": {}})
    (tmp_path / "docs/public-api.json").unlink()
    git("rm", "-q", "--cached", "docs/public-api.json")
    git("commit", "-q", "-m", "drop")
    git("tag", "v0.11.0")
    assert check.release_snapshot(tmp_path) == ("v0.11.0", None)


def test_release_snapshot_without_a_tag_is_none(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)  # noqa: S607

    assert check.release_snapshot(tmp_path) is None


# --- special methods, removed names, service imports, moves --------------------------------------


def test_the_real_failure_classifier_is_recorded_with_its_call_method(surface: dict[str, dict[str, Any]]) -> None:
    entry = surface["common"]["FailureClassifier"]

    assert entry["protocol"] is True
    assert entry["members"]["__call__"] == {"kind": "method", "signature": "(self, error)", "call": "sync"}


def test_a_new_required_argument_on_the_classifier_call_breaks_its_implementers(surface: dict[str, dict[str, Any]]) -> None:
    changed = json.loads(json.dumps(surface["common"]["FailureClassifier"]))
    changed["members"]["__call__"]["signature"] = "(self, error, attempt)"

    problems = check.entry_breaks("common.FailureClassifier", surface["common"]["FailureClassifier"], changed)

    assert problems == ["common.FailureClassifier.__call__: parameter 'attempt' is now required"]


def test_a_context_manager_method_that_turns_async_breaks_a_plain_class() -> None:
    @_common
    class Before:
        def __enter__(self) -> Before:
            return self

        def __exit__(self, *exc: object) -> None: ...

    @_common
    class After:
        async def __enter__(self) -> After:
            return self

        def __exit__(self, *exc: object) -> None: ...

    assert check.entry_breaks("common.Guard", _describe(Before), _describe(After)) == [
        "common.Guard.__enter__ changed from sync to coroutine: callers that await or iterate it break"
    ]


def test_a_new_dunder_on_a_protocol_only_counts_once_the_recording_lists_special_methods() -> None:
    @_common
    class Before(Protocol):
        def seen(self) -> None: ...

    @_common
    class After(Protocol):
        def seen(self) -> None: ...
        def __call__(self) -> None: ...

    new = _describe(After)
    old_recording = {key: value for key, value in _describe(Before).items() if key != "special_methods"}

    assert check.entry_breaks("common.P", old_recording, new) == []
    assert check.entry_breaks("common.P", _describe(Before), new) == [
        "common.P is a Protocol and gained the member '__call__', which its implementers lack"
    ]


def test_a_removed_service_import_is_reported_not_a_traceback(monkeypatch: pytest.MonkeyPatch, surface: dict[str, dict[str, Any]]) -> None:
    names = (*surface["common.config"], "_renamed_away")
    monkeypatch.setattr(check, "SERVICE_IMPORTS", {**check.SERVICE_IMPORTS, "common.config": names})
    recorded = {**surface, "common.config": {**surface["common.config"], "_renamed_away": {"kind": "function", "signature": "()", "call": "sync"}}}

    current = check.current_surface()

    assert "_renamed_away" not in current["common.config"]
    assert "common.config._renamed_away was removed" in check.breaking_changes(recorded, current)


def test_a_removed_exported_name_is_reported_not_a_traceback(monkeypatch: pytest.MonkeyPatch, surface: dict[str, dict[str, Any]]) -> None:
    import common

    monkeypatch.setattr(common, "__all__", [*common.__all__, "NoSuchName"])
    recorded = {**surface, "common": {**surface["common"], "NoSuchName": {"kind": "function", "signature": "()", "call": "sync"}}}

    current = check.current_surface()

    assert "NoSuchName" not in current["common"]
    assert "common.NoSuchName was removed" in check.breaking_changes(recorded, current)


def test_a_removed_name_fails_the_write_without_a_recording(
    monkeypatch: pytest.MonkeyPatch, surface: dict[str, dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    released = _released(
        "0.3.3", {**surface, "common.config": {**surface["common.config"], "_gone": {"kind": "function", "signature": "()", "call": "sync"}}}
    )
    monkeypatch.setattr(check, "SNAPSHOT", ROOT / "docs/missing-public-api.json")
    monkeypatch.setattr(check, "release_snapshot", lambda: released)
    monkeypatch.setattr(check, "current_version", lambda: "0.3.3")

    assert check.main([]) == 1

    assert "common.config._gone was removed (against the release v0.3.3)" in capsys.readouterr().err


def test_the_names_services_import_by_module_path_are_recorded(surface: dict[str, dict[str, Any]]) -> None:
    expected = {
        "common.agent_tools.discovery": {"validate_media_filter"},
        "common.batch": {"DEFAULT_MAX_WRITE_S", "WRITE_CANCEL_GRACE_S"},
        "common.config": {"_coerce_port", "_is_truthy", "valkey_tls_query"},
        "common.credit_roles": {"ALL_CATEGORIES", "ROLE_CATEGORIES", "categorize_role"},
        "common.delivery": {"requeues_spent"},
        "common.health_server": {"HealthHandler"},
        "common.postgres_resilient": {"is_permanent_operational_error"},
        "common.query_debug": {"log_explain_result", "log_profile_result"},
        "common.runtime_metrics": {"SECONDS_DURATION_BUCKETS", "record_db_operation", "register_pool"},
        "common.telemetry": {"provider_generation", "tracer_provider"},
    }
    for module, names in expected.items():
        assert names <= set(surface[module]), module
    assert "TYPE_CHECKING" not in surface["common.runtime_metrics"]
    assert not {"validate_media_filter", "HealthHandler"} & set(surface["common"])


def test_a_tuple_of_constants_is_recorded_in_order_and_a_change_breaks(surface: dict[str, dict[str, Any]]) -> None:
    buckets = surface["common.runtime_metrics"]["SECONDS_DURATION_BUCKETS"]

    assert buckets["value"].startswith("(0.0001, 0.00025,")
    assert check.entry_breaks("b", buckets, _describe((0.0001, 0.5))) == ["b changed value from " + buckets["value"] + " to (0.0001, 0.5)"]
    assert check.plain_repr((1,)) == "(1,)"
    assert check.plain_repr((1, object())) is None


def test_a_frozenset_is_recorded_in_a_stable_order() -> None:
    assert check.plain_repr(frozenset({"b", "a", "c"})) == check.plain_repr(frozenset({"c", "a", "b"})) == "frozenset({'a', 'b', 'c'})"
    assert check.plain_repr({"a": 1}) is None


def test_a_name_that_moved_breaks_unless_the_old_path_still_reaches_it() -> None:
    old = {"common": {"medium_label": {"kind": "function", "signature": "(x)", "home": "common.media"}}}
    new = {"common": {"medium_label": {"kind": "function", "signature": "(x)", "home": "common.taxonomy"}}}

    gone = check.breaking_changes(old, new, lambda *_: False)
    kept = check.breaking_changes(old, new, lambda *_: True)

    assert gone == ["common.medium_label moved from common.media to common.taxonomy, and the old path no longer reaches it"]
    assert kept == []


def test_same_object_tells_a_re_export_from_a_move() -> None:
    assert check.same_object("common.config", "common.config", "get_secret") is True
    assert check.same_object("common.config", "common.batch", "get_secret") is False
    assert check.same_object("common.no_such_module", "common.config", "get_secret") is False


def test_every_exported_name_records_its_home_module(surface: dict[str, dict[str, Any]]) -> None:
    assert surface["common"]["medium_label"]["home"] == "common.media"
    assert surface["common"]["FailureClassifier"]["home"] == "common.delivery"
    assert surface["common.agent_tools"]["validate_media_filter"]["home"] == "common.agent_tools.discovery"


def test_the_surface_still_clears_the_recording_of_the_last_release(surface: dict[str, dict[str, Any]]) -> None:
    """v0.3.3's recording lacks the call style, bases, homes and special methods: absent fields are not breaks."""
    release = check.release_snapshot()
    if release is None or release[0] != "v0.3.3" or release[1] is None:
        pytest.skip("the v0.3.3 tag is not reachable here")

    assert check.breaking_changes(release[1]["modules"], surface) == []
