# `groovemap-runtime` contract

`groovemap-runtime` supplies dependency-light runtime primitives through the `common` import
package. Its supported interpreter lines are Python 3.14, pinned to Python 3.14.7 in GrooveMap CI, and Python 3.15.
The distribution does not install a console command.

## Stable imports

The names in `common.__all__` are the stable public import surface. Import from `common`, not
from an implementation module, when a name appears here.

| Capability | Stable names |
| --- | --- |
| Configuration and logging | `neo4j_security_kwargs`, `parse_postgres_host_port`, `setup_logging`, `get_valkey_url`, `get_amqp_url`, `get_neo4j_uri`, `get_postgres_hostport`, `get_secret`, `resolve_postgres_pool_sizes`, `valkey_db`, `valkey_key`, `valkey_key_prefix`, `valkey_pattern` |
| Data and diagnostics | `normalize_record`, `describe_exception`, `strip_person_name` |
| Delivery lifecycle | `Settlement`, `FailureKind`, `DeliveryResult`, `Delivery`, `FailureClassifier`, `DeliveryObserver`, `WriteAdmission`, `run_delivery`, `DEFAULT_MAX_REQUEUES`, `MIN_PACED_WAIT_S`, `broker_handouts`, `requeue_or_dead_letter` |
| Discogs batch lifecycle | `BatchItemResult`, `BatchPolicy`, `BatchSink`, `BatchObserver`, `AsyncBatchEngine` |
| First-party events | `Event`, `Impression`, `EventValidationError`, `event_types`, `surfaces`, `consent_purposes`, `payload_schema_for`, `is_valid_event_type`, `validate_event`, `validate_impression`, `new_event`, `new_impression` |
| Generic resilience | `AsyncResilientConnection`, `CircuitBreaker`, `CircuitBreakerConfig`, `CircuitOpenError`, `CircuitState`, `ConnectionEstablishmentError`, `DatabaseUnavailableError`, `ExponentialBackoff`, `ResilientConnection`, `async_resilient_connection`, `resilient_connection` |
| Health and outage control | `HealthServer`, `OutageBackoff` |
| Identifiers and company roles | `identifier_types`, `alias_identifier_types`, `company_role_categories`, `validate_identifiers_block`, `validate_companies_block`, `alias_refs_for_release`, `IdentifierValidationError` |
| Media taxonomy | `map_discogs_formats`, `map_musicbrainz_release`, `legacy_format_names_to_media`, `flatten_descriptions`, `families_of`, `family_ids`, `medium_ids`, `medium_label` |
| Native identity | `AliasRef`, `entity_kinds`, `catalog_kinds`, `providers`, `alias_sources`, `is_valid_entity_kind`, `is_valid_provider`, `is_valid_alias_source`, `new_id`, `resolve_aliases`, `attach_aliases` |
| Neo4j | `AsyncResilientNeo4jDriver`, `ResilientNeo4jDriver`, `with_async_neo4j_retry`, `with_neo4j_retry` |
| PostgreSQL | `AsyncPostgreSQLPool`, `AsyncResilientPostgreSQL`, `PostgreSQLFailureClassifier` |
| Query diagnostics | `execute_sql`, `is_db_profiling`, `is_debug`, `log_cypher_query`, `log_sql_query` |
| RabbitMQ | `AsyncResilientRabbitMQ`, `ResilientRabbitMQConnection`, `process_message_with_retry` |
| Telemetry | `setup_telemetry`, `shutdown_telemetry`, `get_meter`, `instrument_fastapi_app`, `instrument_httpx`, `start_event_loop_monitor` |
| Tracing | `get_tracer`, `inject_headers`, `extract_context`, `flush_span` |

These imports are lazy. Importing `common` does not load optional database, broker, metrics, or
OpenTelemetry clients until the corresponding capability is requested. Other names in `common.*`
modules are implementation details or transitional service helpers and do not carry
compatibility promises.
A leading-underscore helper is private, with one exception: `_build_valkey_url`, `_build_amqp_url`,
`_build_neo4j_uri` and `_build_postgres_connstr` in `common.config` still import in services, so each
stays as an alias of its public name (`get_valkey_url`, `get_amqp_url`, `get_neo4j_uri`,
`get_postgres_hostport`). Use the public names in new code.

Some names outside `common.__all__` are recorded in `docs/public-api.json` because GrooveMap services
import them by their module path, and the API gate treats them like exported names: a removal, a changed
signature or a changed constant needs the version bump. They are not part of the documented surface above
and are not added to `__all__`. They are `common.agent_tools.discovery.validate_media_filter`,
`common.batch.DEFAULT_MAX_WRITE_S` and `WRITE_CANCEL_GRACE_S`, `common.config._coerce_port`, `_is_truthy`
and `valkey_tls_query`, `common.credit_roles.ALL_CATEGORIES`, `ROLE_CATEGORIES` and `categorize_role`,
`common.delivery.requeues_spent`, `common.health_server.HealthHandler`,
`common.postgres_resilient.is_permanent_operational_error`, `common.query_debug.log_explain_result` and
`log_profile_result`, `common.telemetry.provider_generation` and `tracer_provider`, and every public name
of `common.runtime_metrics`. The list is `SERVICE_IMPORTS` in `scripts/check-public-api.py`.

## Examples

Each example is a whole script from `docs/examples/`. The test suite runs every one as written, so
they match the code. Each starts from `common`, the stable import surface.

### Settle one delivery

`run_delivery` runs your handler once and performs the single ack, nack or reject it asks for.

```python
import asyncio
from contextlib import nullcontext
from unittest.mock import AsyncMock

from common import DeliveryResult, FailureKind, Settlement, run_delivery


class Observer:  # hooks for tracing and metrics; the settlement itself does not depend on them
    def consume(self, destination, headers):
        return nullcontext()

    def settled(self, *, entity, result, duration_s, span):
        print(entity, result.outcome)


async def store() -> DeliveryResult:  # the handler decides; run_delivery performs the one broker call
    return DeliveryResult(Settlement.ACK, "stored")


message = AsyncMock()  # stands in for a broker message with ack() and nack(requeue=...)
classify = lambda error: FailureKind.TRANSIENT if isinstance(error, ConnectionError) else FailureKind.DETERMINISTIC
result = asyncio.run(run_delivery(message, store, classifier=classify, observer=Observer(), destination="releases", entity="release"))
assert result.settlement is Settlement.ACK
message.ack.assert_awaited_once()
```

### Batch deliveries per key

`AsyncBatchEngine` queues submitted deliveries by key and hands the sink one batch at a time.
`flush` returns `True` only when nothing is pending.

```python
import asyncio
from unittest.mock import AsyncMock, MagicMock

from common import AsyncBatchEngine, BatchItemResult, BatchPolicy, FailureKind, Settlement


written = []


class Sink:
    async def write(self, key, payloads):  # one call per batch: return one result per payload
        written.extend(payloads)
        return [BatchItemResult(Settlement.ACK, "stored") for _ in payloads]


async def main() -> None:
    policy = BatchPolicy(10, 0.05, 100, 1, 1, 0.1, 1.0, 2.0, 3, 3)  # sizes, intervals, backoff, retry limits
    engine = AsyncBatchEngine(["release"], policy=policy, sink=Sink(), classifier=lambda e: FailureKind.TRANSIENT, observer=MagicMock())
    messages = [AsyncMock() for _ in range(3)]  # stand in for broker messages
    for record, message in zip("abc", messages):
        await engine.submit("release", record, message)
    assert await engine.flush("release")  # True: nothing is still pending
    assert written == ["a", "b", "c"]
    assert all(message.ack.await_count == 1 for message in messages)


asyncio.run(main())
```

