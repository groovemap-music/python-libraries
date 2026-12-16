set shell := ["bash", "-euo", "pipefail", "-c"]

# List the available recipes.
default:
    @just --list

# Check the fleet uv, fetch the hygiene script and sync the locked workspace.
setup: fleet-uv-check
    just hygiene --fetch
    uv sync --all-packages --all-extras --dev --frozen

# CI's required publication-hygiene step, at the revision this repository pins reusable-ci.yml to.
hygiene *args:
    #!/usr/bin/env bash
    set -euo pipefail
    set -- {{args}}
    pin="$(cat .github/workflows/*.yml | sed -nE 's#^[[:space:]]*(-[[:space:]]+)?uses:[[:space:]]*groovemap-music/automation/\.github/workflows/reusable-ci\.yml@([^[:space:]]+).*#\2#p' | sort -u)"
    if [[ ! "$pin" =~ ^[0-9a-f]{40}$ ]]; then
      echo "ERROR .github/workflows/*.yml must pin reusable-ci.yml to exactly one full commit SHA" >&2
      exit 2
    fi
    cache="$(git rev-parse --git-common-dir)/publication-hygiene"
    script="$cache/$pin.py"
    if [[ "${1:-}" == --fetch ]]; then
      if [[ ! -s "$script" ]]; then
        mkdir -p "$cache"
        work="$(mktemp -d "$cache/fetch.XXXXXX")"
        trap 'rm -rf "$work"' EXIT
        git init --quiet --bare "$work/source"
        git --git-dir="$work/source" fetch --quiet --depth=1 --no-tags https://github.com/groovemap-music/automation.git "$pin"
        git --git-dir="$work/source" show "$pin:scripts/publication-hygiene.py" > "$work/script.py"
        mv "$work/script.py" "$script"
      fi
      exit 0
    fi
    if [[ ! -s "$script" ]]; then
      echo "ERROR publication hygiene for $pin is not fetched; run: just hygiene --fetch" >&2
      exit 2
    fi
    exec python3 -I -B "$script" "$@"

# Run every local validation surface, as CI does.
check: setup format-check lint typecheck test public-api-check automation-check consumer-matrix-check publication-readiness-check media-taxonomy-check identity-vocabulary-check event-vocabulary-check identifier-vocabulary-check company-role-vocabulary-check build distribution-check install-check license-check secret-scan bump-preview && (hygiene "--base" "origin/main")

# Format and auto-fix the code with ruff.
format:
    uv run ruff format .
    uv run ruff check --fix .

# Fail if ruff would reformat any file.
format-check:
    uv run ruff format --check .

# Fail on ruff lint findings.
lint:
    uv run ruff check .

# Type-check the runtime and agent-tools packages with mypy.
typecheck:
    uv run mypy
    uv run mypy --config-file agent-tools/pyproject.toml

# Run unit tests; total and per-file coverage must meet `fail_under`.
test:
    uv run pytest -m "not integration" --cov=common --cov-report=term-missing --cov-report=xml
    uv run python scripts/check-per-file-coverage.py

# Alias of `test`, the name CI calls.
coverage: test

# Run integration tests; fail if a file had all its tests skipped.
test-integration:
    uv run pytest -m integration --junitxml=.pytest_cache/integration-junit.xml
    uv run python scripts/check-integration-ran.py .pytest_cache/integration-junit.xml

# Build all workspace distributions into dist/.
build:
    uv build --all-packages --out-dir dist --clear

# Verify both built distributions have accurate legal and source metadata.
distribution-check: build
    uv run python scripts/check-distributions.py

# Install the built wheels into a clean venv and import both packages.
install-check: build
    bash scripts/install-check.sh

# Fail on disallowed dependency licenses.
license-check:
    uv run python scripts/check-licenses.py
    uv run pip-licenses --fail-on "GPL-2.0-only;GPL-3.0-only;AGPL-3.0-only"

# Scan git history and the working tree for secrets with gitleaks.
secret-scan:
    gitleaks git --redact --no-banner
    gitleaks dir . --redact --no-banner

# Lint the workflows with actionlint and check the automation callers.
automation-check:
    actionlint .github/workflows/*.yml
    uv run python scripts/check-automation.py
    python3 -I scripts/check-release-permissions.py

# Fail unless uv is the .mise.toml pin and every uv.lock has its lock revision.
fleet-uv-check:
    python3 -I scripts/check-fleet-uv.py

# Fail on an unbumped breaking API change or a stale public-api.json.
public-api-check:
    uv run python scripts/check-public-api.py

# Re-record docs/public-api.json after a compatible API change.
public-api-record:
    uv run python scripts/check-public-api.py --write

# Validate the recorded consumer compatibility matrix in docs/.
consumer-matrix-check:
    uv run python scripts/verify-consumer-compatibility.py

# Check the local publication candidate without writing evidence.
publication-readiness-check:
    uv run python scripts/attest-publication-readiness.py --check

# Fail if the vendored media taxonomy drifts from source.json.
media-taxonomy-check:
    uv run python scripts/check-media-taxonomy.py

# Fail if the vendored identity vocabulary drifts from source.json.
identity-vocabulary-check:
    uv run python scripts/check-identity-vocabulary.py

# Fail if the vendored event vocabulary drifts from source.json.
event-vocabulary-check:
    uv run python scripts/check-event-vocabulary.py

# Fail if the vendored identifier vocabulary drifts from source.json.
identifier-vocabulary-check:
    uv run python scripts/check-identifier-vocabulary.py

# Fail if the vendored company-role vocabulary drifts from source.json.
company-role-vocabulary-check:
    uv run python scripts/check-company-role-vocabulary.py

# Audit locked dependencies for known vulnerabilities with pip-audit.
audit:
    uv run pip-audit

# Preview the next version and changelog; fail on an unbumped breaking commit.
bump-preview:
    uv run python scripts/bump-preview.py
    uv run python scripts/check-breaking-change-bump.py

# Bump version metadata and changelog locally; never commit, tag or push.
bump:
    # Commitizen's uv provider relocks with the uv on PATH, and a different uv rewrites the lock revision.
    python3 -I scripts/check-fleet-uv.py
    uv run python scripts/bump_keeping_release_notes.py
    uv lock
    uv run python scripts/check-public-api.py --write
    python3 -I scripts/check-fleet-uv.py

# Run the full check, then write checksums, SBOM and provenance to dist/.
release-dry-run: check
    bash scripts/release-dry-run.sh

# Write commit-bound publication evidence once all validation passes.
publication-readiness: audit release-dry-run
    uv run python scripts/attest-publication-readiness.py --output dist/publication-readiness.json
