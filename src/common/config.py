"""Reusable configuration primitives, including VALKEY_* store connection settings."""

import dataclasses
import logging
import sys
import warnings
from importlib import import_module
from ipaddress import IPv6Address
from os import getenv
from pathlib import Path
from typing import TYPE_CHECKING, Any, overload
from urllib.parse import quote as _url_quote


if TYPE_CHECKING:
    from collections.abc import Sequence  # pragma: no cover

import meteorjson
import structlog

from common import query_debug
from common.log_rotation import build_rotating_file_handler


logger = structlog.get_logger(__name__)

# Ends the error for a setting where a secret is easily pasted by mistake (POSTGRES_HOST, a private key
# file, <VAR>_FILE). Services log these errors when they stop, and ``redact_secrets`` cannot recognise a
# password with nothing around it. Such an error must not keep an exception that quotes the value as its
# cause or context either. Errors for other settings do show the value, so a typo is easy to find.
_NOT_SHOWN = "The value is not shown because it may hold a secret."


@overload
def get_secret(env_var: str, default: str) -> str: ...  # pragma: no cover


@overload
def get_secret(env_var: str, default: None = None) -> str | None: ...  # pragma: no cover


def get_secret(env_var: str, default: str | None = None) -> str | None:
    """Read a secret from a _FILE path if set, else fall back to env var.

    Supports Docker Compose runtime secrets via the _FILE convention:
    if <VAR>_FILE is set, reads the secret value from that file path.
    Falls back to the plain <VAR> environment variable otherwise.

    An unreadable file raises ``ValueError`` with the operating system's reason. The path is left
    out of the error and its cause, because the secret itself is easily put in <VAR>_FILE.
    """
    file_path = getenv(f"{env_var}_FILE")
    if file_path:
        try:
            return Path(file_path).read_text().strip()
        except OSError as exc:
            cause = OSError(exc.errno, exc.strerror)  # The same error without its filename.
        raise ValueError(
            f"Cannot read secret file for {env_var} ({cause.strerror}). "
            f"{env_var}_FILE must be the path of a readable file, not the secret itself. {_NOT_SHOWN}"
        ) from cause
    return getenv(env_var) if default is None else getenv(env_var, default)


def get_amqp_url() -> str:
    """Build AMQP connection URL from component secrets and environment variables.

    Reads the password via the standard _FILE secret convention (Docker secrets),
    falling back to plain environment variables. The username defaults to ``groovemap``;
    the password has no default.

    Raises:
        ValueError: If ``RABBITMQ_PASSWORD`` and ``RABBITMQ_PASSWORD_FILE`` are unset or
            resolve to an empty value.
    """
    user = get_secret("RABBITMQ_USERNAME", "groovemap")
    password = get_secret("RABBITMQ_PASSWORD")
    if not password:
        raise ValueError("RABBITMQ_PASSWORD is not set: set RABBITMQ_PASSWORD or RABBITMQ_PASSWORD_FILE")
    host = getenv("RABBITMQ_HOST", "rabbitmq")
    port = getenv("RABBITMQ_PORT", "5672")
    return f"amqp://{_url_quote(user, safe='')}:{_url_quote(password, safe='')}@{host}:{port}/%2F"


def get_neo4j_uri() -> str:
    """Build a Neo4j connection URI from environment variables.

    NEO4J_HOST accepts two forms:

    - a bare hostname (e.g. ``"localhost"`` or ``"neo4j"``) — wrapped as
      ``bolt://<host>:<NEO4J_PORT or 7687>``, the historical default.
    - a full connection URI (e.g. ``"neo4j+s://xxxxx.databases.neo4j.io"`` for
      Neo4j Aura) — detected by the presence of a ``scheme://`` prefix and
      passed through unchanged, so routing schemes (``neo4j://``,
      ``neo4j+s://``) and non-default ports are honored as documented.
    """
    host = getenv("NEO4J_HOST", "localhost")
    if "://" in host:
        return host
    port = getenv("NEO4J_PORT", "7687")
    return f"bolt://{host}:{port}"


_MAX_PORT = 65535