### Bound database writes

`WriteAdmission` caps concurrent database work and lets shutdown wait for running callbacks.

```python
import asyncio

from common import WriteAdmission


async def main() -> None:
    admission = WriteAdmission(2)  # at most 2 database writes at once: size it to the pool
    running = peak = 0

    async def callback() -> None:
        nonlocal running, peak
        async with admission.handler():  # tracks the whole callback so drain() can wait for it
            async with admission.slot():  # take a slot before acquiring a connection
                running += 1
                peak = max(peak, running)
                await asyncio.sleep(0.01)
                running -= 1

    await asyncio.gather(*(callback() for _ in range(6)))
    assert peak == 2
    assert await admission.drain(timeout=1.0)  # True: every callback has finished


asyncio.run(main())
```

### Pool PostgreSQL connections

`AsyncPostgreSQLPool` checks connections out with retries and a circuit breaker. This example needs
a reachable server and the `postgres` extra; the test supplies a stand-in connection.

```python
import asyncio
import os

from common import AsyncPostgreSQLPool


async def main() -> None:
    pool = AsyncPostgreSQLPool(
        {"host": os.environ.get("POSTGRES_HOST", "localhost"), "dbname": "groovemap", "user": "groovemap"},
        min_connections=1,
        max_connections=4,
    )
    await pool.initialize()
    try:
        async with pool.connection() as connection, connection.cursor() as cursor:
            await cursor.execute("SELECT 1")
            assert (await cursor.fetchone())[0] == 1
    finally:
        await pool.close()


asyncio.run(main())
```

### Serve a health endpoint

`HealthServer` answers `GET /health` with 200 only while `status` is `healthy`, and 503 otherwise.

```python
import json
import urllib.request

from common import HealthServer


server = HealthServer(0, lambda: {"status": "healthy", "queue_depth": 0})  # port 0 picks a free port
server.start_background()
try:
    port = server.server_address[1]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
        assert response.status == 200  # any status but "healthy" answers 503
        assert json.load(response)["status"] == "healthy"
finally:
    server.stop()
```

## Delivery migration

`run_delivery` makes exactly one handler attempt and is the terminal settlement authority for
single-delivery consumers. Handlers return `DeliveryResult`; `DEFER` deliberately leaves the
delivery untouched. Concrete exception membership, validation, control state, QoS, storage, and
metric names stay in each owner repository through its classifier and observer adapters.

`WriteAdmission(capacity)` supplies one asynchronous work budget for all entity queues in a
service process. Capacity must be a positive integer; booleans are invalid. Construct it in
the running service loop, once per lifespan, from the consumer's PostgreSQL pool policy. Pass
the same instance to every direct-write handler and any batch sink using that pool. Multiple
budgets for the same pool do not compose into a shared bound. Separate processes or loops need
their own pools and budgets; this is not a distributed limit.

Wrap each whole delivery callback in `async with admission.handler():`. This scope tracks the
callback lifetime, including nested callback scopes, without taking a database permit. Acquire
`async with admission.slot():` immediately before entering the pool wait, and retain it until
transaction and connection cleanup complete. Slot waiters and permit holders both count as
active work for drain. A cancelled waiter does not consume or release another writer's
capacity; cancellation during a write returns the slot. Enqueue, retry delays, and broker
settlement remain outside the slot; `run_delivery` still owns single-message settlement.

After stopping all delivery and background producers, the service owner can call
`await admission.drain(timeout=CONSUMER_CANCEL_TIMEOUT)`. Drain returns `True` when all handler
and SQL scopes exit, or `False` on timeout; it never cancels callbacks or releases permits.
The timeout is required and must be finite and non-negative; zero gives a non-blocking idle
probe.
Cancellation of the drain caller propagates without canceling the tracked work. Calling drain
inside a tracked scope includes that scope and cannot report idle until it exits. Drain only
observes callback and SQL work: broker closure, confirmed delivery shutdown, and pool disposal
remain service lifecycle policy.

`WriteAdmission` is the only admission API. An earlier unreleased revision called it
`DeliveryAdmission`; that name was removed without an alias.

`process_message_with_retry` remains import-compatible during migration, but is deprecated.
`max_retries` no longer starts an in-process retry loop: a failure is settled once for broker
redelivery (or rejection), and the original handler exception remains visible to the caller.

`AsyncBatchEngine` is optional application machinery for the two Discogs consumers only. After
`submit`, it alone settles queued deliveries. The owner hive still supplies serialization,
validation and normalization, database transactions through `BatchSink`, concrete exception
classification, telemetry instruments and outcome mapping, control/completion state, QoS, and
purge or maintenance policy. Transient failures retain original order without settlement;
deterministic failures shrink toward `min_batch_size` and reject only at the poison threshold;
bounded drain failure retains work for `run_periodic`.

`flush(key)` returns `True` only if nothing is pending for that key when it ends, so a caller can
gate a purge or maintenance on it. Pending means queued or still inside `submit` waiting for
capacity, which is also what `snapshot()["pending"]` counts, and a flush waits for those handlers,
up to `flush_interval_s` at a time. Each drain is bounded by the work present when it starts, so a
key under constant backlog still returns, with `False`. Handlers flushing at the batch threshold do
not line up: they share the one drain waiting behind the running one, so waiting tasks
stay bounded however fast deliveries arrive. Cancelling a caller stops only its wait; the drain is
cancelled, leaving its work queued, only when its last waiter is cancelled. `run_periodic` ticks each
key independently, so a key's backlog or failure cannot delay another key's tail. An exception from
a periodic flush is logged and counted in `snapshot()["periodic_failures"]`, and the next tick retries.

A delivery that cannot be settled stays with the broker. Delivery tags die with their channel, so an
ack or nack that failed can never succeed: the engine drops its local copy, returns the capacity,
settles the rest of the batch, and reports it to `BatchObserver.settled` as `requeue` /
`delivery_lost`, outside the flush observation, with the total in `snapshot()["lost_deliveries"]`.
Nothing is lost. The broker redelivers the message, and the row it wrote is rewritten idempotently.

`snapshot()["oldest_pending_age_s"]` is how long each key's oldest queued delivery has waited. Hold
a service's health to it: a healthy process cannot leave work queued for many flush intervals.

Held deliveries stay unacknowledged during transient backoff, so a long database outage can
outlast the broker's `consumer_timeout` (RabbitMQ default 30 minutes) and close the channel.
Set `BatchPolicy.max_hold_s` below that timeout: a delivery held longer than the bound is returned
with `nack(requeue=True)` (never acked, never lost) and reported to `BatchObserver.settled` as
`requeue` / `held_timeout`. The default `None` keeps the unbounded hold, so existing consumers are
unchanged until they opt in.

The hold is counted from `submit()`, because the broker's timer is already running, and it covers
every place a delivery can wait:

- **Waiting for capacity.** A delivery past `max_pending` is not in any queue, so no drain can reach
  it, and during an outage a slot frees only when a hold ends. Each one would wait out the holds
  ahead of it. `submit()` returns it to the broker itself once the hold passes.
