"""Validate immutable, actor-independent GitHub automation callers."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CI_AUTOMATION_REVISION = "8e00573c94eac5e4f9a5cad6b989b51f6572fde5"
RELEASE_AUTOMATION_REVISION = "8e00573c94eac5e4f9a5cad6b989b51f6572fde5"


def require_markers(text: str, markers: set[str], subject: str) -> None:
    """Require every declared automation contract marker."""
    missing = sorted(marker for marker in markers if marker not in text)
    assert not missing, f"{subject} is missing required markers: {', '.join(missing)}"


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
            f"groovemap-music/automation/.github/workflows/reusable-ci.yml@{CI_AUTOMATION_REVISION}",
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
    lowered = workflow.lower()
    for forbidden in ("github.actor", "dependabot[bot]", "pull_request_target", "secrets: inherit", "if:"):
        assert forbidden not in lowered, f"CI must not contain an actor-specific or reduced path: {forbidden}"
    jobs = workflow.split("jobs:\n", 1)[1]
    job_count = sum(line.startswith("  ") and not line.startswith("    ") and line.rstrip().endswith(":") for line in jobs.splitlines())
    assert job_count == 1, "ordinary and Dependabot pull requests must share one required job graph"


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
            f"groovemap-music/automation/.github/workflows/reusable-release.yml@{RELEASE_AUTOMATION_REVISION}",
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