def _parse_int(raw: str) -> int | None:
    """Return ``raw`` as an integer, or None so the caller can raise without a context that quotes it."""
    try:
        return int(raw)
    except ValueError:
        return None


def _coerce_port(value: str | None, default_port: int, name: str = "port") -> int:
    """Parse a port string, using default_port when blank and raising ValueError when invalid.

    A set but unusable value (not an integer, or outside ``1..65535``) is an operator error,
    so it fails loudly the way ``VALKEY_DB`` does instead of silently connecting elsewhere.
    """
    raw = (value or "").strip()
    if not raw:
        return default_port
    try:
        port = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None
    if not 1 <= port <= _MAX_PORT:
        raise ValueError(f"{name} must be between 1 and {_MAX_PORT}, got {port}")
    return port


def _is_ipv6(value: str) -> bool:
    try:
        IPv6Address(value)
    except ValueError:
        return False
    return True


def _is_connectable_host(entry: str) -> bool:
    """Return whether one host of a list holding an "@" is a socket, a name or an IPv6 address.

    libpq reads a leading "/" as a Unix socket directory and a leading "@" as an abstract socket;
    only those may contain an "@". A colon outside an IPv6 address is the start of ``user:password``.
    """
    return entry.startswith(("/", "@")) or ("@" not in entry and (":" not in entry or _is_ipv6(entry)))


def _check_postgres_host(host: str, port_str: str = "") -> str:
    """Return ``host``, raising ``ValueError`` when it or the port text holds a user name or password."""
    if "@" in port_str or ("@" in host and not all(_is_connectable_host(entry) for entry in host.split(","))):
        raise ValueError(
            "POSTGRES_HOST contains '@', which a host name cannot hold, so it seems to hold a user name or password. "
            "Set it to the host alone or to host:port, such as db:5432, and put the credentials in "
            f"POSTGRES_USERNAME and POSTGRES_PASSWORD. {_NOT_SHOWN}"
        )
    return host


def _embedded_port(port_str: str, default_port: int) -> int:
    """Parse the port in POSTGRES_HOST without showing it: ``user:password`` puts the password there."""
    if not port_str.strip():
        return default_port
    port = _parse_int(port_str)
    if port is None or not 1 <= port <= _MAX_PORT:
        problem = "it is not a whole number" if port is None else "it is outside that range"
        raise ValueError(f"POSTGRES_HOST port must be an integer between 1 and {_MAX_PORT}, and {problem}. {_NOT_SHOWN}")
    return port


def parse_postgres_host_port(value: str | None, default_port: int = 5432) -> tuple[str, int]:
    """Split a POSTGRES_HOST value into a (host, port) pair.

    POSTGRES_HOST may carry an embedded port (e.g. a PgBouncer pooler configured
    as ``"pgbouncer:6432"``). When a port is embedded it always wins; otherwise
    ``default_port`` (normally POSTGRES_PORT, falling back to 5432) is used. The
    two ports are never concatenated.

    Accepted forms:

    - ``"host"``         -> ``(host, default_port)``
    - ``"host:6432"``    -> ``(host, 6432)``      (embedded port wins)
    - ``"[::1]"``        -> ``("::1", default_port)``
    - ``"[::1]:6432"``   -> ``("::1", 6432)``     (IPv6 in brackets)
    - ``"::1"``          -> ``("::1", default_port)`` (bare IPv6 literal, no port)
    - ``""`` / ``None``  -> ``("localhost", default_port)``

    The host is stripped of surrounding whitespace. An embedded port that is not an integer
    in ``1..65535`` raises ``ValueError``; an empty one (``"host:"``) uses ``default_port``.

    A value holding credentials (``"user:password@host:5432"``, ``"password@host"``) raises
    ``ValueError`` too, because no host name contains an "@". A Unix socket directory (leading
    "/") and an abstract socket (leading "@") are left alone. No error repeats the value.
    """
    raw = (value or "").strip()
    if not raw:
        return "localhost", default_port

    # IPv6 in brackets: "[host]" or "[host]:port"
    if raw.startswith("["):
        end = raw.find("]")
        if end != -1:
            host = raw[1:end].strip()
            rest = raw[end + 1 :]
            if rest.startswith(":") and rest[1:]:
                return _check_postgres_host(host, rest[1:]), _embedded_port(rest[1:], default_port)
            return _check_postgres_host(host), default_port
        # Malformed bracket — fall through and treat the whole value as a host.

    # Bare IPv6 literal (more than one colon, no brackets) — no port to extract.
    if raw.count(":") > 1:
        return _check_postgres_host(raw), default_port

    if ":" in raw:
        host, _, port_str = raw.partition(":")
        return _check_postgres_host(host.strip() or "localhost", port_str), _embedded_port(port_str, default_port)

    return _check_postgres_host(raw), default_port