- **Queued on a key in backoff.** Nothing is being written, so everything past the hold goes back.
- **Queued on a key that is working.** The hold is checked before every batch of a drain, so a slow
  store cannot hold a delivery for as long as the drain runs. The batch about to be written is
  spared, or a store slower than the hold would return each record just before writing it and
  nothing would ever land. A delivery in that batch can run past the hold by the write and the flush
  slot it waits for, which the bound below allows for.

Set `max_pending` to at least the total prefetch of every channel feeding the engine, which is
prefetch × 4 for a service with a channel per type. The bound holds without it, and it is not what
stops a delivery passing `consumer_timeout`, but every delivery past capacity is then returned
without being offered to the store, and each return spends one of its `max_requeues`. A delivery
that waits for capacity logs one warning per engine, so this shows up the first time it happens.

A returned delivery is still an unwritten record, so it stays in `flush()` and
`snapshot()["pending"]` until a handler submits it again, and `snapshot()["returning"]` shows how
many are out. This has to outlive the drain that released them. A caller waiting on that drain
gets the next one, which starts as the release ends, and a gate that read an empty queue then
would land its end-of-type marker with the records on the broker. Each submit pays off one
return, because a nacked message goes back ahead of the messages behind it. After `RETURN_WINDOW_S`
(30 s) the count clears, so a redelivery that a handler discards cannot block a marker forever. One
narrow case gets past this: if a nack fails because the channel is dead and recovery takes over
30 s, the count clears with the record still on the broker. A
delivery sent to the dead-letter queue is not expected back and does not count, the same as a
rejected poison record.

The hold only acts between writes, so a store that hangs needs its own bound. A paused server
accepts bytes and answers nothing, so a write raises nothing and no driver read timeout applies.
`BatchPolicy.max_write_s` (default `DEFAULT_MAX_WRITE_S`, 120 s) ends the write and counts it as a
transient failure, whatever the classifier says about the `BatchWriteTimeoutError`. A hang never
reaches `max_poison_retries`.

The write runs in its own task and gets `WRITE_CANCEL_GRACE_S` (5 s) to stop once cancelled,
because a timeout inside the write would depend on cancellation finishing. Measured under
`docker pause`, one cancel frees a Neo4j write at once. A PostgreSQL write was still in its rollback
45 s later, and stayed there until the server came back. A write that outlives the grace is left
to finish on its own and counted in `snapshot()["abandoned_writes"]`. Its batch may be written
twice, which sinks already allow for because every delivery is at least once. The connection pool
bounds how many such writes can pile up.

A delivery is settled or back on the broker within `max_hold_s + 2 × (max_write_s +
WRITE_CANCEL_GRACE_S) + flush_interval_s`: one write that started just inside the hold, and one
other key's write it waited behind for a flush slot. That second term is for 4 keys and 2 slots, so
count one more write for each further round of keys a flush slot has to serve. At 1500 s, 120 s, 5 s
and 5 s that is 1755 s, inside RabbitMQ's 1800 s. That figure is for a hung store: a store that is
slow but still answering can reach about 1950 s in a corner that needs every write near 120 s, on
every key, after batches have halved, and the result is the old uncounted consumer cancel with
nothing lost. The event loop has to be running: a blocked loop
stops every timer here, and the broker's keeps going.

Keep `max_write_s` above the longest legitimate write. On lux during a Discogs load the longest
running Neo4j transaction in five samples was 0.47 s, and the longest gap between release flushes in
the last hour of it was 4.3 s. A write that does run past the bound is retried at half the batch
size, so a slow store still makes progress.

### What ends a message that keeps failing

`x-delivery-limit` is not enough on its own. Measured on quorum queues with limit 20 on RabbitMQ
4.3.5 and 4.4.0, and pinned by `tests/test_redelivery_integration.py`:

| How the message came back | `x-delivery-count` | `x-acquired-count` | Dead-lettered by the broker |
| --- | --- | --- | --- |
| `basic.nack(requeue=True)`, also after `basic.cancel` or from `basic.get` | never set | +1 | **Never**: 1,500 deliveries, none |
| `basic.reject(requeue=True)` | +1 | +1 | After the 21st delivery |
| Consumer timeout (`consumer_timeout` or `x-consumer-timeout`) | never set | +1 | **Never**: the broker cancels the consumer and requeues, and the channel stays open |
| Channel closed, connection closed or force-closed, consumer process killed | +1 | +1 | After the 21st delivery |
| Consumer cancelled, then connection closed (service shutdown) | +1 | +1 | After the 21st delivery |
| Broker app restarted with the delivery unsettled | +1 | +1 | Counted the same; 5 cycles measured |

The two counts are separate: after 9 nacks and 20 closes a message showed count 20 and acquired 29,
and dead-lettered with reason `delivery_limit`. A nacked message goes back to the head of the queue,
ahead of messages behind it. Because a service shutdown spends the budget and a nack does not,
leaving a delivery unsettled at shutdown is about avoiding a hot loop, not about saving budget.

So the runtime bounds a nacked message itself, from `x-acquired-count`, which needs no state of its
own and survives a consumer restart. The bound counts deliveries; the time depends on the pace:

| Path | Bound | Failure survived | Persistent failure ends |
| --- | --- | --- | --- |
| `run_delivery` with `OutageBackoff` | `DEFAULT_MAX_REQUEUES`, 500 | About 8.3 hours at the 60 s cap | Within 500 × (60 s + one attempt) |
| `run_delivery` with no wait, or one under `MIN_PACED_WAIT_S` | None by default: pass `max_requeues` | Unbounded unless passed | Never unless passed |
| `AsyncBatchEngine` held deliveries | `BatchPolicy.max_requeues`, opt-in with `max_hold_s` | `max_requeues` × `max_hold_s` | About 8.3 hours at 20 × 1500 s |
| Any other `nack(requeue=True)` site | `requeue_or_dead_letter` | Set by the caller's wait | Set by the caller's wait |

`run_delivery` applies the wait to every requeue, including one the handler returned, and the wait
must wait on every call. The default budget applies only when that call's wait really took at least
`MIN_PACED_WAIT_S` (0.5 s), because a count of instant nacks would dead-letter good records seconds
into an outage: a no-op wait reached 501 deliveries in 0.83 s. An explicit `max_requeues` always
applies. Only the current call is timed, so a conditional wait that sleeps only sometimes can
dead-letter on its first real sleep once its hot nacks have passed the budget. A message failing on a healthy backend
reaches its bound far sooner, because `OutageBackoff` resets on each success. Past the bound the delivery is nacked without requeue, logged at error level, and
reported with the outcome `redelivery_exhausted`, so it lands in the DLQ with reason `rejected`. A
queue with no dead-letter exchange drops it instead.

The engine reads the headers from the delivery it was given, so a callback adapter must expose the
broker's `headers`. Without them `max_requeues` is never reached, and the engine warns once. A bare `nack(requeue=True)` is not
bounded by anything: use `requeue_or_dead_letter`.

`PostgreSQLFailureClassifier` is the shared `FailureClassifier` for PostgreSQL. Connection-class
SQLSTATEs (08, 40, 53, 55, 57, 58, F0) and an `OperationalError` or `InterfaceError` with no
SQLSTATE are transient; any other server-reported `OperationalError` (for example
`ProgramLimitExceeded`, 54000) is deterministic. `AsyncPostgreSQLPool` logs the latter as a
permanent database error, not a connection error.

