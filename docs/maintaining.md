# Maintaining the libraries

Process notes for contributors and the release owner: the `just` recipe surface, the publication-hygiene
pin, the integration tests, and the release rehearsal. To use the libraries in a service, read the
[README](../README.md).

## Setup

Install [mise](https://mise.jdx.dev/) and run:

```bash
mise install
just setup
just check
```

## Recipes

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
| Version and API maintenance | `just bump` updates local version metadata, changelog, lock data, and the recorded public API (`docs/public-api.json`) only; `just public-api-record` re-records the public API after a compatible change. A change that breaks a public name runs `just bump` in the same change ([policy](compatibility-and-releases.md#breaking-changes-carry-their-version-bump)) |

## Publication hygiene

`hygiene` is a repository extension: the recipe from automation's
[Run publication hygiene locally](https://github.com/groovemap-music/automation/blob/main/docs/interfaces.md#run-publication-hygiene-locally),
copied, except that it reads and verifies the pin through the verifier above. It runs the publication-hygiene script that CI runs, fetched at the commit
`.github/workflows/ci.yml` pins `reusable-ci.yml` to. `just setup` fetches it (`just hygiene --fetch`)
into the Git directory; `just check` runs it offline over the worktree and every commit not on
`origin/main`. After a pin change, run `just setup` again; until then the recipe exits 2.

## Automation pin

Both workflows call `groovemap-music/automation` at one release, pinned as
`@<40 lowercase hex> # vX.Y.Z` (today `8e00573c94eac5e4f9a5cad6b989b51f6572fde5 # v0.1.0`). Dependabot
moves the SHA and the comment together; the repository checks validate the shape, not a fixed SHA.

`scripts/verify-automation-pin.py` guards the pin. Offline (`just automation-check`) it fails closed on
any line naming the automation that is not exactly that shape, and on anything that could hide a
reference: backslashes anywhere (so workflow scripts keep their commands on one line), bare carriage returns,
tab indentation, explicit `?`/`:` keys, and quoted, flow or anchored `uses:` syntax. With `--verify` it runs
`git ls-remote https://github.com/groovemap-music/automation.git refs/tags/vX.Y.Z refs/tags/vX.Y.Z^{}`
and requires the pinned SHA to be the commit the tag peels to (the `^{}` line for an annotated tag,
the direct line for a lightweight one; no output means the tag is missing). The SHA is never resolved
directly, because that would also resolve fork commits. `just hygiene --fetch` and
`scripts/check-release-permissions.py` verify the pin before they fetch any automation code, and
fetch exactly the verified SHA.

CI runs the same verifier in a caller-owned job, `Automation pin` in `.github/workflows/ci.yml`
(read-only `contents`, no secrets, `actions/checkout` with `persist-credentials: false`, the runner's
own `python3`). **Repository ruleset:** `Automation pin` must be a required status check. That is a
repository setting, so the operator makes it; nothing in this repository does. `.github/CODEOWNERS`
covers `.github/workflows/` and the verifier.

The first `just check` needs the network: `just setup` fetches the pinned publication-hygiene script from
the `groovemap-music/automation` repository on GitHub into `.git/publication-hygiene/`, `uv sync` downloads the
locked dependencies, and `check-release-permissions.py` caches the pinned reusable workflow in
`.git/release-permissions/`. Each is fetched again only when its pin or lock changes (the two `.git` caches are shared by every worktree of
the clone), and later runs work offline. Publishing stays outside `just check`. `audit` needs current
vulnerability data, while `bump`, `release-dry-run`, and `publication-readiness` remain local-only; none publishes,
tags, pushes, or changes repository visibility.

## Integration tests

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
| `tests/test_probe_outside_lock.py` | PostgreSQL for its pool tests; Neo4j for the driver tests | `POSTGRES_HOST`; `NEO4J_URI` and `NEO4J_PASSWORD` (plus `NEO4J_CONTAINER` for the pause test) |
| `tests/test_neo4j_integration.py` | Neo4j: connect, a retried transient error, a wrong password, a server that is down, a session after the server drops the connection, and close, for the sync and async drivers | `NEO4J_URI` and `NEO4J_PASSWORD` |

| Variable | Meaning | Default |
| --- | --- | --- |
| `RABBITMQ_HOST` | Broker host | unset |
| `RABBITMQ_USERNAME` | Broker user | `groovemap` |
| `RABBITMQ_PASSWORD` | Broker password (tests only; the library has no default) | `groovemap` |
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
| `CI` | Set by GitHub Actions. When it is set, an integration test whose service is not configured fails instead of skipping | unset |

The defaults for `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` differ between files, so
set all three. These are the RabbitMQ and PostgreSQL containers CI starts, with the same image pins:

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

Neo4j is the third container CI starts. Start it too, with the image the deployment repository pins
(`docker-compose.yml`, the `neo4j` service), and wait until
`docker exec python-libraries-neo4j cypher-shell --username neo4j --password groovemap "RETURN 1"` succeeds:

```bash
docker run --detach --name python-libraries-neo4j --publish 7687:7687 \
  --env NEO4J_ACCEPT_LICENSE_AGREEMENT=yes --env JAVA_TOOL_OPTIONS=--enable-native-access=ALL-UNNAMED \
  --env NEO4J_AUTH=neo4j/groovemap \
  neo4j:2026.11.0-community@sha256:c105b85158dc45022ad53f976d59feb00502d128292f1b75fe61aaa13b4847a2
```

and add `NEO4J_URI=bolt://127.0.0.1:7687 NEO4J_USER=neo4j NEO4J_PASSWORD=groovemap
NEO4J_CONTAINER=python-libraries-neo4j` to the command below. That is the CI configuration: every test that
needs RabbitMQ, PostgreSQL or Neo4j runs. When a service is not configured, its tests skip on a workstation and
**fail in CI** (the `CI` variable), so a missing service cannot read as green. `just test-integration`
prints the exact passed and skipped counts. `uv run pytest -m integration --collect-only -q` lists what
each file contributes. Which service a file needs is stated in its module docstring and in the table above.

With all three services running, every selected test runs and none is skipped. Remove the containers afterwards with `docker rm -f -v <name>`.

CI provisions the RabbitMQ, PostgreSQL and Neo4j containers above, waits for all three to be ready, and
passes `just test-integration` through the reusable workflow's integration command. That
command is part of the single `required` job, so a heartbeat-negotiation or reconnect failure
blocks both ordinary and Dependabot pull requests with no actor-specific reduced path.

## Build and release rehearsal

Both distributions' wheels and source archives are written directly to `dist/`. To prove that
the wheels work independently, run `just install-check`, which creates isolated temporary
environments and imports both packages from their built wheels. `just release-dry-run` also
generates SHA-256 checksums, a CycloneDX SBOM, third-party notices, and commit-bound local
provenance without publishing, tagging, or pushing anything.

From a clean reviewed commit, `just publication-readiness` runs the complete validation, audit,
and release rehearsal and writes an ignored, deterministic attestation to `dist/`. The
[publication-readiness guide](publication-readiness.md) lists the visibility, anonymous-fetch,
credential-removal, and package-release approvals that remain external to repository validation.
