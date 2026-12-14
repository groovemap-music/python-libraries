# Changelog

All notable changes to the GrooveMap Python libraries will be documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project uses [Semantic Versioning](https://semver.org/).

## Unreleased

- Drop orjson. `setup_logging` now writes JSON log records with the standard library `json`
  (`common.config.json_serializer`), and orjson is no longer a dependency of `groovemap-runtime`.
  orjson 3.13.0, its newest release, has four open advisories (PYSEC-2026-4403 to
  PYSEC-2026-4406: heap overflows in `orjson.dumps()`) with no fixed version, and every log
  record went through `orjson.dumps`, so `just audit` failed. The output is unchanged: compact,
  sorted keys, non-ASCII as UTF-8, NaN and infinity as `null`, dates and times as ISO 8601,
  UUIDs, enums and exceptions as before. Two small differences: dataclass fields are now sorted
  like every other object, and a small float may print as `1e-07` where orjson wrote `1e-7`
  (the same value). The old name `orjson_serializer` still works. A service that needs orjson
  for its own code must now declare it itself; services that only had it through this library
  can drop their `pip-audit` ignores for these advisories once they pin a revision that includes this
  change. The version is not bumped here; the release owner tags it.

- Extend the `groovemap.runtime.event_loop.lag` bucket boundaries down to 0.1 ms, so a healthy loop's sub-millisecond
  scheduling jitter is resolved instead of falling in the first 1 ms bucket. The histogram already declared seconds-scale
  boundaries (1 ms to 5 s); the upper end and the metric name and unit are unchanged. Helper
  `telemetry.create_event_loop_lag_histogram` declares the instrument. Dashboards that read this series without
  hard-coded `le` values are unaffected. The version is not bumped here; the release owner tags it.

- Fix the duration histograms in `common.runtime_metrics` using OpenTelemetry's millisecond-scale default
  buckets for values recorded in seconds. `db.client.operation.duration`, `messaging.client.operation.duration`
  and `db.client.connection.wait_time` now declare explicit seconds-scale bucket boundaries (0.1 ms to 60 s),
  so a 30 ms operation lands in the 0.05 s bucket instead of the first 0-5 bucket. Metric names and units are
  unchanged, and the boundaries are the same as catalog-api's `db.client.operation.duration`. Dashboards that
  read these series without hard-coded `le` values are unaffected. The boundaries are advisory: an
  OpenTelemetry SDK that ignores `explicit_bucket_boundaries_advisory` keeps the defaults. The version is not
  bumped here; the release owner tags it.

- Add optional `from_label_id` / `to_label_id` to `common.agent_tools.find_path`, with a new optional
  `resolve_label_id(driver, label_id)` callable. When an id is set and that end's type is `label`,
  the end resolves by id, so a label whose name is shared can be picked exactly. Ids on non-label
  ends are ignored. Calls without ids are unchanged, and `ResolveNameFn` keeps its signature, so
  existing resolver closures keep working. An id on a label end without `resolve_label_id` raises
  `ValueError`. The version is not bumped here; the release owner tags it.

- Fix `AsyncBatchEngine` reporting a key complete while its records were on the broker. Deliveries
  returned at `max_hold_s` now count in `flush()` and `snapshot()["pending"]` until they are
  submitted again, or for `RETURN_WINDOW_S` (30 s) if they never are. Before this, the drain that
  released a tail returned `True`, so `extraction_complete` could land with its records unwritten,
  and the sql loader's stale-row purge could run over them. `snapshot()` gains `returning`.

- `BatchPolicy.max_hold_s` now bounds every wait in the engine, not only a key in transient backoff.
  The hold is counted from `submit()`. A delivery waiting for capacity goes back to the broker from
  `submit()` once the hold passes, and a working key is checked before every batch, sparing the
  batch it writes next. Before this, at 4000 unacknowledged deliveries against `max_pending` 1000, an
  outage kept the last of them unsettled for about 6000 s, and the broker cancelled the consumer at
  1800 s. Services should set `max_pending` to at least their total prefetch: the engine warns once
  if a delivery waits for capacity, and below it deliveries spend `max_requeues` waiting.

- Bound hung batch writes. New `BatchPolicy.max_write_s` (default 120 s, `None` for the old
  unbounded write) ends a sink write that stops answering and counts it as a transient failure, so
  `max_hold_s` can act on a frozen store. A write that ignores cancellation for
  `WRITE_CANCEL_GRACE_S` (5 s) is left to finish on its own and counted in
  `snapshot()["abandoned_writes"]`. This is on by default: a service inherits the bound when it
  takes this release, and a write that legitimately runs past 120 s is retried at half the batch
  size. Services that check `max_hold_s` against the broker's `consumer_timeout` should add
  `2 × (max_write_s + WRITE_CANCEL_GRACE_S)` to that budget.

- Add `common.person_names.strip_person_name`: the one rule for padding on a Person name, used
  by both `discogs-graph-enricher` (`person_credit_rows`) and `discogs-sql-loader` (`_credits`) so
  Neo4j `Person.name` and Postgres `graph.person.name` key a person identically. It strips Unicode
  whitespace, control and format characters (for example U+200C, U+200F, U+FEFF) from the two ends
  only; interior characters are unchanged and an all-padding name returns `""`, which callers
  treat as no usable name. Both services must adopt it in the same release: stripping in one
  store alone splits the keys.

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
  letters, digits and `_-.:` so SCAN patterns cannot be widened.

- Add `common.WriteAdmission`: one event-loop-owned budget for database writes, with
  `handler()` and `slot()` scopes that count active work and a bounded `drain(timeout=...)`
  for shutdown. Drain never cancels callbacks or releases permits.

- **BREAKING:** `common.agent_tools.discovery.search` now takes `valkey=` and forwards it to
  `search_fn` under the `"valkey"` key, replacing the previous keyword. There is no
  compatibility alias; downstream callers must pass `valkey=` after bumping to this
  revision, and any `search_fn` must accept a `valkey` argument.

- Removed the transitional Redis configuration aliases: `common.config._build_redis_url()`
  and the per-setting `REDIS_*` environment fallbacks (with their once-per-process
  deprecation warnings) are gone. `_build_valkey_url()` reads only `VALKEY_HOST`,
  `VALKEY_PORT`, `VALKEY_PASSWORD`, and `VALKEY_PASSWORD_FILE`; `REDIS_*` variables are
  ignored. Deployments still setting only `REDIS_*` must rename them to `VALKEY_*`.

- Preserved configured service and environment fields in structured records emitted by
  background threads, including the health server writer.

- Make `setup_logging`'s log file configurable and non-fatal: `LOG_FILE` overrides the
  `log_file` argument (empty disables the file sink), and an unwritable path falls back to
  console logging with a single warning instead of crashing the service at startup.
  The query-profiling log gets the same treatment via `PROFILING_LOG_FILE`.
- Bound `setup_logging`'s file sink and the `query_debug` profiling logger to a
  `RotatingFileHandler` instead of an unbounded `FileHandler`, so every consumer's
  application-written `/logs` file rolls over at `LOG_FILE_MAX_BYTES` (default 100 MiB)
  and keeps at most `LOG_FILE_BACKUP_COUNT` backups (default 5), both overridable per
  deployment via environment variable with no rebuild. Also documents that `ENVIRONMENT`
  is log context only and never selects verbosity (`LOG_LEVEL` does).
- Accept schema-valid MusicBrainz identifier sources in `common.identifiers`, including
  `barcode` and `label-info[].catalog-number`, while keeping company sources Discogs-only.
  MusicBrainz barcode and catalogue-number items mint the same normalized alias namespaces.
- Re-vendor the event vocabulary and identifier vocabulary from the design repository at
  commit `5bfdf1005c5d95c99143e8c2acd189e127e1cb10`, which publishes the `fit` surface and
  its five outcome event types (`fit.shown`, `fit.opened`, `fit.saved`, `fit.dismissed`,
  `fit.hidden`) and admits MusicBrainz as an identifier source, with digest checks
  (`event-types.json` `920a63d1eda5e909e6d6bd4850df005a17e592fbfc6f8f3152a15833f74fa8ad`,
  `identifier-types.json` `87b844a20f35d45e7ba176df58d6ccf3d7bc88beecda90457b1a2afb3432fb34`).
  `common.events.surfaces()` and `common.events.event_types()` now expose the `fit` surface
  and its event types.
- Add `common.identifiers`, the shared catalog-identifier and company-role helpers of
  ADR 0011: `identifier_types`, `alias_identifier_types`, `company_role_categories`,
  `validate_identifiers_block`, `validate_companies_block`, `alias_refs_for_release`, and
  `IdentifierValidationError`, proved against the design repository's conformance
  fixtures.
- Vendor the identifier vocabulary and company-role vocabulary, with schemas and fixtures,
  into `groovemap-runtime` as package data from the design repository at commit
  `d06e1571f6acce6a246e4c0b6be866ecbea44c72`, with digest checks
  (`identifier-types.json` `2df8a691173f779b2d2076f31e8abd01d160e51f4f371de99f1f8e1cb12f26a5`,
  `company-roles.json` `03ab8689ba14768dceffb756a71475c01797caea8d18ba9943cd5f69b3d705de`).
- Add `common.identity`, the shared native-identity helpers of ADR 0009: `entity_kinds`,
  `catalog_kinds`, `providers`, `alias_sources`, the `is_valid_*` predicates, `new_id`,
  `AliasRef`, `resolve_aliases`, and `attach_aliases`, proved against the design
  repository's conformance fixtures.
- Add `common.events`, the shared first-party-event helpers of ADR 0010: `event_types`,
  `surfaces`, `consent_purposes`, `payload_schema_for`, `is_valid_event_type`, `Event`,
  `Impression`, `EventValidationError`, `validate_event`, `validate_impression`,
  `new_event`, and `new_impression`, proved against the design repository's conformance
  fixtures.
- Vendor the identity vocabulary and event vocabulary, with schemas and fixtures, into
  `groovemap-runtime` as package data from the design repository at commit
  `14aa2d70dded6b0854569cc4909afc5ae4ebe03f`, with digest checks
  (`identity-vocabulary.json` `001db32e91c851d49d252c945c1862e47763462acd44fc6ca84df13bae12e3de`,
  `event-types.json` `f64f03164c208477e8ae9c6bc547bba7342f23df96f6b10f21f7fa6f1d21ba74`).
- Add `common.media`, the shared mappers for the canonical media taxonomy of ADR 0007:
  `map_discogs_formats`, `map_musicbrainz_release`, `legacy_format_names_to_media`,
  `families_of`, `family_ids`, `medium_ids`, and `medium_label`, proved against the design
  repository's conformance fixtures.
- Vendor the media taxonomy into `groovemap-runtime` as package data, with a digest check.
- Add a `media` filter to the agent tools' `search` and a typed `MediaBlock` pass-through on
  `get_release_details`.
- Extract `groovemap-runtime` and `groovemap-agent-tools` from the GrooveMap monorepo.