The delivery lifecycle, the batch engine, and `WriteAdmission` with its `handler()`, `slot()`,
and bounded `drain()` are all present from immutable revision
`d5ea9d5d243d1a55492b3a4af2b9469f8ba81242` onward. `WriteAdmission` first appeared in an
earlier revision, but only this one has the shared loop-owned admission and bounded drain
described above. Consumers pin an immutable revision at or after it, never a moving branch, and
record that revision in their dependency lock.

## Optional capabilities

| Extra | Enables | Required for |
| --- | --- | --- |
| `metrics` | `prometheus-client` | Serving `/metrics` from `HealthServer` |
| `neo4j` | Neo4j driver | Neo4j connection and retry helpers |
| `otel` | OpenTelemetry API, SDK, the OTLP HTTP/protobuf exporter, and the system-metrics instrumentation | Recording and exporting metrics and spans, and the process view |
| `otel-http` | FastAPI and httpx OpenTelemetry instrumentation | Instrumenting inbound and outbound HTTP |
| `postgres` | Psycopg | PostgreSQL pools, query execution, and the `common.identity` alias resolve |
| `rabbitmq` | aio-pika and pika | Async and synchronous broker resilience |
| `all` | Every optional dependency | Development and full validation only |

Consumers should install only the extras they use, for example
`groovemap-runtime[postgres,otel]`. The base package includes structured logging and record
normalization only. No OpenTelemetry package is a base dependency: `common` imports and runs
with none installed, and every instrument is a local no-op until the `otel` extra is present.
That keeps an existing consumer working against its current lockfile, which pins this library's
base dependencies and would otherwise be missing a newly added one at runtime.

## Configuration boundary

The configuration helpers deliberately remain small:

- `common.get_valkey_url()` (also reachable by its older private name
  `_build_valkey_url()`, which services still import, as `_build_amqp_url()` and the other `_build_*` helpers do) reads `VALKEY_HOST`, `VALKEY_PORT`,
  `VALKEY_PASSWORD`, `VALKEY_PASSWORD_FILE` and `VALKEY_DB`. A nonempty
  `VALKEY_PASSWORD_FILE` path wins over `VALKEY_PASSWORD`, an unreadable file fails, and an
  empty password disables authentication. Defaults are `localhost:6379` and database 0.
  `VALKEY_DB` must be an integer in `0..255` (blank means 0); anything else raises
  `ValueError` rather than silently using database 0.
- `POSTGRES_HOST` is a host or `host:port`. A value holding a user name or password (`user:password@host`, with or
  without a port, or `password@host`) raises `ValueError` with advice to use `POSTGRES_USERNAME` and
  `POSTGRES_PASSWORD`, because no host name contains an `@`. A Unix socket directory (leading `/`) and an abstract
  socket (leading `@`) are accepted.
- Errors about a rejected setting show its value, so a typo is easy to find, except where a secret is easily
  pasted: `POSTGRES_HOST` (its port part included), `VALKEY_TLS_KEY_FILE` and every `<VAR>_FILE`. Those name the
  setting and what it must hold, and say that the value is not shown.
- With `VALKEY_TLS` true (`true`/`1`/`yes`/`on`), `get_valkey_url()` returns a `valkeys://` URL
  carrying `ssl_cert_reqs=required`, `ssl_check_hostname=true` and, when set, `ssl_ca_certs`
  (`VALKEY_TLS_CA_FILE`), `ssl_certfile` / `ssl_keyfile` (`VALKEY_TLS_CERT_FILE` /
  `VALKEY_TLS_KEY_FILE`, both or neither). valkey-py defaults `ssl_check_hostname` to off, so it
  is always emitted; only an explicit `VALKEY_TLS_VERIFY_HOSTNAME=false` disables it. Missing
  files raise `ValueError`. `VALKEY_TLS` and `VALKEY_TLS_VERIFY_HOSTNAME` accept only `true`/`1`/`yes`/`on` or `false`/`0`/`no`/`off` (case-insensitive); any other value raises `ValueError`, so a typo never falls back to plaintext.
- `valkey_key(*parts)` returns the configured prefix plus the parts joined by `:`, and
  `valkey_pattern(pattern)` prefixes a SCAN/KEYS glob so a sweep cannot leave the namespace.
  Use both for every key a service writes, reads, deletes or scans, for example
  `valkey.setex(valkey_key("revoked:jti", jti), ttl, "1")` and
  `valkey.scan(cursor, match=valkey_pattern("insights:g*"))`. The helpers are plain string
  functions, not a client wrapper, so they work with any client, pipeline or script, and the
  call site still shows the exact key. Keys read from SCAN results already include the
  prefix; do not prefix them again.