def _coerce_pool_size(value: str | None, default: int) -> int:
    """Parse a pool-size string to a positive int, falling back to default on anything invalid."""
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):  # fmt: skip
        # Keep the parenthesized form until every consumer's type checker targets Python 3.14.
        return default
    return parsed if parsed >= 1 else default


def resolve_postgres_pool_sizes(default_min: int, default_max: int) -> tuple[int, int]:
    """Resolve ``(min, max)`` PostgreSQL pool sizes from env with budget-aware defaults.

    Every long-lived service shares a single PostgreSQL backend budget (in production
    a PgBouncer pooler in *session* mode pins one backend per client connection for its
    whole lifetime, with a hard per-database cap). The sum of every service's pool
    ``max`` is therefore the deployment's real connection footprint and must stay under
    that cap. Each service ships a conservative per-service default; an operator can
    additionally clamp the whole fleet with the shared ``POSTGRES_POOL_MIN_SIZE`` /
    ``POSTGRES_POOL_MAX_SIZE`` overrides without a code change.

    Values are clamped so ``1 <= min <= max``.
    """
    min_size = _coerce_pool_size(getenv("POSTGRES_POOL_MIN_SIZE"), default_min)
    max_size = _coerce_pool_size(getenv("POSTGRES_POOL_MAX_SIZE"), default_max)
    # Env values are already >= 1; the clamps also hold the contract for caller defaults below 1.
    max_size = max(max_size, 1)
    min_size = max(min(min_size, max_size), 1)
    return min_size, max_size


def get_postgres_hostport() -> str:
    """Build a canonical ``host:port`` connection string for PostgreSQL.

    Reads POSTGRES_HOST (which may embed a port, e.g. ``"pgbouncer:6432"``) and
    POSTGRES_PORT (default 5432). An embedded port in POSTGRES_HOST takes
    precedence over POSTGRES_PORT; the two are never concatenated. IPv6 hosts are
    bracketed so the result round-trips through ``parse_postgres_host_port``.
    """
    default_port = _coerce_port(getenv("POSTGRES_PORT", "5432"), 5432, "POSTGRES_PORT")
    host, port = parse_postgres_host_port(getenv("POSTGRES_HOST", "localhost"), default_port)
    if ":" in host:  # IPv6 literal — bracket it for safe round-tripping.
        return f"[{host}]:{port}"
    return f"{host}:{port}"


DEFAULT_VALKEY_KEY_PREFIX = "groovemap:"
_VALKEY_MAX_DB = 255
_VALKEY_PREFIX_ALLOWED = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.:")


def valkey_db() -> int:
    """Return the Valkey database index from VALKEY_DB (default 0).

    A blank value means the default. Anything that is not an integer in ``0..255`` raises
    ``ValueError`` so a typo fails at startup instead of silently selecting database 0.
    """
    raw = (getenv("VALKEY_DB") or "").strip()
    if not raw:
        return 0
    try:
        db = int(raw)
    except ValueError:
        raise ValueError(f"VALKEY_DB must be an integer, got {raw!r}") from None
    if not 0 <= db <= _VALKEY_MAX_DB:
        raise ValueError(f"VALKEY_DB must be between 0 and {_VALKEY_MAX_DB}, got {db}")
    return db


