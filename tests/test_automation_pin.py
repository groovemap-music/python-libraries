"""The automation pin verifier: shape, tag peeling and fail-closed parsing, all without a network."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
SHA = "8e00573c94eac5e4f9a5cad6b989b51f6572fde5"
TAG_OBJECT = "1127a8f8a7e9a9202bbe69aed94aa52ffb01795a"
OTHER = "0123456789abcdef0123456789abcdef01234567"
USES = f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0"


def _load() -> object:
    spec = importlib.util.spec_from_file_location("verify_automation_pin", ROOT / "scripts/verify-automation-pin.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pin = _load()
ANNOTATED = f"{TAG_OBJECT}\trefs/tags/v0.1.0\n{SHA}\trefs/tags/v0.1.0^{{}}\n"
LIGHTWEIGHT = f"{SHA}\trefs/tags/v0.1.0\n"


def test_annotated_tag_peels_to_the_pinned_commit() -> None:
    pin.check(SHA, "v0.1.0", ANNOTATED)


def test_lightweight_tag_is_its_own_commit() -> None:
    pin.check(SHA, "v0.1.0", LIGHTWEIGHT)


def test_the_tag_object_is_not_the_commit() -> None:
    with pytest.raises(pin.PinError, match="peels to"):
        pin.check(TAG_OBJECT, "v0.1.0", ANNOTATED)


def test_mismatched_sha_is_refused() -> None:
    with pytest.raises(pin.PinError, match="peels to"):
        pin.check(OTHER, "v0.1.0", ANNOTATED)


def test_missing_tag_is_refused() -> None:
    with pytest.raises(pin.PinError, match="not a tag"):
        pin.check(SHA, "v0.1.0", "")


@pytest.mark.parametrize(
    "output",
    [
        f"{SHA}\trefs/heads/v0.1.0\n",
        f"{SHA}\trefs/tags/v0.1.0\n{SHA}\trefs/tags/v0.1.0\n",
        f"{SHA}\trefs/tags/v0.1.0^{{}}\n",
        f"{SHA} refs/tags/v0.1.0\n",
        "garbage\n",
    ],
)
def test_unexpected_ls_remote_output_fails_closed(output: str) -> None:
    with pytest.raises(pin.PinError):
        pin.check(SHA, "v0.1.0", output)


def test_the_exact_pin_line_is_accepted() -> None:
    assert pin.problems("ci.yml", f"jobs:\n  required:\n{USES}\n") == []
    assert pin.pins(f"{USES}\n") == [("reusable-ci.yml", SHA, "v0.1.0")]


@pytest.mark.parametrize(
    "line",
    [
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA}",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} #v0.1.0",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA}  # v0.1.0",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0 ",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA.upper()} # v0.1.0",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA[:7]} # v0.1.0",
        "    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@main # v0.1.0",
        f"    uses: GrooveMap-Music/Automation/.github/workflows/reusable-ci.yml@{SHA}",
        f"    uses: 'groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0'",
        f'    "uses": groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0',
        f"    {{uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0}}",
        f"    uses: &pin groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0",
        f"    shared: &pin groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0",
        "    uses: *pin",
        "    uses: !!str groovemap-music/automation/.github/workflows/reusable-ci.yml",
        "    uses:",
        f"      groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0",
        "    # see groovemap-music/automation",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0 \\",
        "    uses : actions/checkout@main",
    ],
)
def test_anything_that_is_not_the_exact_pin_is_an_error(line: str) -> None:
    assert pin.problems("ci.yml", f"jobs:\n{line}\n")


@pytest.mark.parametrize(
    "text",
    [
        f"a: 1\r{USES}\n",
        f"a: 1\r\n{USES}\r\nb: \r2\r\n",
        f"a: 1\u2028{USES}\n",
        f"a: 1\x85{USES}\n",
        f"a: 1\x0b{USES}\n",
        f'jobs:\n  x: "\\u0075ses"\n{USES}\n',
        f"jobs:\n\t{USES.strip()}\n",
    ],
)
def test_escapes_breaks_and_tab_indentation_are_errors(text: str) -> None:
    assert pin.problems("ci.yml", text)


def test_crlf_files_are_read() -> None:
    assert pin.problems("ci.yml", f"jobs:\r\n{USES}\r\n") == []
    assert pin.pins(f"jobs:\r\n{USES}\r\n") == [("reusable-ci.yml", SHA, "v0.1.0")]


BLOCK = "jobs:\n  required:\n    with:\n      setup-command: |\n        docker run --user x \\\n          --name y\n"


def test_a_backslash_is_refused_everywhere_even_in_a_block_scalar() -> None:
    """No block-scalar inference: a backslash can fold or escape, so no workflow may carry one."""
    assert pin.problems("ci.yml", BLOCK)
    assert pin.problems("ci.yml", "jobs:\n  r:\n    c: |2\n      a \\\n")
    assert pin.problems("ci.yml", "a: [x,\n  y \\\n")


@pytest.mark.parametrize(
    "text",
    [
        'a: "x\n  k: |\n    \\u0075ses: y"\n',
        "a: 'x\n  k: |\n    z\\'\n",
        "? uses\n: ./x\n",
        "- ? uses\n  : ./x\n",
        "{? uses\n: ./x}\n",
        "# uses: nothing\n",
        "a:\tb\n",
        "{a: [x,\n  y],\n: uses}\n",
    ],
)
def test_constructs_that_could_fake_a_block_scalar_are_refused(text: str) -> None:
    assert pin.problems("ci.yml", text)


def test_a_uses_line_inside_a_block_is_still_checked() -> None:
    text = "steps:\n  - run: |\n      uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@main\n"
    assert pin.problems("ci.yml", text)


def test_collect_reads_every_workflow_and_fails_closed(tmp_path: Path) -> None:
    (tmp_path / "a.yml").write_text(f"jobs:\n  a:\n{USES}\n")
    (tmp_path / "b.yaml").write_text("jobs:\n  b:\n    uses: groovemap-music/automation/x\n")
    with pytest.raises(pin.PinError, match=r"b\.yaml:3"):
        pin.collect(tmp_path)
    (tmp_path / "b.yaml").write_bytes(b"\xff")
    with pytest.raises(pin.PinError, match="UTF-8"):
        pin.collect(tmp_path)
    (tmp_path / "b.yaml").unlink()
    assert pin.collect(tmp_path) == [("a.yml", "reusable-ci.yml", SHA, "v0.1.0")]


def test_a_directory_without_a_pin_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "a.yml").write_text("jobs: {}\n")
    with pytest.raises(pin.PinError, match="no groovemap-music/automation pin"):
        pin.collect(tmp_path)


def test_the_repository_workflows_are_clean_and_pinned_to_one_release() -> None:
    found = pin.collect(ROOT / ".github/workflows")
    assert {(workflow, tag) for _, workflow, _, tag in found} == {("reusable-ci.yml", "v0.1.0"), ("reusable-release.yml", "v0.1.0")}
    assert len({sha for _, _, sha, _ in found}) == 1


def test_scanner_agrees_with_a_real_yaml_parse_of_every_uses() -> None:
    """Every `uses:` a YAML parser sees is a line the scanner saw, so none is hidden from it."""

    def walk(node: object) -> list[str]:
        if isinstance(node, dict):
            return [v for k, value in node.items() for v in ([value] if k == "uses" else walk(value))]
        if isinstance(node, list):
            return [v for item in node for v in walk(item)]
        return []

    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        parsed = walk(yaml.safe_load(path.read_text(encoding="utf-8")))
        text = path.read_text(encoding="utf-8")
        for value in parsed:
            if "groovemap-music/automation" in value:
                assert value in {f"groovemap-music/automation/.github/workflows/{w}@{s}" for w, s, _ in pin.pins(text)}


def test_cli_prints_the_pinned_sha_offline() -> None:
    result = subprocess.run(  # noqa: S603
        ["python3", "-I", str(ROOT / "scripts/verify-automation-pin.py"), "reusable-ci.yml"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert len(result.stdout.strip()) == 40


def test_ci_has_a_caller_owned_automation_pin_job() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["automation-pin"]
    assert job["name"] == "Automation pin"
    assert job["runs-on"] == "ubuntu-24.04"
    assert job["permissions"] == {"contents": "read"}
    assert "secrets" not in job
    assert [step.get("uses", "").split("@")[0] for step in job["steps"] if "uses" in step] == ["actions/checkout"]
    assert job["steps"][0]["with"] == {"persist-credentials": False}
    assert job["steps"][1] == {"run": "python3 -I scripts/verify-automation-pin.py --verify"}
    assert "uses" in workflow["jobs"]["required"]


def test_codeowners_cover_the_workflows_and_the_verifier() -> None:
    owners = (ROOT / ".github/CODEOWNERS").read_text(encoding="utf-8").splitlines()
    assert "/.github/workflows/ @groovemap-music/maintainers" in owners
    assert "/scripts/verify-automation-pin.py @groovemap-music/maintainers" in owners
