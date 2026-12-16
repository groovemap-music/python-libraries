set shell := ["bash", "-euo", "pipefail", "-c"]

default:
    @just --list

setup:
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

# A clean checkout must provision the locked workspace before validation. In particular,
# mypy follows imports into every supported optional integration, so validation needs the
# same all-extras environment used by package and install checks.
check: setup format-check lint typecheck test public-api-check automation-check consumer-matrix-check publication-readiness-check media-taxonomy-check identity-vocabulary-check event-vocabulary-check identifier-vocabulary-check company-role-vocabulary-check build distribution-check install-check license-check secret-scan bump-preview && (hygiene "--base" "origin/main")

format:
    uv run ruff format .
    uv run ruff check --fix .

format-check:
    uv run ruff format --check .

lint:
    uv run ruff check .

typecheck:
    uv run mypy
    uv run mypy --config-file agent-tools/pyproject.toml

# The total must meet `fail_under`, and so must every measured file on its own.
test:
    uv run pytest -m "not integration" --cov=common --cov-report=term-missing --cov-report=xml
    uv run python scripts/check-per-file-coverage.py

# CI calls this capability name; keep one canonical unit-test and coverage command body.
coverage: test

# Fails when a file's integration tests were all skipped, which pytest alone reports as success.
test-integration:
    uv run pytest -m integration --junitxml=.pytest_cache/integration-junit.xml
    uv run python scripts/check-integration-ran.py .pytest_cache/integration-junit.xml

build:
    uv build --all-packages --out-dir dist --clear

distribution-check: build
    uv run python scripts/check-distributions.py

install-check: build
    bash scripts/install-check.sh

license-check:
    uv run python scripts/check-licenses.py
    uv run pip-licenses --fail-on "GPL-2.0-only;GPL-3.0-only;AGPL-3.0-only"

secret-scan:
    gitleaks git --redact --no-banner
    gitleaks dir . --redact --no-banner

automation-check:
    actionlint .github/workflows/*.yml
    uv run python scripts/check-automation.py

# Fails if a name in `common.__all__` or `common.agent_tools.__all__` breaks without the version bump
# a breaking change needs (minor on 0.x), or if docs/public-api.json is out of date.
public-api-check:
    uv run python scripts/check-public-api.py

# Re-record docs/public-api.json after a compatible API change. Refuses a breaking change
# the version has not been bumped for.
public-api-record:
    uv run python scripts/check-public-api.py --write

consumer-matrix-check:
    uv run python scripts/verify-consumer-compatibility.py

publication-readiness-check:
    uv run python scripts/attest-publication-readiness.py --check

# Fails if the vendored media taxonomy drifts from the digest recorded in source.json,
# or if either file is missing. See ADR 0007 in the design repository.
media-taxonomy-check:
    uv run python scripts/check-media-taxonomy.py

# Fails if the vendored identity vocabulary drifts from the digest recorded in
# source.json, or if the file is missing. See ADR 0009 in the design repository.
identity-vocabulary-check:
    uv run python scripts/check-identity-vocabulary.py

# Fails if the vendored event vocabulary, schemas, or conformance fixtures drift from
# the digests recorded in their source.json files, or if any file is missing. See
# ADR 0010 in the design repository.
event-vocabulary-check:
    uv run python scripts/check-event-vocabulary.py

# Fails if the vendored identifier vocabulary, schemas, or conformance fixtures drift from
# the digests recorded in their source.json files, or if any file is missing. See ADR 0011
# in the design repository.
identifier-vocabulary-check:
    uv run python scripts/check-identifier-vocabulary.py

# Fails if the vendored company-role vocabulary, schemas, or conformance fixtures drift
# from the digests recorded in their source.json files, or if any file is missing. See
# ADR 0011 in the design repository.
company-role-vocabulary-check:
    uv run python scripts/check-company-role-vocabulary.py

audit:
    uv run pip-audit

# Exits 3 (NO_COMMITS_FOUND) and 21 (NO_COMMITS_TO_BUMP) mean nothing since the release tag needs a bump,
# which is not a failure. Any other error, such as a missing tag for the current version, fails.
# It also fails when a commit since the last release tag is marked breaking (`!` or a
# `BREAKING CHANGE:` footer) and the version has not taken the bump that break needs.
bump-preview:
    uv run cz --no-raise 3,21 bump --dry-run --changelog --yes --check-consistency
    uv run python scripts/check-breaking-change-bump.py

# Update local version metadata and changelog only; do not commit, tag, push, or publish.
# The wrapper keeps a hand-written `## Unreleased` section as `### Release notes` under the new version.
bump:
    uv run python scripts/bump_keeping_release_notes.py
    uv lock
    uv run python scripts/check-public-api.py --write

release-dry-run: check
    bash scripts/release-dry-run.sh

# Produce ignored, commit-bound evidence only after every local validation surface passes.
# This never commits, tags, pushes, publishes, changes visibility, or removes credentials.
publication-readiness: audit release-dry-run
    uv run python scripts/attest-publication-readiness.py --output dist/publication-readiness.json