- `VALKEY_KEY_PREFIX` sets the namespace. Unset means `groovemap:`; a trailing `:` is added
  if missing; an explicitly empty value disables prefixing. Only letters, digits and
  `_-.:` are accepted, because the prefix is embedded in glob patterns and `*?[]\` would
  widen a scan. `valkey_key_prefix()` returns the resolved value.

  Default decision: `groovemap:` is on by default, including for dedicated stacks, so that
  a stack moved onto a shared Valkey never collides with another application (Discogsography
  uses the same key lineage, for example `discogs:oauth:state:`). Most keys are TTL caches
  that repopulate. Switching an existing deployment to prefixed keys strands long-lived
  state under the old names: `revoked:jti:*` (a revoked token becomes valid again until it
  expires), `password_changed:*`, `2fa_challenge:*`, in-flight OAuth state, and the
  insights generation counter. A service adopting these helpers on an already-running
  stack should either set `VALKEY_KEY_PREFIX=` (empty) to keep its current keys, or accept
  the window and roll out at a quiet moment. Fresh and shared-instance deployments need no
  action.

- `parse_postgres_host_port(value, default_port=5432)` parses host, embedded-port, and IPv6
  forms without reading application settings.
- `neo4j_security_kwargs()` maps `NEO4J_TLS_ENABLED` and `NEO4J_TLS_VERIFY` to Neo4j driver
  security options. Both accept true/1/yes/on or false/0/no/off; any other value raises
  `ValueError`. Verification defaults to enabled whenever TLS is enabled.
- `setup_logging(service_name, level=None, log_file=None)` configures JSON logs and binds
  `service` plus `ENVIRONMENT` context. These process deployment fields are added by every JSON
  writer, so records emitted from fresh threads and async tasks keep them even though request
  context variables do not cross those boundaries. They are authoritative when an individual
  log call supplies colliding field names. `level` takes precedence over `LOG_LEVEL`; an invalid
  value falls back to `INFO` and emits a warning. `ENVIRONMENT` is bound as log context only —
  it does **not** select verbosity. A deployment that never sets `ENVIRONMENT` logs
  `"environment":"development"` at whatever level `LOG_LEVEL` resolves to (`INFO` by default);
  that value is cosmetic and is not evidence of a debug-verbosity logging path. Verbosity is
  controlled exclusively by `LOG_LEVEL` (or the `level` argument).
- Each record is serialized by `json_serializer` (older name `orjson_serializer`) with
  meteorjson: compact, keys sorted, non-ASCII written as UTF-8, NaN and infinity as
  `null`, dates and times as ISO 8601, enums by value, dataclasses as objects, exceptions as
  `"Type: message"` and anything else by `str()`. The runtime does not depend on orjson.
- **meteorjson is a temporary fork, and its maintenance ends on 2027-05-31.** Trail of Bits
  published it as a stopgap for the orjson 3.13.0 heap-overflow advisories (PYSEC-2026-4403 to
  PYSEC-2026-4406) and commits to a six-month maintenance window. Every log record passes through
  it, so before that date the runtime must leave it: move to orjson once a release fixes those
  advisories, or to the standard library `json` (slower, same output once sorted keys, compact
  separators, `ensure_ascii=False` and the `null` for NaN and infinity are set). The dependency
  has no fixed cut-off date in `[tool.uv]`: the default seven-day cooldown applies, so a relock
  picks up later meteorjson releases, including security fixes.
  `tests/test_json_security.py::test_meteorjson_is_replaced_before_its_maintenance_ends` fails
  after 2027-04-30 while `meteorjson` is still a dependency, which leaves a month to switch.
- `LOG_FILE` overrides the `log_file` argument when set to a path; `LOG_FILE=` (empty) disables
  file logging entirely. If the log file's directory cannot be created or the file cannot be
  opened (for example `/logs` outside a container), `setup_logging` keeps console logging, skips
  the file handler, and emits exactly one `WARNING` naming the path and the error instead of
  crashing, so services run locally with no manual `/logs` setup.
- The query-profiling log (`common.query_debug`) defaults to `/logs/profiling.log`.
  `PROFILING_LOG_FILE` overrides the path and `PROFILING_LOG_FILE=` (empty) disables the file.
  If it cannot be opened, one `WARNING` is logged and profiling output is discarded instead of
  raising.
- When `log_file` is given, the file sink is a `RotatingFileHandler` (via
  `common.log_rotation.build_rotating_file_handler`), not an unbounded `FileHandler`.
  `LOG_FILE_MAX_BYTES` (default `104857600`, 100 MiB) caps the active file before it rolls
  over, and `LOG_FILE_BACKUP_COUNT` (default `5`) caps the number of retained backups. Both
  read from the environment at handler-construction time, so a deployment tunes them without a
  rebuild; a non-numeric or non-positive override falls back to the default rather than
  disabling the bound. Every consumer that already passes `log_file=...` to `setup_logging`
  (or uses `common.query_debug`'s profiling logger) gets the bounded handler automatically on
  upgrading this package — no consumer-side code change is required.

Consumers own their settings models, required-variable validation, secret acquisition,
deployment defaults, and process lifecycle. The shared
[organization emoji vocabulary](https://github.com/groovemap-music/.github/blob/main/docs/emoji-guide.md)
defines log-message markers; applications should link to that canonical guide instead of a
repository-local `docs/emoji-guide.md` path.

## Health and metrics boundary

`HealthServer(port, health_func, metrics_enabled=False, host="0.0.0.0")` serves:

- `GET /health`: `200` only when `health_func()` returns `{"status": "healthy"}`; otherwise
  `503`. Exceptions are converted to `{"status": "unhealthy", "error": "health_check_failed", "timestamp": ...}`; the exception text goes to the log with URL credentials removed and is never served. The path matches without its query string or a trailing slash, and `HEAD /health` answers with the `GET` status and no body.
- `GET /metrics`: `200` only when `metrics_enabled=True`; otherwise `404`. Enabling this route
  requires the `metrics` extra.
- every other route: `404`.

The consumer owns metric registration, port selection, startup, and shutdown. It must call
`start_background()` and `stop()` as part of its own lifecycle. `stop()` is safe before `start_background()` and when called twice; `start_background()` twice keeps one thread, and after `stop()` it raises `OSError`. `host` defaults to `0.0.0.0` so containers can be checked from outside; pass `127.0.0.1` for a local run. The library does not start a
server during import and does not create application-specific metrics.

## Credentials in log lines

Every log line this library writes about a connection failure goes through
`common.redaction.redact_secrets`: the connect, retry, circuit-breaker, health-check and close
messages of the PostgreSQL, Neo4j and RabbitMQ helpers, their connection URLs, and the tracebacks
`batch` and `delivery` log. Host, port, database, SQLSTATE and the server's own wording are kept.
Spans and metrics carry only the exception type.

Only what the library writes is cleaned. The exception that reaches your code keeps its type and
text, credentials included if the driver put them there, so pass it through `redact_secrets(str(exc))`
or `redacted_exception_chain(exc)` (causes, contexts, notes, group members) before you log it, and
`redacted_traceback(exc)` where you would use `exc_info`. The module docstring of
`common.redaction` lists the forms it cannot recognise safely.

## Telemetry boundary

`setup_telemetry(service_name, *, service_version=None)` installs one process-wide
`MeterProvider` and one process-wide `TracerProvider`, both built from the same resource, and
returns the meter provider. The telemetry lifecycle owns those providers and its per-event-loop
monitor tasks; `shutdown_telemetry(timeout_s=5.0)` cancels the monitors, then force-flushes and
shuts both providers down. `get_meter(name, version=None)` returns a meter for registering instruments and
`get_tracer(name, version=None)` returns a tracer for opening spans. The library configures
transport, resource, sampler, and propagator. Runtime and resilience instruments documented
below are library-owned; application-domain metrics and spans remain consumer-owned.

Both signals are pushed over OTLP HTTP/protobuf. The endpoint is logged without its user name, password and
query string, in the startup lines and in the exporters' own failure messages. The runtime never
exposes a Prometheus scrape endpoint for OpenTelemetry metrics, and reads only standard OpenTelemetry environment
variables:

| Variable | Meaning | Default |
| --- | --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Collector base URL, for example `http://otel-collector:4318` | unset, which disables export |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | Metrics-only endpoint override | falls back to `OTEL_EXPORTER_OTLP_ENDPOINT` |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Traces-only endpoint override | falls back to `OTEL_EXPORTER_OTLP_ENDPOINT` |
| `OTEL_METRICS_EXPORTER` | `otlp` or `none` | `otlp` |
| `OTEL_TRACES_EXPORTER` | `otlp` or `none` | `otlp` |
| `OTEL_TRACES_SAMPLER` | Sampler name the SDK understands | `parentbased_traceidratio` |
| `OTEL_TRACES_SAMPLER_ARG` | Sampling ratio for the ratio samplers | `1.0` |
| `OTEL_SDK_DISABLED` | `true` makes the SDK itself a no-op, so nothing is recorded even when an endpoint is set | `false` |
| `OTEL_METRIC_EXPORT_INTERVAL` | Push interval in milliseconds | SDK default |
| `OTEL_SERVICE_NAME` | `service.name`, overriding the `service_name` argument | the `service_name` argument |
| `OTEL_RESOURCE_ATTRIBUTES` | Extra resource attributes, for example `service.namespace=groovemap,deployment.environment.name=dev` | empty |

Behavior the consumer can rely on:

- Telemetry never fails startup. A missing endpoint, `OTEL_METRICS_EXPORTER=none`,
  `OTEL_TRACES_EXPORTER=none`, an absent `otel` extra, or a malformed configuration all fall
  back to a no-op provider for the affected signal and log one line instead of raising. Without
  the extra the fallback is a local stand-in, so nothing in `common` requires an
  `opentelemetry` package to be installed at all.
- The two signals are independent. Metrics can export while tracing is off and the other way
  round; only the endpoint is shared.
- `setup_telemetry` is idempotent. A second call returns the providers the first installed
  without building a second exporter.
- Environment wins over code. `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES` override the
  `service.name` and `service.version` the bootstrap derives from its arguments.
- `service_version` defaults to the version of an installed distribution named `service_name`;
  a service whose deployment name differs from its distribution name should pass it
  explicitly, and the attribute is omitted when neither resolves.
