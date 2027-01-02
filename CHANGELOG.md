# Changelog

All notable changes to the GrooveMap Python libraries will be documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project uses [Semantic Versioning](https://semver.org/).

## v0.4.1 (2027-01-02)

### Release notes

- **Check `POSTGRES_HOST` before you upgrade.** A user name or password in it now stops the service at start-up. Set
  the host alone or `host:port`, and put the credentials in `POSTGRES_USERNAME` and `POSTGRES_PASSWORD`. Such a value
  never worked: `user:password@host` was already rejected, and `user:password@host:5432` and `password@host` were taken
  as a host name, which cannot contain an `@`, so the connection always failed. Unix socket directories (leading `/`)
  and abstract sockets (leading `@`) still work. (`72659a4`)
- Passwords no longer appear in these log lines. Start-up errors about `POSTGRES_HOST`, `VALKEY_TLS_KEY_FILE` and the
  `<VAR>_FILE` secret paths name the setting and what it must hold, not its value; errors about other settings still
  show the value. The OTLP endpoint is logged without its user name, password and query string, in the start-up lines
  and in the exporters' failure messages. (`75e87fb`, `72659a4`)
- Coming from 0.4.0, nothing else changes; coming from 0.1.0 or 0.3.3, follow "Before you upgrade" under v0.4.0 below
  and pin `v0.4.1` where it says `v0.4.0`. (`fa4793c`)

### Fix

- **config**: reject credentials in POSTGRES_HOST and keep them out of telemetry logs
- **config**: explain a rejected setting without repeating its value

## v0.4.0 (2027-01-02)

### Before you upgrade

- **`get_amqp_url()` has no default password.** It raises `ValueError("RABBITMQ_PASSWORD is not set: set RABBITMQ_PASSWORD or RABBITMQ_PASSWORD_FILE")` when both are unset or empty (an empty `_FILE` variable is ignored, and a file with only whitespace counts as empty). The username still defaults to `groovemap`. A service that relied on `amqp://groovemap:groovemap@...` must set the password. The private `_build_amqp_url` alias behaves the same. No sibling service calls `get_amqp_url` itself, but `discogs-sql-loader`, `discogs-graph-enricher` and `musicbrainz-graph-enricher` call the private alias and relied on the silent default; see the per-service list below.
- **`/health` no longer carries exception text.** When `health_func` raises, the body is `{"status": "unhealthy", "error": "health_check_failed", "timestamp": ...}` (still 503) and the detail goes to the log with credentials removed (URL user-info up to the last `@`, `password=`, `token=` and similar values, in every cause and group member; `common.redaction.redact_secrets` is available for other log lines). An unparseable request target answers 400. Anything that read the old `error` string must read the log. `error` values a service returns from its own `health_func` are served as before, so keep credentials out of them.
- **Connection errors are logged with credentials removed, everywhere this library writes them.** The connection, retry, circuit-breaker, health-check and close messages of `postgres_resilient`, `db_resilience`, `neo4j_resilient` and `rabbitmq_resilient`, the Neo4j and RabbitMQ connection URLs, query-debug error text, and the exception traces of `batch` and `delivery` now go through `common.redaction`. Log text without a credential is word for word the same (host, port, database, SQLSTATE, `password authentication failed for user`), except that `batch` and `delivery` now append the cleaned traceback to the message instead of attaching `exc_info`. The exception that reaches the caller is unchanged in type and text: only what the library writes is cleaned, so a service that logs caller-side exceptions should use `redact_secrets` or `redacted_exception_chain`. Spans and metrics already carried only the exception type.
- `redact_secrets` now also removes `PGPASSWORD=x` and libpq `sslpassword=x` (a key with letters before it), JSON inside JSON (`{\"password\": \"x\"}`), `Authorization: Bearer x`, a bare `Bearer`/`Basic` credential, a space inside a URL password (`amqp://u:a x@h`) and a positional `auth=('u', 'x')`. New `redacted_traceback(exc)` formats a full traceback with credentials removed. The forms it cannot recognise safely are listed in the module docstring.
- `/health?x=1`, `/health/` and `HEAD /health` now answer like `GET /health`; `HealthServer` takes a `host` argument (default `0.0.0.0`, unchanged; use `127.0.0.1` for local runs); `stop()` returns at once before `start_background()` and when called twice; `start_background()` twice keeps one thread and after `stop()` raises `OSError`.
- **The `postgres` extra needs `psycopg[binary]>=3.3.6` (was `>=3.3.5`).** Release 3.3.5 ships wheels for Python 3.14 only, so it cannot be installed on Python 3.15; 3.3.6 is the first release with Python 3.15 support. Every service that takes this library and uses the `postgres` extra must re-lock past 3.3.5 when it raises its pin. On `origin/main` today, `analytics-engine`, `catalog-api`, `database-schema`, `discogs-sql-loader`, `musicbrainz-sql-loader` and `operations-console` lock `psycopg` 3.3.5 and must re-lock (this repository now locks 3.3.11); services without the extra are unaffected. `psycopg` and `psycopg-binary` must stay on the same version.
- **A service that logs exceptions itself must pass them through `redact_secrets`** (or `redacted_exception_chain` / `redacted_traceback`): the library cleans only the lines it writes. The RabbitMQ connection line no longer shows the user name.
- **What each service must change when it moves its pin** (read on each repository's `origin/main`). Raise the pin to `tag = "v0.4.0"` with `groovemap-runtime==0.4.0` (and `groovemap-agent-tools==0.4.0` where used) together, and re-lock. `groovemap-music/deployment` already sets `RABBITMQ_PASSWORD` or its `_FILE` form for the three services that relied on the default, so a standard deployment needs no change there.
  - `analytics-engine` (pins `a813144`, 0.1.0; extras postgres, otel; `HealthServer`; locks psycopg 3.3.5): re-lock psycopg to 3.3.6 or later, and read the 0.1.0 upgrade note below.
  - `catalog-api` (`a813144`, 0.1.0; postgres, neo4j, rabbitmq; `HealthServer` and a `HealthHandler` subclass; psycopg 3.3.5): re-lock psycopg. It does not use the library's broker URL (`api/config.py` reads `RABBITMQ_PASSWORD` itself with its own default), so the password change does not touch it. Read the 0.1.0 upgrade note below.
  - `database-schema` (`a813144`, 0.1.0; postgres, neo4j; no health server; psycopg 3.3.5): re-lock psycopg; read the 0.1.0 upgrade note below.
  - `operations-console` (`a813144`, 0.1.0; postgres, neo4j; psycopg 3.3.5): re-lock psycopg; read the 0.1.0 upgrade note below.
  - `graph-explorer` (`a813144`, 0.1.0; otel; `HealthServer`) and `mcp-server` (`a813144`, 0.1.0; otel, agent-tools): no psycopg or broker password. `graph-explorer` uses `HealthServer`, so the fixed `/health` error code applies in principle, but its health function does not raise. Read the 0.1.0 upgrade note below.
  - `discogs-sql-loader` (`a7d41d0`, 0.3.3; postgres, rabbitmq; `HealthServer`, `_build_amqp_url`; psycopg 3.3.5): re-lock psycopg, and set `RABBITMQ_PASSWORD` (it relied on the default).
  - `discogs-graph-enricher` and `musicbrainz-graph-enricher` (`a7d41d0`, 0.3.3; neo4j, rabbitmq; `HealthServer`, `_build_amqp_url`; no postgres extra): set `RABBITMQ_PASSWORD` (they relied on the default).
  - `musicbrainz-sql-loader` (`a7d41d0`, 0.3.3; postgres, rabbitmq; `HealthServer`, `_build_amqp_url`; psycopg 3.3.5): re-lock psycopg. It already refuses to start without `RABBITMQ_PASSWORD`, so nothing changes for the broker.
- **The six services on `a813144` (0.1.0) also cross v0.2.0 to v0.3.3.** Read "Before you upgrade" and the release notes of those versions below. The breaking items, one line each: `search` takes `valkey=` instead of the old keyword, with no alias (v0.2.0); `_build_redis_url()` and the `REDIS_*` fallbacks are gone, so rename them to `VALKEY_*` (v0.2.0); orjson is no longer a dependency, so declare it yourself if you import it (v0.2.0); `NEO4J_TLS_ENABLED` and `NEO4J_TLS_VERIFY` reject any value other than true/false tokens, and `on` now turns TLS on (v0.3.0); a `POSTGRES_HOST` or `POSTGRES_PORT` with an invalid port now stops the service at start-up (v0.3.0).

### Release notes

- Every public callable now has a working `inspect.signature` and `typing.get_type_hints`. On Python 3.14, more than a dozen of them (for example `HealthServer`, `get_meter`, `get_tracer`, `setup_telemetry`, `flush_span`, `process_message_with_retry`, `run_delivery`, and `media_of` in `groovemap-agent-tools`) raised `NameError`, because annotation names were imported only under `TYPE_CHECKING`, which broke FastAPI `Depends`, pydantic `validate_call` and documentation tools. The names are now imported at run time; `import common` is not slower. `tests/test_public_signatures.py` walks the whole public API, so a new callable cannot regress. (`ea5e8fc`)
- Python 3.15 is supported next to 3.14: `requires-python` is `>=3.14,<3.16`, the 3.15 classifier is set, and CI runs the unit tests on 3.15.3 in a second job against the same lock file. Python 3.14.7 stays the pinned development version. To make that possible the lock moved `psycopg` and `psycopg-binary` 3.3.5 to 3.3.11, `pydantic` 2.13.5 to 2.14.4 (development only) with `pydantic-core` 2.46.5 to 2.50.5, `pyyaml` 6.0.3 to 6.0.5 and `markupsafe` 3.0.3 to 3.0.4. (`6875a87`)
- CI starts the Neo4j image the deployment pins (`neo4j:2026.11.0-community`, by digest) and runs the Neo4j wrappers against it: connect, a retry that recovers, a wrong password, a server that is down, a session after the server drops the connection, and close, for the sync and async drivers. An integration test whose service is not configured now fails when `CI` is set instead of skipping. (`04c6888`)
- Consumers should pin `tag = "v<version>"` in `[tool.uv.sources]`, not a bare commit. uv ignores `groovemap-runtime==<version>`
  for a git source and installs whatever the pinned commit declares, with no warning, so the tag is what shows the version in
  the consumer's own `pyproject.toml`. The README and release policy now say so. (`9771725`)
- The JSON log serializer depends on meteorjson, a temporary fork whose maintenance ends on 2027-05-31. `docs/runtime.md` now
  records the exit (orjson once it is fixed, or the standard library `json`), a test fails after 2027-04-30 while it is
  still required, and the fixed 2026-12-10 cut-off is gone so relocks can pick up later security fixes. (`9771725`)
- The media conformance suite now holds all 22 design fixtures (added `discogs-non-object-entries`, `discogs-prototype-key-names`, `musicbrainz-non-object-mediums`), and `src/common/media_taxonomy/source.json` records design's contract digest `5b851c58…` (design `36db27b`). `just media-taxonomy-check` fails when a vendored fixture, the manifest or that digest drifts. (`fdaf4f8`)

### Feat

- **python**: support Python 3.15 alongside 3.14

### Fix

- **redaction**: remove credentials from every connection log line and close gaps in redact_secrets
- **common**: make every public callable introspectable at run time
- **scripts**: make just setup and the docs match reality
- **health**: redact credentials in every form before they reach the log
- **health,config**: stop serving exception text, make stop() safe, drop the default broker password
- **media**: vendor all 22 design fixtures and pin the contract digest
- **docs**: pin consumers by release tag and record the end of meteorjson
- **api-gate**: compare with the last release and see every kind of break
- **deps**: update urllib3 to 2.8.1

## v0.3.3 (2027-01-01)

### Release notes

- A service that kept retrying through a long outage could crash, and then lose messages. The retry delay doubles with every
  transient failure in a row, and at the 1025th failure in a row the calculation overflowed and raised. `run_delivery` then
  left the message unsettled, and `AsyncBatchEngine` dropped the batch it had taken and reported nothing pending, so the
  messages sat unacknowledged until the channel closed. That takes about 17 hours of continuous failure with one delivery in
  flight at the 60 s delay cap, and about 10 minutes with 100 deliveries in flight. Now the delay stays at the cap however
  long the outage lasts. If a `wait_before_requeue` callback or a classifier raises, `run_delivery` logs it and requeues the
  message without pacing, and `AsyncBatchEngine` keeps the batch and holds that key off for `backoff_max_s` before trying
  again. Cancellation still propagates. Update the pin to `0.3.3` and redeploy. There is no configuration or API change.
  (`a8d825d`)

- The locked development and CI dependencies moved (`aio-pika` 10.2.3 to 10.2.6, `fastapi` 0.165.2 to 0.168.1,
  `pip-licenses`, `pytest-xdist`, `ruff`), the two automation workflow callers are pinned to automation `v0.1.0`, and
  `pyyaml` joined the dev group. None of this changes the installed requirements of `groovemap-runtime` or
  `groovemap-agent-tools`. (`e6fd755`, `65e2a7c`, `1102aae`)

### Fix

- **backoff**: survive a long outage without losing a delivery

## v0.3.2 (2026-12-16)

### Fix

- **tests**: open the Justfile by its tracked name and guard case-only path literals

## v0.3.1 (2026-12-16)

### Fix

- **release**: relock with the fleet uv, grant packages: write, and check both locally

## v0.3.0 (2026-12-16)

### Release notes

- `groovemap-runtime` now installs a second import name, `groovemap_runtime`, next to `common`. `common` is a
  generic top-level name that collides with any other package shipping a `common/` directory, so
  `groovemap_runtime` is the preferred import for new code. It is an alias of the same code, not a copy:
  `groovemap_runtime.config is common.config`, and `groovemap_runtime.agent_tools` resolves to `common.agent_tools`.
  `common` keeps working unchanged and is not being removed, so no consumer needs to change. (`0910ff1`)

- Importing an optional-dependency export such as `common.AsyncPostgreSQLPool`, `common.ResilientNeo4jDriver` or `common.AsyncResilientRabbitMQ` from a base install now raises `ModuleNotFoundError` saying to install `groovemap-runtime[postgres]` (or `[neo4j]`, `[rabbitmq]`, `[otel]`, `[metrics]`). It was a bare `No module named 'psycopg'`. The exception type and `name` are unchanged. (`0f2369a`)

- The repository now has a `SECURITY.md`, which sends vulnerability reports to GitHub private vulnerability
  reporting instead of a public issue, and a `CONTRIBUTING.md` with the `mise install`, `just setup` and
  `just check` steps. The README links both. No runtime behavior changes. (`7dc4fbc`)

- The README now spends its space on using the libraries. The recipe matrix, the publication-hygiene pin, the
  integration-test setup and the release rehearsal moved to `docs/maintaining.md`, and the finished credential
  migration note moved from `private-package-auth.md` in the repository root to `docs/history/`. Update any link
  to the old path. No runtime behavior changes. (`a36c00b`)
- `parse_postgres_host_port` and `POSTGRES_PORT` now reject a port that is not an integer in `1..65535` with a
  `ValueError` naming the setting, the way `VALKEY_DB` does. Before this, `host:99999` and `host:-5` were passed
  through and `host:abc` silently became 5432. The host is now stripped, so `" host : 6432 "` gives `("host", 6432)`.
  A blank port still uses the default. A deployment with a bad port in `POSTGRES_HOST` or `POSTGRES_PORT` that used
  to start now fails at start-up. (`c083415`)

- `just test-integration` now fails when any of the six integration test files ran no test. Before this, a run
  with no `RABBITMQ_HOST` or `POSTGRES_HOST` skipped all 40 tests and exited 0, so it proved nothing. The README
  now lists each file's needs, the `RABBITMQ_*`, `POSTGRES_*` and `NEO4J_*` variables, and the RabbitMQ and
  PostgreSQL `docker run` commands CI uses. Contributors who ran the recipe without services must now start them.
  No runtime behavior changes. (`8e0de25`)

- `docs/runtime.md` and `docs/agent-tools.md` now carry a runnable example for each headline capability
  (`run_delivery`, `AsyncBatchEngine`, `WriteAdmission`, `AsyncPostgreSQLPool`, `HealthServer` and
  `search`), and the README links to them. They live in `docs/examples/`, the test suite executes every
  one, and a test fails if a page stops quoting its file. No runtime behavior changes. (`72e478d`)

- The README and release policy now say that `groovemap-runtime` and `groovemap-agent-tools` are not registered on PyPI
  and that the `[tool.uv.sources]` git entries are the only thing that resolves them. A consumer that loses an
  entry, or installs the pins with a tool that ignores it, fails to resolve today and would pick up a same-name
  upload later. Keep both entries. Registering the names is a publish step and still needs approval. (`9663419`)

- `get_valkey_url`, `valkey_db`, `valkey_key_prefix` and `strip_person_name` are now part of the stable
  `common` import surface (`common.__all__`), so they carry the compatibility promise in
  `docs/runtime.md`. Services should import them as `from common import get_valkey_url, strip_person_name`.
  The old module paths (`common.config`, `common.person_names`) keep working, and nothing is removed.
  Both stores that share the person-name rule must still adopt `strip_person_name` in the same release. (`4c06b3d`)

- `common.config.neo4j_security_kwargs()` now parses `NEO4J_TLS_ENABLED` and `NEO4J_TLS_VERIFY` strictly,
  like the `VALKEY_TLS*` flags. Before this, `NEO4J_TLS_ENABLED=on` (or any value other than
  `true`/`1`/`yes`) silently left Bolt in plaintext. Both flags now accept `true`/`1`/`yes`/`on` and
  `false`/`0`/`no`/`off`, in any case, with surrounding spaces ignored. Unset or blank keeps the defaults:
  TLS off, and verification on once TLS is on. Any other value, such as `enable`, `tru` or `y`, raises
  `ValueError` naming the variable, so a typo now stops the service at startup instead of running in
  plaintext or without certificate verification. Before pinning a revision that includes this change, a
  service must check every environment that sets these two variables (compose files, `.env` files, secrets,
  Helm values) and confirm each value is one of the tokens above. An environment that set `on` or
  `enabled` and was running in plaintext will start using TLS, so its Neo4j must be reachable over
  encrypted Bolt (`bolt+s://` or `neo4j+s://`) with a certificate the system CAs trust, unless
  `NEO4J_TLS_VERIFY=false` is set deliberately. (`e5ec7e8`)

### Feat

- add the groovemap_runtime import name as an alias of common
- **api**: put the documented Valkey and person-name helpers in the stable surface

### Fix

- **release**: let bump-preview pass for a bumped release that waits for its tag
- **security**: replace vulnerable orjson with patched meteorjson (#31)
- **ci**: regenerate lock with pinned fleet uv
- **security**: replace vulnerable orjson with patched meteorjson
- **just**: keep the verbatim hygiene recipe comment
- **just**: give every recipe one complete short description
- **config**: reject out-of-range Postgres ports and strip the host
- **runtime**: name the extra when a lazy export's dependency is missing
- **test**: make test-integration fail when a file ran no tests and document its real needs
- **config**: parse NEO4J_TLS_ENABLED and NEO4J_TLS_VERIFY strictly
- **release**: fail bump-preview when a breaking commit has not moved the version

## v0.2.0 (2026-12-14)

This version was never pushed as a tag: `v0.2.0` exists only in local clones, and the first tag on GitHub is
`v0.3.0`.

### Release notes

- **BREAKING:** `common.agent_tools.discovery.search` now takes `valkey=` and forwards it to
  `search_fn` under the `"valkey"` key, replacing the previous keyword. There is no
  compatibility alias; downstream callers must pass `valkey=` after bumping to this
  revision, and any `search_fn` must accept a `valkey` argument. (`b1f7c7a`)

- **BREAKING:** Removed the transitional Redis configuration aliases: `common.config._build_redis_url()`
  and the per-setting `REDIS_*` environment fallbacks (with their once-per-process
  deprecation warnings) are gone. `_build_valkey_url()` reads only `VALKEY_HOST`,
  `VALKEY_PORT`, `VALKEY_PASSWORD`, and `VALKEY_PASSWORD_FILE`; `REDIS_*` variables are
  ignored. Deployments still setting only `REDIS_*` must rename them to `VALKEY_*`. (`de2ad9c`)

- Drop orjson. `setup_logging` now writes JSON log records with meteorjson, the API-compatible
  fork (`common.config.json_serializer`), and orjson is no longer a dependency of
  `groovemap-runtime`. orjson 3.13.0, its newest release, has open advisories (heap overflows in
  `orjson.dumps()`, PYSEC-2026-4403 to PYSEC-2026-4406) with no fixed version, and every log
  record went through `orjson.dumps`, so `just audit` failed. The output is unchanged: compact,
  sorted keys, non-ASCII as UTF-8, NaN and infinity as `null`, dates and times as ISO 8601,
  UUIDs, enums and exceptions as before; dataclass fields are now sorted like every other object.
  The old name `orjson_serializer` still works. A service that needs orjson for its own code must
  now declare it itself; services that only had it through this library can drop their
  `pip-audit` ignores for these advisories once they pin a revision that includes this
  change. (`3f2c878`)

- Extend the `groovemap.runtime.event_loop.lag` bucket boundaries down to 0.1 ms, so a healthy loop's sub-millisecond
  scheduling jitter is resolved instead of falling in the first 1 ms bucket. The histogram already declared seconds-scale
  boundaries (1 ms to 5 s); the upper end and the metric name and unit are unchanged. Helper
  `telemetry.create_event_loop_lag_histogram` declares the instrument. Dashboards that read this series without
  hard-coded `le` values are unaffected. (`34c8893`)

- Fix the duration histograms in `common.runtime_metrics` using OpenTelemetry's millisecond-scale default
  buckets for values recorded in seconds. `db.client.operation.duration`, `messaging.client.operation.duration`
  and `db.client.connection.wait_time` now declare explicit seconds-scale bucket boundaries (0.1 ms to 60 s),
  so a 30 ms operation lands in the 0.05 s bucket instead of the first 0-5 bucket. Metric names and units are
  unchanged, and the boundaries are the same as catalog-api's `db.client.operation.duration`. Dashboards that
  read these series without hard-coded `le` values are unaffected. The boundaries are advisory: an
  OpenTelemetry SDK that ignores `explicit_bucket_boundaries_advisory` keeps the defaults. (`16c6bdd`)

- Add optional `from_label_id` / `to_label_id` to `common.agent_tools.find_path`, with a new optional
  `resolve_label_id(driver, label_id)` callable. When an id is set and that end's type is `label`,
  the end resolves by id, so a label whose name is shared can be picked exactly. Ids on non-label
  ends are ignored. Calls without ids are unchanged, and `ResolveNameFn` keeps its signature, so
  existing resolver closures keep working. An id on a label end without `resolve_label_id` raises
  `ValueError`. (`6d6a65f`)

- Fix `AsyncBatchEngine` reporting a key complete while its records were on the broker. Deliveries
  returned at `max_hold_s` now count in `flush()` and `snapshot()["pending"]` until they are
  submitted again, or for `RETURN_WINDOW_S` (30 s) if they never are. Before this, the drain that
  released a tail returned `True`, so `extraction_complete` could land with its records unwritten,
  and the sql loader's stale-row purge could run over them. `snapshot()` gains `returning`. (`faee5a5`)

- `BatchPolicy.max_hold_s` now bounds every wait in the engine, not only a key in transient backoff.
  The hold is counted from `submit()`. A delivery waiting for capacity goes back to the broker from
  `submit()` once the hold passes, and a working key is checked before every batch, sparing the
  batch it writes next. Before this, at 4000 unacknowledged deliveries against `max_pending` 1000, an
  outage kept the last of them unsettled for about 6000 s, and the broker cancelled the consumer at
  1800 s. Services should set `max_pending` to at least their total prefetch: the engine warns once
  if a delivery waits for capacity, and below it deliveries spend `max_requeues` waiting. (`018ba29`)

- Bound hung batch writes. New `BatchPolicy.max_write_s` (default 120 s, `None` for the old
  unbounded write) ends a sink write that stops answering and counts it as a transient failure, so
  `max_hold_s` can act on a frozen store. A write that ignores cancellation for
  `WRITE_CANCEL_GRACE_S` (5 s) is left to finish on its own and counted in
  `snapshot()["abandoned_writes"]`. This is on by default: a service inherits the bound when it
  takes this release, and a write that legitimately runs past 120 s is retried at half the batch
  size. Services that check `max_hold_s` against the broker's `consumer_timeout` should add
  `2 × (max_write_s + WRITE_CANCEL_GRACE_S)` to that budget. (`faee5a5`)

- Add `common.person_names.strip_person_name`: the one rule for padding on a Person name, used
  by both `discogs-graph-enricher` (`person_credit_rows`) and `discogs-sql-loader` (`_credits`) so
  Neo4j `Person.name` and Postgres `graph.person.name` key a person identically. It strips Unicode
  whitespace, control and format characters (for example U+200C, U+200F, U+FEFF) from the two ends
  only; interior characters are unchanged and an all-padding name returns `""`, which callers
  treat as no usable name. Both services must adopt it in the same release: stripping in one
  store alone splits the keys. (`e5d5ad6`)

- Add Valkey namespacing and database selection. `VALKEY_DB` (integer `0..255`, blank is 0)
  is now honored by the new public `common.config.get_valkey_url()` and by
  `_build_valkey_url()`, which remains as a compatible alias; with `VALKEY_DB` unset the URL is
  unchanged (`/0`), and an invalid value raises `ValueError`. New `VALKEY_KEY_PREFIX` plus
  `common.valkey_key(*parts)`, `common.valkey_pattern(pattern)` and
  `common.config.valkey_key_prefix()` / `valkey_db()` let services share one Valkey safely.
  Default decision: the prefix is `groovemap:` when unset (an explicit empty value disables
  it), so dedicated and shared deployments behave alike. Nothing changes for a service until it
  routes its keys through the helpers; when it does, long-lived keys (`revoked:jti:*`,
  `password_changed:*`, `2fa_challenge:*`, OAuth state, the insights generation counter) are
  stranded under their old names, so an already-running deployment should set
  `VALKEY_KEY_PREFIX=` (empty) or accept the window. Prefix characters are limited to
  letters, digits and `_-.:` so SCAN patterns cannot be widened. (`cd2387e`)

- Add `common.WriteAdmission`: one event-loop-owned budget for database writes, with
  `handler()` and `slot()` scopes that count active work and a bounded `drain(timeout=...)`
  for shutdown. Drain never cancels callbacks or releases permits. (`ee4acfb`, `d5ea9d5`)

- Preserved configured service and environment fields in structured records emitted by
  background threads, including the health server writer. (`77e5b53`)

- Make `setup_logging`'s log file configurable and non-fatal: `LOG_FILE` overrides the
  `log_file` argument (empty disables the file sink), and an unwritable path falls back to
  console logging with a single warning instead of crashing the service at startup.
  The query-profiling log gets the same treatment via `PROFILING_LOG_FILE`. (`9d50203`, `6651c6b`)
- Bound `setup_logging`'s file sink and the `query_debug` profiling logger to a
  `RotatingFileHandler` instead of an unbounded `FileHandler`, so every consumer's
  application-written `/logs` file rolls over at `LOG_FILE_MAX_BYTES` (default 100 MiB)
  and keeps at most `LOG_FILE_BACKUP_COUNT` backups (default 5), both overridable per
  deployment via environment variable with no rebuild. Also documents that `ENVIRONMENT`
  is log context only and never selects verbosity (`LOG_LEVEL` does). (`11cf764`)
- Accept schema-valid MusicBrainz identifier sources in `common.identifiers`, including
  `barcode` and `label-info[].catalog-number`, while keeping company sources Discogs-only.
  MusicBrainz barcode and catalogue-number items mint the same normalized alias namespaces. (`4abf445`)
- Re-vendor the event vocabulary and identifier vocabulary from the design repository at
  commit `5bfdf1005c5d95c99143e8c2acd189e127e1cb10`, which publishes the `fit` surface and
  its five outcome event types (`fit.shown`, `fit.opened`, `fit.saved`, `fit.dismissed`,
  `fit.hidden`) and admits MusicBrainz as an identifier source, with digest checks
  (`event-types.json` `920a63d1eda5e909e6d6bd4850df005a17e592fbfc6f8f3152a15833f74fa8ad`,
  `identifier-types.json` `87b844a20f35d45e7ba176df58d6ccf3d7bc88beecda90457b1a2afb3432fb34`).
  `common.events.surfaces()` and `common.events.event_types()` now expose the `fit` surface
  and its event types. (`d76f7a5`)
- Add `common.identifiers`, the shared catalog-identifier and company-role helpers of
  ADR 0011: `identifier_types`, `alias_identifier_types`, `company_role_categories`,
  `validate_identifiers_block`, `validate_companies_block`, `alias_refs_for_release`, and
  `IdentifierValidationError`, proved against the design repository's conformance
  fixtures. (`381e71b`)
- Vendor the identifier vocabulary and company-role vocabulary, with schemas and fixtures,
  into `groovemap-runtime` as package data from the design repository at commit
  `d06e1571f6acce6a246e4c0b6be866ecbea44c72`, with digest checks
  (`identifier-types.json` `2df8a691173f779b2d2076f31e8abd01d160e51f4f371de99f1f8e1cb12f26a5`,
  `company-roles.json` `03ab8689ba14768dceffb756a71475c01797caea8d18ba9943cd5f69b3d705de`). (`864e5f4`)
- Add `common.identity`, the shared native-identity helpers of ADR 0009: `entity_kinds`,
  `catalog_kinds`, `providers`, `alias_sources`, the `is_valid_*` predicates, `new_id`,
  `AliasRef`, `resolve_aliases`, and `attach_aliases`, proved against the design
  repository's conformance fixtures. (`0788009`)
- Add `common.events`, the shared first-party-event helpers of ADR 0010: `event_types`,
  `surfaces`, `consent_purposes`, `payload_schema_for`, `is_valid_event_type`, `Event`,
  `Impression`, `EventValidationError`, `validate_event`, `validate_impression`,
  `new_event`, and `new_impression`, proved against the design repository's conformance
  fixtures. (`a8700bb`)
- Vendor the identity vocabulary and event vocabulary, with schemas and fixtures, into
  `groovemap-runtime` as package data from the design repository at commit
  `14aa2d70dded6b0854569cc4909afc5ae4ebe03f`, with digest checks
  (`identity-vocabulary.json` `001db32e91c851d49d252c945c1862e47763462acd44fc6ca84df13bae12e3de`,
  `event-types.json` `f64f03164c208477e8ae9c6bc547bba7342f23df96f6b10f21f7fa6f1d21ba74`). (`f1a716c`)
- Add `common.media`, the shared mappers for the canonical media taxonomy of ADR 0007:
  `map_discogs_formats`, `map_musicbrainz_release`, `legacy_format_names_to_media`,
  `families_of`, `family_ids`, `medium_ids`, and `medium_label`, proved against the design
  repository's conformance fixtures. (`4a23d20`)
- Vendor the media taxonomy into `groovemap-runtime` as package data, with a digest check. (`9f250a8`)
- Add a `media` filter to the agent tools' `search` and a typed `MediaBlock` pass-through on
  `get_release_details`. (`dd06743`)
- Extract `groovemap-runtime` and `groovemap-agent-tools` from the GrooveMap monorepo. (`28fa329`)

### BREAKING CHANGE

- discovery.search now takes valkey= instead of redis=, and
passes it to search_fn under the "valkey" key. No compatibility alias is
provided. Downstream callers must pass valkey= after bumping to this revision.
- REDIS_* environment variables are ignored and
common.config._build_redis_url() no longer exists; set VALKEY_* instead.

### Feat

- **release**: fail check when a public name breaks without a version bump
- **agent-tools**: resolve find_path label ends by id
- **person-names**: add one strip rule for Person name padding
- **neo4j**: make busy_progress_window a constructor option
- **postgres**: enable TCP keepalive and tcp_user_timeout on connections
- **postgres**: shrink idle pool connections and report pool usage and wait
- **config**: add VALKEY_TLS settings to get_valkey_url
- **config**: add VALKEY_DB, VALKEY_KEY_PREFIX and key/pattern helpers
- **delivery**: track admitted handler lifetimes
- **config**: add Valkey URL builder with deprecated Redis fallback
- **events**: re-vendor the events vocabulary revision that publishes the fit surface
- **runtime**: add common.identifiers with block validation and alias extraction
- **runtime**: vendor the identifier and company-role vocabularies
- **batch**: add async delivery engine
- **delivery**: centralize terminal settlement
- **runtime**: add common.events envelope models and stdlib validation
- **runtime**: add common.identity with id minting and the bulk alias resolve
- **runtime**: open spans at the wrapper choke points and carry context over AMQP
- **telemetry**: emit process and event-loop runtime metrics
- **telemetry**: install a TracerProvider beside the MeterProvider
- **agent-tools**: add a media filter and typed media pass-through
- **runtime**: add the shared common.media taxonomy mappers
- **runtime**: vendor the media taxonomy with a digest check
- **telemetry**: add FastAPI and httpx instrumentation helpers
- **telemetry**: instrument the database and broker resilience wrappers
- **telemetry**: add common.telemetry OTLP/HTTP metrics bootstrap
- **libraries**: align GrooveMap runtime standards
- **libraries**: extract shared Python packages

### Fix

- **logging**: serialize log records with stdlib json and drop orjson
- **hygiene**: cache publication-hygiene per clone from automation 64829cf
- **release**: re-vendor the release-notes bump wrapper from automation
- **release**: keep hand-written Unreleased notes across just bump
- **telemetry**: resolve sub-millisecond event-loop lag
- **runtime**: give duration histograms seconds-scale buckets
- **batch**: hold every delivery to max_hold_s, not only a key in backoff
- **batch**: keep returned deliveries pending and bound hung writes
- **delivery**: earn the default redelivery budget only from a wait that waited
- **batch**: restore the requeue budget to BatchPolicy
- **delivery**: tie the redelivery budget to pacing so an outage keeps good records
- **delivery**: dead-letter a message that keeps failing at a stated bound
- **batch**: return True from flush only when nothing is pending
- **batch**: stop one busy key starving other keys and stalling after channel loss
- **neo4j**: count only completed sessions as busy-probe progress
- **db**: bound the busy-probe exemption and keep borrower errors from resetting the failure count
- **db**: close the health probe's fail-open, stale-TTL and stale-handle defects
- **db**: satisfy the type checker in the out-of-lock probe path
- **db**: run the async health probe outside the handle lock
- **postgres**: treat only data-caused SQLSTATE classes as permanent
- **postgres**: classify permanent PostgreSQL errors by SQLSTATE and bound batch holds
- **config**: reject unrecognized VALKEY_TLS flag values
- **logging**: make the profiling log configurable and non-fatal when unwritable
- **logging**: make LOG_FILE configurable and fall back to console when the file is unwritable
- **delivery**: share loop-owned write admission and bounded drain (#21)
- **delivery**: add cancellation-safe shared write admission
- **delivery**: canonicalize shared write admission
- **deps**: upgrade msgpack past CVE-2026-114613
- **delivery**: share cancellation-safe writer admission
- **fixtures**: re-vendor event and identifier fixtures at the vocabulary design commit
- **deps**: upgrade filelock to 4.2.1 past CVE-2026-112940
- **deps**: bump multidict to fix CVE-2026-104874 (#14)
- **deps**: bump multidict to fix CVE-2026-104874 flagged by pip-audit
- **deps**: repair inherited urllib3 audit vulnerabilities
- **logging**: preserve deployment context across threads
- **validation**: verify recorded historical consumer evidence
- **neo4j**: resolve async session annotations at runtime
- **logging**: bound application log files
- **identifiers**: accept schema-valid MusicBrainz sources
- **ci**: start the RabbitMQ container as the rabbitmq user
- **ci**: fail fast when the RabbitMQ integration container dies on boot
- **batch**: preserve settlement failure atomicity
- **runtime**: keep flatten_descriptions public and reconcile the export lists
- **agent-tools**: export validate_media_filter and media_of, fix stale docstring
- **build**: type-check agent-tools in the typecheck gate
- **telemetry**: keep OpenTelemetry out of the base dependencies
- **telemetry**: keep the exception tuple parenthesized for consumer type checkers
- **compatibility**: let the consumer rehearsal complete in a detached clone
- **runtime**: retain consumer type-check compatibility
- **validation**: provision locked extras before checks

### Refactor

- **agent-tools**: rename discovery redis parameter and mapping key to valkey
- **config**: remove transitional Redis URL helper and REDIS_* fallbacks
- **postgres**: remove unused sync pool
- **recipes**: reuse canonical validation capabilities
- **telemetry**: isolate event-loop monitor lifecycle
- **runtime**: clarify resilient connection ownership

### Perf

- **postgres**: skip the pool checkout probe inside a TTL
