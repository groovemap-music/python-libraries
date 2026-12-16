# GrooveMap Python libraries

MIT-licensed Python libraries shared by GrooveMap services. This repository is for engineers who
build or maintain a GrooveMap service, and for contributors to the libraries themselves. It owns
two independently buildable distributions with one synchronized version:

| Distribution | Import surface | Responsibility |
| --- | --- | --- |
| `groovemap-runtime` | `common` | Health server, logging, telemetry; normalization; retries and delivery; database and broker resilience; media, identity, event, and identifier helpers |
| `groovemap-agent-tools` | `common.agent_tools` | Framework-neutral catalog query tools used by the API and MCP server |

The runtime's base install is dependency-light. An extra is an optional dependency group, such
as `groovemap-runtime[postgres]`. Consumers select the `metrics`, `neo4j`, `otel`, `otel-http`,
`postgres`, or `rabbitmq` extra they need. `all` is intended for development and validation.
Service-specific behavior, OAuth, deployment policy, credentials, and extraction state remain
the responsibility of each consuming application.

```mermaid
flowchart LR
    Service[GrooveMap service] --> Runtime[groovemap-runtime]
    API[catalog-api or mcp-server] --> Tools[groovemap-agent-tools]
    Tools --> Runtime
    Runtime -. optional extra .-> Backend[Metrics / Neo4j / OpenTelemetry / PostgreSQL / RabbitMQ]
```

The supported interpreter line is Python 3.14, pinned to Python 3.14.7 in CI. Neither
distribution installs a console command. See the local package contracts for the complete
[runtime API](docs/runtime.md), [agent-tools API](docs/agent-tools.md), and
[compatibility and release policy](docs/compatibility-and-releases.md).

## Use the libraries in a service

Nothing is published to a package registry yet. Consumers depend on an immutable commit of this
repository, plus the exact version, in their `pyproject.toml`:

```toml
[project]
dependencies = [
    "groovemap-agent-tools==<version>",
    "groovemap-runtime[otel,postgres]==<version>",
]

[tool.uv.sources]
groovemap-runtime = { git = "https://github.com/groovemap-music/python-libraries.git", rev = "<commit-sha>" }
groovemap-agent-tools = { git = "https://github.com/groovemap-music/python-libraries.git", subdirectory = "agent-tools", rev = "<commit-sha>" }
```