def valkey_key_prefix() -> str:
    """Return the namespace prepended to every Valkey key, from VALKEY_KEY_PREFIX.

    Unset means ``"groovemap:"``. An explicitly empty value disables prefixing (for a
    dedicated instance, or to keep keys written before prefixes existed). A nonempty value
    may use letters, digits and ``_-.:``; a missing trailing ``:`` is appended. Glob
    characters, whitespace and anything else raise ``ValueError``, because the prefix is
    also embedded in SCAN/KEYS patterns where ``*?[]\\`` would widen the match.
    """
    raw = getenv("VALKEY_KEY_PREFIX")
    if raw is None:
        return DEFAULT_VALKEY_KEY_PREFIX
    if raw == "":
        return ""
    bad = sorted({ch for ch in raw if ch not in _VALKEY_PREFIX_ALLOWED})
    if bad:
        raise ValueError(f"VALKEY_KEY_PREFIX may only contain letters, digits and '_-.:', found {''.join(bad)!r}")
    if raw.strip(":") == "":
        raise ValueError("VALKEY_KEY_PREFIX must contain more than colons")
    return raw if raw.endswith(":") else f"{raw}:"


def valkey_key(*parts: object) -> str:
    """Build a namespaced Valkey key: the configured prefix plus ``parts`` joined by ``:``.

    Each part is converted with ``str``; at least one nonempty part is required.
    """
    if not parts or any(str(part) == "" for part in parts):
        raise ValueError("valkey_key requires at least one part and no empty parts")
    return valkey_key_prefix() + ":".join(str(part) for part in parts)


def valkey_pattern(pattern: str) -> str:
    """Prefix a SCAN/KEYS glob so it can only match keys inside the namespace.

    The prefix is validated glob-free, so the user-supplied ``pattern`` keeps its own
    wildcards while the namespace stays literal.
    """
    if not pattern:
        raise ValueError("valkey_pattern requires a nonempty pattern")
    return valkey_key_prefix() + pattern


_STRICT_TRUE = frozenset({"true", "1", "yes", "on"})
_STRICT_FALSE = frozenset({"false", "0", "no", "off"})


