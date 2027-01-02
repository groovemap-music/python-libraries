"""Validate immutable, actor-independent GitHub automation callers."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PIN = r"@[0-9a-f]{40} # v[0-9]+\.[0-9]+\.[0-9]+"


def require_markers(text: str, markers: set[str], subject: str) -> None:
    """Require every declared automation contract marker."""
    missing = sorted(marker for marker in markers if marker not in text)
    assert not missing, f"{subject} is missing required markers: {', '.join(missing)}"


def require_pin(workflow: str, reusable: str, subject: str) -> None:
    """Require the reusable call to pin a full SHA with its release comment; the SHA itself may move."""
    pattern = rf"^    uses: groovemap-music/automation/\.github/workflows/{re.escape(reusable)}{PIN}$"
    assert re.search(pattern, workflow, flags=re.MULTILINE), f"{subject} must pin {reusable} as '@<40 lowercase hex> # vX.Y.Z'"


def validate_ci() -> None:
    """Require one complete CI caller for every supported trigger and actor."""
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    require_markers(
        workflow,
        {
            "pull_request:",
            "branches: [main]",
            "schedule:",
            "workflow_dispatch:",
            "language: python",
            "setup-command: |",
            "just setup",
            "--name python-libraries-rabbitmq",
            "--publish 5672:5672",
            "--publish 15672:15672",
            "RABBITMQ_DEFAULT_USER=groovemap",
            "RABBITMQ_DEFAULT_PASS=groovemap",
            "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=-rabbitmq_management disable_management_stats false",
            "rabbitmq:4-management@sha256:ffd1b50c522ad20172ffd6716a2f41db375c7269560c8f3fb9a694e210ef0852",
            "rabbitmq-diagnostics -q ping",
            "--name python-libraries-postgres",
            "postgres:19-alpine@sha256:cac45fb483caee3668946088a1c0532db89d5285c28dbfeac889b4068296e06f",
            "--name python-libraries-neo4j",
            "neo4j:2026.11.0-community@sha256:c105b85158dc45022ad53f976d59feb00502d128292f1b75fe61aaa13b4847a2",
            'echo "NEO4J_URI=bolt://127.0.0.1:7687"',
            'echo "NEO4J_CONTAINER=python-libraries-neo4j"',
            'echo "RABBITMQ_HOST=127.0.0.1"',
            'echo "RABBITMQ_USERNAME=groovemap"',
            'echo "RABBITMQ_PASSWORD=groovemap"',
            'echo "POSTGRES_HOST=127.0.0.1"',
            "check-command: just check",
            "coverage-command: just coverage",
            "audit-command: just audit",
            "license-command: just license-check",
            "secret-scan-command: just secret-scan",
            "package-command: just build",
            "install-command: just install-check",
            "integration-command: just test-integration",
            "coverage-files: coverage.xml",
            "upload-codecov: true",
            "CODECOV_TOKEN: ${{ secrets.CODECOV_TOKEN }}",
        },
        "CI workflow",
    )
    require_pin(workflow, "reusable-ci.yml", "CI workflow")
    lowered = workflow.lower()
    for forbidden in ("github.actor", "dependabot[bot]", "pull_request_target", "secrets: inherit", "if:"):
        assert forbidden not in lowered, f"CI must not contain an actor-specific or reduced path: {forbidden}"
    jobs = workflow.split("jobs:\n", 1)[1]
    job_names = [
        line.strip()[:-1] for line in jobs.splitlines() if line.startswith("  ") and not line.startswith("    ") and line.rstrip().endswith(":")
    ]
    assert job_names == ["automation-pin", "required", "python-3-15"], (
        "ordinary and Dependabot pull requests must share one job graph: the pin check, the reusable CI and the Python 3.15 lane"
    )
    require_markers(
        workflow,
        {
            "name: Automation pin",
            "runs-on: ubuntu-24.04",
            "persist-credentials: false",
            "run: python3 -I scripts/verify-automation-pin.py --verify",
        },
        "Automation pin job",
    )
    lane_job = jobs.split("  python-3-15:\n", 1)[1]
    assert "secrets" not in lane_job and "--python 3.15" in lane_job, "the Python 3.15 lane runs the locked workspace on 3.15 and needs no secrets"
    assert "permissions:\n      contents: read\n" in lane_job, "the Python 3.15 lane must have contents: read only"
    pin_job = jobs.split("  required:\n", 1)[0]
    assert "permissions:\n      contents: read\n" in pin_job, "the Automation pin job must have contents: read only"
    assert "secrets" not in pin_job and "check-command" not in pin_job and "setup-command" not in pin_job
    assert len(re.findall(r"^      - uses:", pin_job, flags=re.MULTILINE)) == 1, "the Automation pin job's only action is actions/checkout"
    assert re.search(r"^      - uses: actions/checkout@[0-9a-f]{40} # v[0-9.]+$", pin_job, flags=re.MULTILINE)


def validate_release() -> None:
    """Require a tag-only, attested package release caller."""
    workflow = (ROOT / ".github/workflows/release.yml").read_text()
    require_markers(
        workflow,
        {
            'tags: ["v*"]',
            "attestations: write",
            "contents: read",
            "id-token: write",
            "packages: write",
            "repository-name: python-libraries",
            "setup-command: just setup",
            "check-command: just check",
            "release-command: just release-dry-run",
            "dist/*.whl",
            "dist/*.tar.gz",
            "dist/provenance.json",
        },
        "release workflow",
    )
    require_pin(workflow, "reusable-release.yml", "release workflow")
    assert "workflow_dispatch:" not in workflow
    assert "branches:" not in workflow


def validate_dependabot() -> None:
    """Require updates for workflow pins and both locked Python packages."""
    config = (ROOT / ".github/dependabot.yml").read_text()
    require_markers(
        config,
        {
            "package-ecosystem: github-actions",
            "labels: [dependencies, github-actions]",
            "package-ecosystem: uv",
            "directories: [/, /agent-tools]",
            "labels: [dependencies, python]",
            "interval: weekly",
        },
        "Dependabot configuration",
    )


def validate_repository() -> None:
    """Validate automation surfaces and reject retired bot workflows."""
    validate_ci()
    validate_release()
    validate_dependabot()
    workflow_names = {path.name.lower() for path in (ROOT / ".github/workflows").iterdir() if path.is_file()}
    assert not any("renovate" in name or "claude" in name for name in workflow_names)


if __name__ == "__main__":
    validate_repository()