Replace `<version>` with the version in this repository's `pyproject.toml` and `<commit-sha>`
with the full commit hash to pin. uv installs the version the pinned commit declares and does not
enforce `==<version>` against a git source, so when you move `<commit-sha>`, set `<version>` to the
version at that commit and read the `uv.lock` version change: a new minor version on 0.x means the
public API broke (see the [release policy](docs/compatibility-and-releases.md#breaking-changes-carry-their-version-bump)).
Run `uv lock` to record the resolved commit, then import from `common`:

```python
from common import setup_logging

setup_logging("my-service")
```

Runnable examples for `run_delivery`, `AsyncBatchEngine`, `WriteAdmission`, `AsyncPostgreSQLPool`
and `HealthServer` are in [the runtime contract](docs/runtime.md#examples), and one for
`groovemap-agent-tools` is in [its contract](docs/agent-tools.md#example). The test suite runs them.

Keep both `[tool.uv.sources]` entries. `groovemap-runtime` and `groovemap-agent-tools` are not
registered on PyPI or any other index, so the git source is the only place these names resolve.
If a manifest loses an entry, or `pip` installs the pins without uv, the resolver looks the name
up on PyPI: it fails today, and it would install whatever a stranger uploads under that name once
one exists. Do not remove the sources, and do not add an index that serves these names, until
the release owner publishes them under an approved release.

No credentials are needed. Read [the compatibility policy](docs/compatibility-and-releases.md)
before raising a pin.

## Valkey connection settings

`common.get_valkey_url()` (alias `_build_valkey_url()`) reads `VALKEY_HOST`
(default `localhost`), `VALKEY_PORT` (default `6379`), `VALKEY_PASSWORD`,
`VALKEY_PASSWORD_FILE` and `VALKEY_DB` (default `0`, range `0..255`). It returns
`valkey://` URLs, quotes passwords, and omits the authentication segment when no password is
set. A nonempty password file path wins over the plain password; an unreadable file raises
an error.

TLS is off by default. `VALKEY_TLS=true` makes the URL `valkeys://` with `ssl_cert_reqs=required`
and `ssl_check_hostname=true` query parameters, which valkey-py's `from_url` honors, so
`from_url(get_valkey_url())` callers need no code change. `VALKEY_TLS_CA_FILE` adds a private CA
(unset trusts the system CAs), `VALKEY_TLS_CERT_FILE` and `VALKEY_TLS_KEY_FILE` supply a client
certificate (set both or neither), and `VALKEY_TLS_VERIFY_HOSTNAME=false` is the only way to turn
hostname checking off. Both flags accept only true/false tokens (typos raise). Configured files must exist or `ValueError` is raised.

`VALKEY_KEY_PREFIX` (default `groovemap:`; empty disables) namespaces keys on a shared
instance. Build keys with `common.valkey_key(*parts)` and SCAN/KEYS globs with
`common.valkey_pattern(pattern)`. See [the runtime contract](docs/runtime.md) for the
default-prefix decision and the rollout note for existing deployments.

Only `VALKEY_*` variables are read.

## Development

Install [mise](https://mise.jdx.dev/) and run:

```bash
mise install
just setup
just check
```

The supported recipe surface is grouped by purpose below. `just coverage` is the CI-facing alias
for the same test-and-coverage capability as `just test`; it does not maintain a second command
body.

| Purpose | Recipes |
| --- | --- |
| Discover and provision | `just` / `just default` lists recipes; `just setup` installs the locked workspace and all supported extras, and fetches the pinned publication-hygiene script |
| Repair and local feedback | `just format` applies formatting and safe lint fixes; `just test-integration` runs the live RabbitMQ, PostgreSQL and Neo4j integration tests and fails when a file ran none |
| Complete pre-merge gate | `just check` runs `setup`, then composes `format-check`, `lint`, `typecheck`, `test`, `public-api-check`, `automation-check`, `consumer-matrix-check`, `publication-readiness-check`, `media-taxonomy-check`, `identity-vocabulary-check`, `event-vocabulary-check`, `identifier-vocabulary-check`, `company-role-vocabulary-check`, `build`, `distribution-check`, `install-check`, `license-check`, `secret-scan`, `bump-preview`, and `hygiene --base origin/main` |
| CI capability aliases | `just coverage` delegates to `test`; the other individual check dependencies are supported for focused CI or developer diagnosis |
| Network and release rehearsal | `just audit` queries vulnerability data; `just release-dry-run` adds checksums, an SBOM, notices, and provenance after `check`; `just publication-readiness` adds `audit` and the final attestation |
| Version and API maintenance | `just bump` updates local version metadata, changelog, lock data, and the recorded public API (`docs/public-api.json`) only; `just public-api-record` re-records the public API after a compatible change. A change that breaks a public name runs `just bump` in the same change ([policy](docs/compatibility-and-releases.md#breaking-changes-carry-their-version-bump)) |

`hygiene` is a repository extension: the recipe from automation's
[Run publication hygiene locally](https://github.com/groovemap-music/automation/blob/main/docs/interfaces.md#run-publication-hygiene-locally),
copied unchanged. It runs the publication-hygiene script that CI runs, fetched at the commit
`.github/workflows/ci.yml` pins `reusable-ci.yml` to. `just setup` fetches it (`just hygiene --fetch`)
into the Git directory; `just check` runs it offline over the worktree and every commit not on
`origin/main`. After a pin change, run `just setup` again; until then the recipe exits 2.

Network access and publishing stay outside `just check`. `audit` needs current vulnerability
data, while `bump`, `release-dry-run`, and `publication-readiness` remain local-only; none publishes,
tags, pushes, or changes repository visibility.

The default `just test` and `just check` paths exclude tests marked `integration` and never
contact a service. `just test-integration` runs the six files below. Each one skips itself while
its service variables are unset, and the recipe then **fails**: it reads the run's JUnit report
and exits non-zero when any of these files ran no test, so a run that skipped everything can no
longer pass.

| File | Needs | Skipped unless |
| --- | --- | --- |
| `tests/test_rabbitmq_integration.py` | RabbitMQ 4 with the management plugin | `RABBITMQ_HOST` |
| `tests/test_redelivery_integration.py` | RabbitMQ | `RABBITMQ_HOST` |
| `tests/test_batch_integration.py` | RabbitMQ and PostgreSQL; two of its tests stop the database container | `RABBITMQ_HOST` and `POSTGRES_HOST` (`POSTGRES_CONTAINER` for the two container tests) |
| `tests/test_postgres_pool_lifecycle.py` | PostgreSQL | `POSTGRES_HOST` |
| `tests/test_postgres_pool_probe_ttl.py` | PostgreSQL | `POSTGRES_HOST` |
| `tests/test_probe_outside_lock.py` | PostgreSQL for its pool tests; Neo4j for the driver tests (CI has no Neo4j, so those skip) | `POSTGRES_HOST`; `NEO4J_URI` (plus `NEO4J_CONTAINER` for the pause test) |

| Variable | Meaning | Default |
| --- | --- | --- |
| `RABBITMQ_HOST` | Broker host | unset |
| `RABBITMQ_USERNAME` | Broker user | `groovemap` |
| `RABBITMQ_PASSWORD` | Broker password | `groovemap` |
| `RABBITMQ_AMQP_PORT` | AMQP port | `5672` |
| `RABBITMQ_MGMT_PORT` | Management API port | `15672` |
| `POSTGRES_HOST` | PostgreSQL host | unset |
| `POSTGRES_PORT` | PostgreSQL port | `5432` |
| `POSTGRES_USER` | PostgreSQL user | `groovemap` in `test_batch_integration.py`, `u` in the others |
| `POSTGRES_PASSWORD` | PostgreSQL password | `groovemap` in `test_batch_integration.py`, `pw` in the others |
| `POSTGRES_DB` | PostgreSQL database | `groovemap` in `test_batch_integration.py`, `d` in the others |
| `POSTGRES_CONTAINER` | Name of the PostgreSQL container, which the tests stop and start with `docker` | unset |
| `NEO4J_URI` | Bolt URI of a Neo4j server | unset |
| `NEO4J_USER` | Neo4j user | `neo4j` |
| `NEO4J_PASSWORD` | Neo4j password | empty |
| `NEO4J_CONTAINER` | Name of the Neo4j container, which the tests pause with `docker` | unset |

The defaults for `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` differ between files, so
set all three. These are the two containers CI starts, with the same image pins:

```bash
docker run --detach --name python-libraries-rabbitmq --hostname python-libraries-rabbitmq \
  --user rabbitmq --publish 5672:5672 --publish 15672:15672 \
  --env RABBITMQ_DEFAULT_USER=groovemap --env RABBITMQ_DEFAULT_PASS=groovemap \
  --env "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=-rabbitmq_management disable_management_stats false" \
  rabbitmq:4-management@sha256:ffd1b50c522ad20172ffd6716a2f41db375c7269560c8f3fb9a694e210ef0852

docker run --detach --name python-libraries-postgres --publish 5432:5432 \
  --env POSTGRES_USER=groovemap --env POSTGRES_PASSWORD=groovemap --env POSTGRES_DB=groovemap \
  postgres:19-alpine@sha256:cac45fb483caee3668946088a1c0532db89d5285c28dbfeac889b4068296e06f
```

Wait until `docker exec python-libraries-rabbitmq rabbitmq-diagnostics -q ping` and
`docker exec python-libraries-postgres pg_isready --username groovemap --dbname groovemap` both
succeed, then run:

```bash
RABBITMQ_HOST=127.0.0.1 RABBITMQ_USERNAME=groovemap RABBITMQ_PASSWORD=groovemap \
POSTGRES_HOST=127.0.0.1 POSTGRES_USER=groovemap POSTGRES_PASSWORD=groovemap POSTGRES_DB=groovemap \
POSTGRES_CONTAINER=python-libraries-postgres \
just test-integration
```

That is the CI configuration: 34 tests pass and the six Neo4j driver tests in
`tests/test_probe_outside_lock.py` are skipped. To run those as well, start Neo4j and add
`NEO4J_URI=bolt://127.0.0.1:7687 NEO4J_PASSWORD=<password> NEO4J_CONTAINER=python-libraries-neo4j`:

```bash
docker run --detach --name python-libraries-neo4j --publish 7687:7687 \
  --env NEO4J_AUTH=neo4j/<password> \
  neo4j:2026-community@sha256:dbc377fb9cd8fe8dabc19d3041b197d5ca0ef8bae514cea175b8df265e5b7a76
```

All 40 tests then pass. Remove the containers afterwards with `docker rm -f -v <name>`.

CI provisions the RabbitMQ and PostgreSQL containers above, waits for both to be ready, and
passes `just test-integration` through the reusable workflow's integration command. That
command is part of the single `required` job, so a heartbeat-negotiation or reconnect failure
blocks both ordinary and Dependabot pull requests with no actor-specific reduced path.

Both distributions' wheels and source archives are written directly to `dist/`. To prove that
the wheels work independently, run `just install-check`, which creates isolated temporary
environments and imports both packages from their built wheels. `just release-dry-run` also
generates SHA-256 checksums, a CycloneDX SBOM, third-party notices, and commit-bound local
provenance without publishing, tagging, or pushing anything.

From a clean reviewed commit, `just publication-readiness` runs the complete validation, audit,
and release rehearsal and writes an ignored, deterministic attestation to `dist/`. The
[publication-readiness guide](docs/publication-readiness.md) lists the visibility, anonymous-fetch,
credential-removal, and package-release approvals that remain external to repository validation.

## Vendored design vocabularies

The `design` repository is the source of truth for five shared vocabularies. This repository
vendors them: it ships a verbatim, byte-for-byte copy as package data inside the
`groovemap-runtime` wheel, and never edits that copy. A `source.json` beside each copy records
the `design` commit and the SHA-256 digest of every vendored file. Where a vocabulary has
conformance fixtures, the fixtures at the same commit are vendored into `tests/fixtures/` with
their own `source.json`.

| Vocabulary | Governing ADR | Upstream directory in `design` | Vendored copy | Fixtures | Check script |
| --- | --- | --- | --- | --- | --- |
| Media taxonomy | [ADR 0007](https://github.com/groovemap-music/design/blob/main/docs/adr/0007-canonical-media-taxonomy.md) | `taxonomy/media/v1/` (`media-taxonomy.json`) | `src/common/media_taxonomy/` | `tests/fixtures/media/` (not digest-checked) | `scripts/check-media-taxonomy.py` |
| Identity vocabulary | [ADR 0009](https://github.com/groovemap-music/design/blob/main/docs/adr/0009-native-identity-and-provider-aliases.md) | `taxonomy/identity/v1/` (`identity-vocabulary.json`) | `src/common/identity_vocabulary/` | none | `scripts/check-identity-vocabulary.py` |
| Event vocabulary | [ADR 0010](https://github.com/groovemap-music/design/blob/main/docs/adr/0010-first-party-events-consent-and-deletion.md) | `taxonomy/events/v1/` (`event-types.json`, `event-envelope.schema.json`, `impression.schema.json`) | `src/common/event_vocabulary/` | `tests/fixtures/events/` | `scripts/check-event-vocabulary.py` |
| Identifier vocabulary | [ADR 0011](https://github.com/groovemap-music/design/blob/main/docs/adr/0011-catalog-identifiers-and-manufacturing-credits.md) | `taxonomy/identifiers/v1/` (`identifier-types.json`, `identifier-types.schema.json`, `identifier-block.schema.json`) | `src/common/identifier_vocabulary/` | `tests/fixtures/identifiers/` | `scripts/check-identifier-vocabulary.py` |
| Company-role vocabulary | ADR 0011 | `taxonomy/company-roles/v1/` (`company-roles.json`, `company-roles.schema.json`, `company-block.schema.json`) | `src/common/company_role_vocabulary/` | `tests/fixtures/company-roles/` | `scripts/check-company-role-vocabulary.py` |

`just check` runs every check script. Each recomputes the recorded digests and fails if one
differs or a file is missing. A failure means a vendored copy is stale.

To re-vendor after an upstream change:

1. Copy every changed file from the reviewed `design` commit.
2. Recompute each digest, for example
   `shasum -a 256 src/common/media_taxonomy/media-taxonomy.json`.
3. Update the `commit` and `sha256` fields in the matching `source.json`. The media taxonomy
   has one top-level `sha256`; the other vocabularies list a `sha256` per entry under `files`.
4. Run `just check`.

The media taxonomy is also vendored the same way into `discogs-ingestion` and
`musicbrainz-ingestion`. Keep all three in step with the same reviewed `design` commit.

## License and history

The current tree is licensed under the [MIT License](LICENSE). Its relevant source history was
preserved during repository extraction. Historical license revisions remain available in Git;
the source repository was not rewritten. The local [extraction record](docs/extraction.md)
contains the provenance details.

## Documentation

See the [documentation index](docs/README.md) for package contracts, compatibility, releases,
migration authentication, consumer compatibility evidence, and source-history provenance.
