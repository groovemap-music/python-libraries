# GrooveMap Python libraries

MIT-licensed Python libraries shared by GrooveMap services. This repository is for engineers who
build or maintain a GrooveMap service, and for contributors to the libraries themselves. It owns
two independently buildable distributions with one synchronized version:

| Distribution | Import surface | Responsibility |
| --- | --- | --- |
| `groovemap-runtime` | `common` (or `groovemap_runtime`) | Health server, logging, telemetry; normalization; retries and delivery; database and broker resilience; media, identity, event, and identifier helpers |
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

The supported interpreter lines are Python 3.14 (pinned to 3.14.7 in CI) and Python 3.15. Neither
distribution installs a console command. See the local package contracts for the complete
[runtime API](docs/runtime.md), [agent-tools API](docs/agent-tools.md), and
[compatibility and release policy](docs/compatibility-and-releases.md).

## Use the libraries in a service

Nothing is published to a package registry. Consumers depend on a release tag of this
repository, plus the exact version, in their `pyproject.toml` (some services pin a full commit SHA with `rev =`):

```toml
[project]
dependencies = [
    "groovemap-agent-tools==<version>",
    "groovemap-runtime[otel,postgres]==<version>",
]

[tool.uv.sources]
groovemap-runtime = { git = "https://github.com/groovemap-music/python-libraries.git", tag = "v<version>" }
groovemap-agent-tools = { git = "https://github.com/groovemap-music/python-libraries.git", subdirectory = "agent-tools", tag = "v<version>" }
```

Replace `<version>` with a version in the [changelog](CHANGELOG.md); each pushed release has a `v<version>` tag (`git ls-remote --tags origin`; `v0.2.0` was never pushed). uv does not
enforce `==<version>` against a git source: it installs whatever version the tagged commit declares, with no
warning (a request for `==0.1.0` from a 0.3.2 commit got 0.3.2). The tag keeps the version in your own
`pyproject.toml`; also read the `uv.lock` version change: a new minor version on 0.x means the public API broke (see the
[release policy](docs/compatibility-and-releases.md#breaking-changes-carry-their-version-bump)).
Run `uv lock` to record the resolved commit, then import from `common`:

```python
from common import setup_logging

setup_logging("my-service")
```

`common` is a generic top-level name. The runtime installs it, and so does any other package that
ships a `common/` directory, so two such packages in one environment overwrite each other's files.
GrooveMap services keep using `common`, and it stays supported. `groovemap_runtime` is the same
package under a name nothing else uses, and it is the preferred import for new code and for any
environment that also carries a third-party `common`. It is an alias, not a copy:
`groovemap_runtime.config` is the same module object as `common.config`, so either spelling works
and they never disagree. `common.agent_tools` is also reachable as `groovemap_runtime.agent_tools`.
`common` is not scheduled for removal.

```python
from groovemap_runtime import setup_logging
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

## Contributing

Install [mise](https://mise.jdx.dev/), run `mise install`, then activate mise in your shell (`eval "$(mise activate)"`) or prefix the commands with `mise exec --`: `just setup` and `just check`. The first `just check` needs the network (see [maintaining the libraries](docs/maintaining.md)); later runs work offline. The recipe
surface, the integration tests and the release rehearsal are in [maintaining the libraries](docs/maintaining.md).
See [CONTRIBUTING.md](CONTRIBUTING.md) for the guide and [SECURITY.md](SECURITY.md) to report a vulnerability.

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
maintaining the libraries, migration authentication, consumer compatibility evidence, and source-history provenance.