def _strict_bool(name: str, default: bool) -> bool:
    """Parse a security flag strictly: only explicit true/false tokens, else ``ValueError``.

    Accepts true/1/yes/on and false/0/no/off (case-insensitive); unset or blank means
    ``default``. A typo must not silently pick the insecure side.
    """
    raw = (getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in _STRICT_TRUE:
        return True
    if raw in _STRICT_FALSE:
        return False
    raise ValueError(f"{name} must be one of true/1/yes/on or false/0/no/off, got {raw!r}")


_TRUTHY_TOKENS = frozenset({"true", "1", "yes"})


def _is_truthy(value: str | None) -> bool:
    """Return True when ``value`` is an explicit truthy token (permissive enable-flag parsing).

    Private, kept because services import it. Security flags use :func:`_strict_bool` instead, which
    rejects a typo rather than reading it as false.
    """
    return (value or "").strip().lower() in _TRUTHY_TOKENS


def _valkey_tls_file(name: str, *, show_value: bool = True) -> str | None:
    """Return the path in ``name`` if set, requiring it to be an existing file.

    ``show_value=False`` keeps the value out of the error, for a file whose contents are secret.
    """
    raw = (getenv(name) or "").strip()
    if not raw:
        return None
    if not Path(raw).is_file():
        if show_value:
            raise ValueError(f"{name} must point to an existing file, got {raw!r}")
        raise ValueError(f"{name} must be the path of an existing file, not the contents of one. {_NOT_SHOWN}")
    return raw


def valkey_tls_query() -> str:
    """Return the ``valkeys://`` query string for the VALKEY_TLS_* settings ("" when TLS is off).

    ``VALKEY_TLS`` enables TLS and, like ``VALKEY_TLS_VERIFY_HOSTNAME``, accepts only
    true/1/yes/on or false/0/no/off (case-insensitive); unset or blank is the default and any
    other value raises ``ValueError`` so a typo cannot fall back to plaintext. When enabled the server certificate is always required, and its hostname
    is verified unless ``VALKEY_TLS_VERIFY_HOSTNAME`` is explicitly false, because valkey-py's own ``ssl_check_hostname`` default is off.
    ``VALKEY_TLS_CA_FILE`` adds a private CA (unset trusts the system CAs);
    ``VALKEY_TLS_CERT_FILE`` and ``VALKEY_TLS_KEY_FILE`` supply a client certificate and must
    be set together. Configured files must exist, otherwise ``ValueError`` is raised at startup.
    """
    if not _strict_bool("VALKEY_TLS", default=False):
        return ""
    ca_file = _valkey_tls_file("VALKEY_TLS_CA_FILE")
    cert_file = _valkey_tls_file("VALKEY_TLS_CERT_FILE")
    key_file = _valkey_tls_file("VALKEY_TLS_KEY_FILE", show_value=False)
    if (cert_file is None) != (key_file is None):
        raise ValueError("VALKEY_TLS_CERT_FILE and VALKEY_TLS_KEY_FILE must be set together")
    verify_hostname = _strict_bool("VALKEY_TLS_VERIFY_HOSTNAME", default=True)
    if not verify_hostname:
        logger.warning("⚠️ Valkey TLS hostname verification disabled — the certificate chain is verified but the server name is not checked")
    params = {"ssl_cert_reqs": "required", "ssl_check_hostname": "true" if verify_hostname else "false"}
    if ca_file:
        params["ssl_ca_certs"] = ca_file
    if cert_file and key_file:
        params["ssl_certfile"] = cert_file
        params["ssl_keyfile"] = key_file
    return "?" + "&".join(f"{key}={_url_quote(value, safe='')}" for key, value in params.items())


def get_valkey_url() -> str:
    """Build a valkey:// (or, with VALKEY_TLS, valkeys://) URL from VALKEY_* settings.

    Reads VALKEY_HOST/PORT/PASSWORD, PASSWORD_FILE and DB. A nonempty VALKEY_PASSWORD_FILE path
    wins over VALKEY_PASSWORD, and an unreadable file fails rather than falling back. Passwords
    are URL-quoted, absent or empty passwords omit authentication, and the database comes from
    VALKEY_DB (default 0).

    With VALKEY_TLS enabled the scheme becomes ``valkeys://`` and the verification settings
    from :func:`valkey_tls_query` are appended as ``ssl_*`` query parameters, which valkey-py's
    ``from_url`` honors, so existing ``from_url(get_valkey_url())`` callers need no change.
    The plaintext default is unchanged.
    """
    password = get_secret("VALKEY_PASSWORD")
    host = getenv("VALKEY_HOST", "localhost")
    port = getenv("VALKEY_PORT", "6379")
    auth = f":{_url_quote(password, safe='')}@" if password else ""
    tls = valkey_tls_query()
    scheme = "valkeys" if tls else "valkey"
    return f"{scheme}://{auth}{host}:{port}/{valkey_db()}{tls}"


def _build_valkey_url() -> str:
    """Backward-compatible private name for :func:`get_valkey_url`."""
    return get_valkey_url()


def _build_amqp_url() -> str:
    """Backward-compatible private name for :func:`get_amqp_url`."""
    return get_amqp_url()


def _build_neo4j_uri() -> str:
    """Backward-compatible private name for :func:`get_neo4j_uri`."""
    return get_neo4j_uri()


def _build_postgres_connstr() -> str:
    """Backward-compatible private name for :func:`get_postgres_hostport`."""
    return get_postgres_hostport()


def neo4j_security_kwargs() -> dict[str, Any]:
    """Build neo4j driver TLS/security kwargs from NEO4J_TLS_* environment variables.

    Controls Bolt transport encryption for every service's Neo4j driver:

    - TLS disabled (default)      -> {}  (plaintext bolt://, unchanged behavior)
    - enabled, verify (default)   -> encrypted=True + TrustSystemCAs() (verify cert vs system CAs)
    - enabled, verify disabled    -> encrypted=True + TrustAll() (encrypted, identity unverified)

    Both flags are parsed with ``_strict_bool`` like the Valkey TLS flags: true/1/yes/on or
    false/0/no/off (case-insensitive), unset or blank meaning the default (TLS off, verify on).
    Any other value raises ``ValueError``, so a typo can neither leave Bolt in plaintext nor
    turn certificate verification off by accident.
    """
    neo4j = import_module("neo4j")

    if not _strict_bool("NEO4J_TLS_ENABLED", default=False):
        return {}

    if _strict_bool("NEO4J_TLS_VERIFY", default=True):
        logger.info("🛡️ Neo4j Bolt TLS enabled (encrypted, verifying server certificate)")
        return {"encrypted": True, "trusted_certificates": neo4j.TrustSystemCAs()}

    logger.warning(
        "⚠️ Neo4j Bolt TLS enabled WITHOUT certificate verification — traffic is encrypted "
        "but the server identity is not verified (no MITM protection)"
    )
    return {"encrypted": True, "trusted_certificates": neo4j.TrustAll()}


def _json_default(obj: Any) -> Any:
    """Convert the values meteorjson cannot encode itself: exceptions and everything else."""
    if isinstance(obj, Exception):
        return f"{type(obj).__name__}: {obj!s}"
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        # Passed through by OPT_PASSTHROUGH_DATACLASS so the fields are sorted like every other key.
        return dataclasses.asdict(obj)
    return str(obj)


def json_serializer(msg: dict[str, Any], **_kwargs: Any) -> str:
    """Serialize one log record as compact JSON with sorted keys, using meteorjson.

    meteorjson writes dates and times as ISO 8601 strings, UUIDs in canonical form, enums as their
    value and dataclass instances as objects with sorted fields; NaN and infinite floats become ``null`` so every line
    stays valid JSON. ``_json_default`` handles the rest: an exception becomes ``"Type: message"``
    and anything else its ``str()``, so an unexpected field type never stops a record from being
    written.

    meteorjson replaces orjson, whose 3.13.0 release carries open heap-overflow advisories in
    ``orjson.dumps()`` (PYSEC-2026-4403 to PYSEC-2026-4406) with no fixed version.
    It is a temporary fork whose maintenance ends on 2027-05-31; see docs/runtime.md for the exit.
    """
    option = meteorjson.OPT_SORT_KEYS | meteorjson.OPT_PASSTHROUGH_DATACLASS
    return meteorjson.dumps(msg, option=option, default=_json_default).decode("utf-8")


# The serializer's name before it was renamed. Kept so existing imports keep working.
orjson_serializer = json_serializer


def setup_logging(
    service_name: str,
    level: str | None = None,
    log_file: Path | None = None,
) -> None:
    """Set up structured logging configuration with correlation IDs and service context.

    This configures structlog to:
    - Include correlation IDs from contextvars in all log entries
    - Add service-specific context (name, version, environment)
    - Output structured JSON logs to console and optionally to file
    - Support distributed tracing via request IDs

    Args:
        service_name: Name of the service for logging context
        level: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL).
               If None, reads from LOG_LEVEL environment variable, defaults to INFO.
        log_file: Optional file path for logging output. The ``LOG_FILE``
                  environment variable overrides it when set (empty disables file
                  logging). If the file cannot be opened, logging continues on the
                  console with a single warning. File output rotates at
                  ``LOG_FILE_MAX_BYTES`` (100 MiB by default), retaining
                  ``LOG_FILE_BACKUP_COUNT`` backups (5 by default).

    ``ENVIRONMENT`` is emitted as context only; it does not control verbosity.
    ``LOG_LEVEL`` controls verbosity independently. When ``ENVIRONMENT`` is not
    set, its context value defaults to ``development``.
    """

    # Read from environment variable if level not provided, default to INFO
    if level is None:
        level = getenv("LOG_LEVEL", "INFO").upper()

    # Normalize and validate the level name (strip stray whitespace, e.g. from a
    # compose file) and fall back to INFO instead of crashing on an unrecognized
    # value ('TRACE', a typo, trailing punctuation, ...). getattr() is called
    # with an explicit default so an invalid name can never raise AttributeError.
    normalized_level = level.strip().upper()
    resolved_level = getattr(logging, normalized_level, None)
    invalid_level_value: str | None = None
    if not isinstance(resolved_level, int):
        invalid_level_value = level
        resolved_level = logging.INFO

    # Deployment identity belongs to the process, not to the context of the
    # thread/task that happened to configure logging.  Keep binding it below for
    # compatibility with callers that inspect structlog context, and also add it
    # in the writer chain so fresh background threads cannot lose it.
    environment = getenv("ENVIRONMENT", "development")

    def add_deployment_context(
        _logger: Any,
        _method_name: str,
        event_dict: dict[str, Any],
    ) -> dict[str, Any]:
        """Apply authoritative process deployment fields to every record."""
        event_dict["service"] = service_name
        event_dict["environment"] = environment
        return event_dict

    # Configure structlog processors
    timestamper = structlog.processors.TimeStamper(fmt="iso", utc=True)

    shared_processors: Sequence[Any] = [
        # Merge contextvars (correlation IDs, request context) into log entries
        structlog.contextvars.merge_contextvars,
        add_deployment_context,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.PositionalArgumentsFormatter(),
        timestamper,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.CallsiteParameterAdder(
            parameters=[structlog.processors.CallsiteParameter.LINENO],
            additional_ignores=["structlog"],
        ),
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Bind service-specific context that will be included in all log entries
    structlog.contextvars.bind_contextvars(
        service=service_name,
        environment=environment,
    )

    # Set up standard logging handlers
    handlers: list[logging.Handler] = []

    # Console handler with JSON output
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared_processors,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.dict_tracebacks,
                structlog.processors.JSONRenderer(serializer=json_serializer),
            ],
        )
    )
    handlers.append(console_handler)

    # File handler: LOG_FILE overrides the argument ("" disables file logging).
    # An unusable path degrades to console-only with one warning, never a crash.
    log_file_env = getenv("LOG_FILE")
    if log_file_env is not None:
        log_file = Path(log_file_env.strip()) if log_file_env.strip() else None
    file_handler_failure: tuple[Path, OSError] | None = None
    if log_file:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = build_rotating_file_handler(log_file)
        except OSError as exc:
            file_handler_failure = (log_file, exc)
        else:
            file_handler.setFormatter(
                structlog.stdlib.ProcessorFormatter(
                    foreign_pre_chain=shared_processors,
                    processors=[
                        structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                        structlog.processors.dict_tracebacks,
                        structlog.processors.JSONRenderer(serializer=json_serializer),
                    ],
                )
            )
            handlers.append(file_handler)

    # Configure root logger
    logging.basicConfig(
        level=resolved_level,
        handlers=handlers,
        force=True,
    )

    if invalid_level_value is not None:
        logging.getLogger(__name__).warning(
            "⚠️ Unrecognized LOG_LEVEL %r; falling back to INFO",
            invalid_level_value,
        )

    if file_handler_failure is not None:
        logging.getLogger(__name__).warning(
            "⚠️ Cannot write log file %s (%s); continuing with console logging only",
            file_handler_failure[0],
            file_handler_failure[1],
        )

    # Suppress verbose pika logs
    logging.getLogger("pika").setLevel(logging.WARNING)
    logging.getLogger("pika.adapters").setLevel(logging.WARNING)
    logging.getLogger("pika.adapters.utils.io_services_utils").setLevel(logging.WARNING)
    logging.getLogger("pika.adapters.utils.connection_workflow").setLevel(logging.WARNING)
    logging.getLogger("pika.adapters.blocking_connection").setLevel(logging.WARNING)
    logging.getLogger("pika.connection").setLevel(logging.WARNING)

    # Suppress Neo4j schema warnings (unknown labels/relationships)
    # These warnings appear when database is empty or being populated
    # and don't indicate actual errors in the code
    logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)
    logging.getLogger("neo4j").setLevel(logging.ERROR)  # Suppress all Neo4j warnings, keep errors

    # Suppress Neo4j Python warnings about single record results
    # This is expected behavior when using OPTIONAL MATCH patterns
    warnings.filterwarnings("ignore", message="Expected a result with a single record", category=UserWarning, module="neo4j")

    # Get structured logger
    log = structlog.get_logger()
    log.info("✅ Logging configured for service", service=service_name)

    # Warn if database profiling is active
    if query_debug.is_db_profiling():
        log.warning(
            "⚠️ Database profiling enabled — PROFILE/EXPLAIN plans will be logged for Cypher and SQL queries",
            db_profiling=True,
        )