- Export temporality is cumulative, so a Prometheus-backed collector reads counters correctly.
- One-shot processes must call `shutdown_telemetry` before exiting or the periodic metric reader
  and the batch span processor drop everything recorded since their last push. Spans are flushed
  and shut down before metrics, so a process that dies mid-shutdown loses the cheaper signal. It
  is safe without a prior `setup_telemetry`, safe to call twice, and never raises.

### Tracing boundary

Spans go to the same collector over OTLP HTTP/protobuf through a `BatchSpanProcessor`. Tracing
is configured entirely from the environment variables above, so a service turns it on by
setting an endpoint and nothing else.

- The sampler is the SDK's env-configured sampler. The bootstrap defaults `OTEL_TRACES_SAMPLER`
  to `parentbased_traceidratio` and `OTEL_TRACES_SAMPLER_ARG` to `1.0`, so a deployment only
  ever sets the ratio: dev keeps `1.0`, production turns it down. An operator value always wins,
  and a blank value counts as unset. A ratio of `0` drops root spans while a sampled parent
  still keeps its children, so a trace that starts upstream stays whole.
- The global propagator is W3C TraceContext plus baggage. `OTEL_PROPAGATORS` still wins when an
  operator sets it.
- `get_tracer(name, version=None)` returns a tracer from the installed provider, or a no-op
  tracer before `setup_telemetry` and without the `otel` extra.
- `inject_headers(headers)` writes `traceparent` and `tracestate` into a mutable header mapping
  and returns it; `extract_context(headers)` reads them back and returns a context to pass as
  `start_as_current_span(..., context=...)`, or `None` when the headers carry no readable
  context. Both accept `str` and `bytes` values, so an AMQP header dict round-trips unchanged,
  and both are no-ops without the extra. A malformed `traceparent` starts a new trace rather
  than failing the message that delivered it.

Span names are low-cardinality by construction and follow the GrooveMap OpenTelemetry
conventions:

| Span | Name | Kind |
| --- | --- | --- |
| HTTP server and client | from the instrumentors, route-templated | `SERVER`, `CLIENT` |
| Database operation | `{db.operation.name} {db.system.name}` | `CLIENT` |
| Broker publish | `publish {messaging.destination.name}` | `PRODUCER` |
| Broker consume | `process {messaging.destination.name}` | `CONSUMER` |
| Batch flush | `flush {store} {entity}` | `INTERNAL` |

Attribute values come from the same closed sets the metric attributes use. A span never carries
a statement, an id, a file name, or free text, and an error sets status `ERROR` with `error.type`
only. Span metrics (call counts and duration per span name) are derived by the collector, never
emitted by a service.

### HTTP instrumentation

`instrument_fastapi_app(app, *, excluded_urls="health,ready,metrics")` emits
`http.server.request.duration` with `http.route` and `http.response.status_code`, and a `SERVER`
span per request. The route is the templated path (`/artists/{artist_id}`), never the raw one,
so both the attribute and the span name stay low-cardinality; `/health` and `/ready` are
excluded by default because probes would otherwise dominate the histogram.

`instrument_httpx(client=None)` emits `http.client.request.duration` with `server.address` and
the response status code, and a `CLIENT` span per request that writes `traceparent` onto the
outbound request. Pass a client to instrument only that client, or nothing to instrument every
httpx client in the process.

Both need the `otel-http` extra. Without it each returns `False` after logging one line, so a
service that has not installed the extra still starts and serves normally. Both return `True`
when instrumentation was applied. Call them after `setup_telemetry` so they bind to the
configured providers; spans appear only once a `TracerProvider` is live.

Both default `OTEL_SEMCONV_STABILITY_OPT_IN` to `http` before the first instrumentation
initializes. The contrib packages otherwise emit the pre-stable names (`http.server.duration`
in milliseconds). An operator value wins; a blank value counts as unset.

### Runtime metrics

`setup_telemetry` also installs `opentelemetry-instrumentation-system-metrics` with a
process-scoped configuration, so every service reports its own CPU, memory, threads, file
descriptors, and garbage collection without writing a line. No `system.*` host metric is
collected: a host is scraped once by node-exporter, and a service reporting host numbers would
multiply them by however many containers share the machine.

These are the instrument names the pinned instrumentor version emits, and the Prometheus names
the collector's remote-write translation produces from them. The deployment metric catalog
copies this list, so change it here first.

| Instrument | Kind, unit | Attributes | Prometheus name |
| --- | --- | --- | --- |
| `process.cpu.time` | observable counter, seconds | `type` (`user`, `system`) | `process_cpu_time_seconds_total` |
| `process.cpu.utilization` | observable gauge, ratio | none | `process_cpu_utilization_ratio` |
| `process.memory.usage` | observable up-down counter, bytes | none | `process_memory_usage_bytes` |
| `process.memory.virtual` | observable up-down counter, bytes | none | `process_memory_virtual_bytes` |
| `process.thread.count` | observable up-down counter | none | `process_thread_count` |
| `process.open_file_descriptor.count` | observable up-down counter | none | `process_open_file_descriptor_count` |
| `process.context_switches` | observable counter | `type` (`involuntary`, `voluntary`) | `process_context_switches_total` |
| `cpython.gc.collections` | observable counter, collections | `generation`, `cpython.gc.generation` | `cpython_gc_collections_total` |
| `groovemap.runtime.event_loop.lag` | histogram, seconds | none | `groovemap_runtime_event_loop_lag_seconds` |

Two of them are platform-conditional and simply absent where the interpreter or the operating
system cannot supply them: `process.open_file_descriptor.count` is not emitted on Windows, and
the `cpython.gc.*` instruments are not emitted on PyPy. Instruments are registered against the
configured provider only, so a service with no endpoint pays nothing.

`start_event_loop_monitor(interval_s=1.0)` starts the one runtime signal no library provides.
It samples how much longer each `interval_s` sleep actually took, which is the time the loop
could not run a ready callback, and records it into `groovemap.runtime.event_loop.lag` with
explicit seconds-scale boundaries from 0.1 ms to five seconds. Call it from the service's running
loop after `setup_telemetry`. It returns the sampling task, or `None` when there is nothing to
sample into: before `setup_telemetry`, with metrics export off, without the `otel` extra, or
outside a running loop. It is idempotent per loop, never raises, and `shutdown_telemetry`
cancels it.

### Metrics the wrappers emit for free

Once a service calls `setup_telemetry`, the resilience wrappers it already uses report these
without any further code. Instruments are built lazily, so a service that never configures an
endpoint pays only for one no-op instrument per metric.

| Metric | Instrument | Attributes | Emitted by |
| --- | --- | --- | --- |
| `db.client.operation.duration` | histogram, seconds | `db.system.name`, `db.operation.name`, `error.type` on failure | PostgreSQL pools, Neo4j drivers, `execute_sql` |
| `groovemap.pipeline.reconnects` | counter | `system` | every resilient connection wrapper, on each reconnect |
| `groovemap.pipeline.circuit_breaker.state` | observable gauge | `system` | every live `CircuitBreaker`; 0 closed, 1 half-open, 2 open |
| `messaging.client.consumed.messages` | counter | `messaging.system`, `messaging.destination.name`, `messaging.operation.name`, `error.type` on failure | `process_message_with_retry` |
| `messaging.client.sent.messages` | counter | same, with `messaging.operation.name` `send` | the RabbitMQ wrappers' `publish` |
| `messaging.client.operation.duration` | histogram, seconds | same as the message counters | `process_message_with_retry` and `publish` |

`db.operation.name` is a short verb (`session`, `execute`). SQL and Cypher text, record ids, and
hostnames are never attribute values. `CircuitBreakerConfig` takes an optional `system` label for
the gauge; it defaults to the lowercased breaker `name`, so name a breaker after its backing
system or set `system` explicitly. `ResilientConnection` and `AsyncResilientConnection` take the
same optional `system` keyword for the reconnect counter.

### Spans the wrappers emit for free

The same choke points open spans once a `TracerProvider` is live. Nothing else in a service has
to change, and with tracing off every one of them is a no-op.

| Span | Kind | Attributes | Opened by |
| --- | --- | --- | --- |
| `{db.operation.name} {db.system.name}` | `CLIENT` | `db.system.name`, `db.operation.name`, `error.type` on failure | PostgreSQL pools, Neo4j drivers, `execute_sql` |
| `publish {destination}` | `PRODUCER` | `messaging.system`, `messaging.destination.name`, `messaging.operation.name` | the RabbitMQ wrappers' `publish` |
| `process {destination}` | `CONSUMER` | the same three, plus `groovemap.pipeline.retry.count` after a retry | `process_message_with_retry` |
| `flush {store} {entity}` | `INTERNAL` | `db.system.name`, `groovemap.entity` | `flush_span`, in a consumer's batch flush |

The destination is the exchange name, or the routing key when publishing through the default
exchange. Both are configuration, never a per-message value, so the span name stays
low-cardinality. A statement is never attached to a span, and a failure sets status `ERROR` with
`error.type` only: no message, no stack trace, no span event carrying a payload.

`ResilientRabbitMQConnection.publish(routing_key, body, *, exchange="", properties=None,
mandatory=False)` and `AsyncResilientRabbitMQ.publish(message, routing_key, *, exchange=None)`
inject `traceparent` and `tracestate` into the outbound message headers, and
`process_message_with_retry` extracts them, which is what puts an extractor's publish and a
consumer's processing in one trace. The synchronous path copies the `BasicProperties` it is
given before injecting, so a publisher that reuses one properties object does not pin every
later message to the first message's trace.

Retries never nest spans. One delivery is one `process` span however many attempts it took, and
the attempts are reported as `groovemap.pipeline.retry.count`, an integer, and only when there
was more than one.

`flush_span(store, entity, links=None)` is for a consumer's batch flush. Pass the span contexts
of the messages in the batch — `span.get_span_context()` from each delivery, or ready-made
`Link` objects — and at most 64 are attached, because a batch of ten thousand rows would
otherwise carry ten thousand links into the collector.

## Resilient connection ownership

`ResilientConnection` and `AsyncResilientConnection` own every connection their factory creates.
Callers borrow the current connection; they do not close it, and the `resilient_connection` and
`async_resilient_connection` context managers deliberately leave it open when the borrowing
scope exits. The manager's `close()` method is the lifecycle boundary that closes the active
connection. A candidate that fails its first health check is also closed before the retry.

The asynchronous manager additionally protects in-flight borrowers during replacement. It trusts
a successful probe for `health_check_ttl`, requires `unhealthy_threshold` consecutive failed
probes, detaches the unhealthy handle immediately, and waits `close_grace_period` before closing
it. Concurrent callers share one reconnect task; after that task exhausts its retries,
`reconnect_cooldown` makes new callers fail fast instead of starting identical retry storms.
Explicit `close()` cancels a reconnect in progress and immediately closes both the active and any
grace-period connections.

```mermaid
flowchart LR
    Borrower[Caller borrows handle] --> Probe{Health accepted?}
    Probe -- yes --> Active[Manager-owned active connection]
    Probe -- threshold reached --> Detached[Detach unhealthy connection]
    Detached --> Shared[One shared reconnect task]
    Shared --> Active
    Detached --> Grace[Grace period for in-flight borrowers]
    Grace --> Closed[Manager closes old connection]
    Active -->|explicit manager close| Closed
    Grace -->|explicit manager close skips delay| Closed
```

## Media taxonomy boundary

The canonical media vocabulary that [ADR 0007 in the `design`
repository](https://github.com/groovemap-music/design/blob/main/docs/adr/0007-canonical-media-taxonomy.md)
makes authoritative is vendored into this distribution as package data, and `common.media` is
the single Python mapper every GrooveMap service shares. The two Rust producers carry their own
mappers; all three are held to the design repository's conformance fixtures, which this
repository re-runs in `tests/test_media.py`, so the same input yields the same block everywhere.

- `map_discogs_formats(formats)` maps a Discogs `formats` list. Both provider shapes are
  accepted: the normalized releases-event shape, whose descriptions arrive as
  `{"description": [...]}` or as a bare string, and the Discogs API shape, whose `descriptions`
  is already a flat list.
- `flatten_descriptions(descriptions)` flattens either provider description shape — the
  normalized `{"description": [...]}` (or bare-string) form, or the Discogs API's already-flat
  list — into a plain list of strings. `map_discogs_formats` uses it internally, and consumers
  that need to inspect a raw provider `descriptions` value on its own (outside a full format
  entry) can call it directly.
- `map_musicbrainz_release(release)` maps a MusicBrainz release: its `media` entries (`format`,
  `position`, `track_count`), `status`, `packaging`, and `release_group` primary and secondary
  types.
- `legacy_format_names_to_media(names)` derives a best-effort block from a flat list of raw
  Discogs format names such as `["Vinyl", "LP", "Album"]`, for events and stored records that
  predate the canonical block. A name the vocabulary knows as a format name opens a format
  entry; every other name is a description of the entry that precedes it, and names before the
  first format name attach to it. Prefer `map_discogs_formats` whenever the raw structure
  survives.
- `families_of(media_block)` returns the sorted, unique family ids a block covers.
- `family_ids()` and `medium_ids()` return the closed id sets, in vocabulary order, for
  validating a caller-supplied media filter. `medium_label(medium_id)` returns a medium's
  human-readable label and raises `KeyError` for an unknown id.

Every mapper returns a plain JSON-ready `dict` of `dict`, `list`, `str`, number, and `None`, so
the block can be attached to an event or written to a JSONB column without a serializer. The
mappers read only the standard library, so they add nothing to the base install. Malformed
input is skipped rather than raised on, and any raw value the vocabulary does not recognize is
preserved under `unmapped` rather than dropped.

Ordering is fixed by the ADR because independent implementations must agree byte for byte:
`items` follow source order, `source.descriptions` are kept as received, and every other list
is sorted and de-duplicated. The first value wins for scalar release facts. Every field is
always present, holding `null` or an empty list when unknown.

`common.agent_tools.schemas` carries the same shape as `MediaBlock`, `MediaItem`, `MediaSource`,
and `MediaUnmapped` typed dictionaries for consumers that want the block statically checked.

## Identity boundary

[ADR 0009 in the `design`
repository](https://github.com/groovemap-music/design/blob/main/docs/adr/0009-native-identity-and-provider-aliases.md)
mints a native UUID version 7 for every GrooveMap entity and demotes provider identifiers to
evidence in a single `provider_aliases` table. Both SQL loaders and `catalog-api` need the same
lookup-or-create, so `common.identity` is the one implementation, reading the identity
vocabulary vendored into this distribution as package data.

- `entity_kinds()`, `catalog_kinds()`, `providers()`, and `alias_sources()` return the closed
  sets as tuples in vocabulary order. `catalog_kinds()` is the subset minted through
  `catalog_items` — `release`, `master`, `artist`, and `label`. `is_valid_entity_kind(kind)`,
  `is_valid_provider(provider)`, and `is_valid_alias_source(source)` answer membership.
- `new_id()` mints a native identifier: a UUID version 7, the same format the database's
  `uuidv7()` column default produces.
- `AliasRef(provider, entity_kind, external_id)` is one provider identifier, keyed exactly as
  the alias table's partial unique index keys it. Construction is the validation point: a value
  outside a closed set, or an empty `external_id`, raises `ValueError` there, so no malformed
  ref can reach a statement. `external_id` is a string because the column is `TEXT`.
- `resolve_aliases(conn, refs, *, source="catalog", confidence=1.0)` resolves a batch to native
  ids and mints a catalog item for every miss whose kind is a catalog kind. A miss on any other
  kind is returned absent, because `catalog-api` mints those entities itself.
- `attach_aliases(conn, mapping, *, source="catalog", confidence=1.0)` attaches provider
  identifiers to native ids that are already known, which is how a second catalog joins an item
  the first one minted. The existing alias always wins: when one is already present the returned
  id is that alias's, not the supplied one, so nothing is overwritten.

Both resolve functions cost three round trips regardless of batch size. They pass the batch as
array parameters rather than looping, so a hundred-row loader transaction stays one `SELECT`,
one `INSERT ... ON CONFLICT DO NOTHING` against the partial unique index on
`(provider, entity_kind, external_id) WHERE valid_to IS NULL`, and one re-`SELECT` for anything
a concurrent writer won. A catalog item minted for a ref that lost such a race is deleted in the
same pass, so a race leaves no orphan. Both return only the refs that resolved.

Both run inside the **caller's** transaction, on the **caller's** connection, and open no
SAVEPOINT: the loaders own their transaction boundaries, and a nested rollback point would
change their failure semantics.

Only `resolve_aliases` and `attach_aliases` need Psycopg, to hold the connection they act on.
It is imported here under `TYPE_CHECKING` only, so `import common.identity` succeeds with the
base install and the vocabulary accessors and `new_id()` work there; install the `postgres`
extra to have a connection to pass to either of the two resolve functions.

## Event boundary

[ADR 0010 in the `design`
repository](https://github.com/groovemap-music/design/blob/main/docs/adr/0010-first-party-events-consent-and-deletion.md)
adds two append-only tables in an `activity` schema and publishes a JSON Schema for each
envelope. Both schemas and the closed version 1 event-type vocabulary are vendored into this
distribution as package data, and `common.events` is the shared Python model.

- `event_types()`, `surfaces()`, and `consent_purposes()` return the closed sets as tuples in
  vocabulary order; `is_valid_event_type(event_type)` answers membership.
  `payload_schema_for(event_type)` returns a read-only view of that type's payload sub-schema,
  which still references the vendored document's `$defs`.
- `Event` and `Impression` are frozen dataclasses carrying every column of their table.
  `to_row()` returns the row keyed by column name, ready to insert; `from_mapping(document)`
  validates a decoded wire document and builds the model from it.
- `validate_event(document)` and `validate_impression(document)` check a document against the
  published contract and raise `EventValidationError` naming the first field that failed. Values
  may be JSON scalars, as a decoded document carries them, or the native `UUID` and `datetime`
  objects `to_row()` produces.
- `new_event(...)` and `new_impression(...)` mint a validated model, stamping the id, the event
  type's schema version, and `recorded_at`. `producer`, `consent_purposes`, and
  `idempotency_key` are explicit, because none of the three has a safe default: the first names
  which service wrote the row, the second is the consent snapshot the row is interpreted under
  later, and a generated idempotency key would defeat the retry safety it exists for.

The validation is the standard library only, so no schema library enters this distribution's
base dependencies and a consumer pinned to an older lockfile keeps resolving. What keeps it
honest is `tests/test_events.py`, which validates all twenty-seven vendored fixtures against the
vendored JSON Schemas with `jsonschema` — a development dependency — and asserts the standard
library validator returns the same verdict on every one, including the four fixtures the design
publishes as invalid. The Python model therefore cannot drift from the published schema without
a failing test.

`Impression` carries two fields the published envelope does not: `recorded_at` and
`consent_purposes`. Both are columns of the landed `activity.impressions` table, the second
`NOT NULL`, so a row cannot be written without them while the wire envelope leaves them to the
writer. They are optional on the way in and always present in `to_row()`.

## Identifier boundary

[ADR 0011 in the `design`
repository](https://github.com/groovemap-music/design/blob/main/docs/adr/0011-catalog-identifiers-and-manufacturing-credits.md)
adds two additive blocks to a release: `identifiers` carries every catalogue identifier a
provider published, and `companies` carries the manufacturing and rights credits. Both
vocabularies and both block schemas are vendored into this distribution as package data, and
`common.identifiers` is the shared Python contract the two SQL loaders and `catalog-api` hold
each other to.

- `identifier_types()` and `company_role_categories()` return the closed version 1 sets as
  tuples in vocabulary order — seven identifier types and nine role categories.
  `alias_identifier_types()` is the subset of identifier types that mints a provider alias:
  `barcode`, `catalog_number`, and `matrix_runout`, minting into the `barcode`,
  `catalog_number`, and `matrix` provider namespaces respectively. Every other type is evidence
  carried on the block: a label code or a rights society identifies an organisation rather than
  the release, and an ASIN names a retailer's listing rather than the edition.
- `validate_identifiers_block(block)` and `validate_companies_block(block)` check a decoded
  block against the published contract and raise `IdentifierValidationError` naming the first
  field that failed, with its path inside the block such as `items[1].source.field`.
  Identifier items accept `discogs` or `musicbrainz` as their source provider, including the
  MusicBrainz `barcode` and `label-info[].catalog-number` source fields. Company items remain
  Discogs-only. The identifier schema permits any of its declared source fields with either
  provider; validation does not impose a provider-field pairing beyond that schema.
- `alias_refs_for_release(block, entity_kind="release")` returns the `AliasRef` list an
  identifiers block mints, ready to pass to `attach_aliases` with the native id the release
  resolved to. The block is validated first, so aliases cannot be minted out of a malformed
  block.

The alias value is normalized once, here, as the vocabulary's `alias_namespaces` declare it: a
barcode keeps its ASCII digits only, so printed grouping spaces and hyphens do not change
identity; a catalogue number is trimmed, has every run of whitespace collapsed to one space, and
is upper-cased, which is how labels print the same number two ways; and a matrix inscription is
trimmed and collapsed but keeps its case, because the characters stamped into the disc are the
evidence. Two items that normalize alike are one ref, and a value that normalizes away to
nothing mints no alias rather than an empty key. Refs keep the block's item order.

The validation is the standard library only, so no schema library enters this distribution's
base dependencies and a consumer pinned to an older lockfile keeps resolving. What keeps it
honest is `tests/test_identifiers.py`, which validates all twenty-two vendored design fixtures — and
a generated mutation of each, covering every structural rule the schemas carry — against the
vendored JSON Schemas with `jsonschema`, a development dependency, and asserts the
standard-library validators return the same verdict every time. The Python contract therefore
cannot drift from the published schema without a failing test.

## Compatibility boundary

See the repository [compatibility and release policy](compatibility-and-releases.md). Public root
imports and their documented behavior are compatibility-controlled; internal modules, private
helpers, deployment defaults, and consumer behavior are not.
