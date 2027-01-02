"""Remove credentials from text that is about to be logged.

Connection errors often quote the connection string they failed on. ``redact_secrets`` removes
what an operator never needs (passwords, tokens, URL user-info) and keeps what they do (scheme,
host, port, database name). It errs toward removing too much: when a URL cannot be split safely,
everything up to the last ``@`` of that whitespace-delimited token goes.

Forms it recognises: URL user-info (including a password holding ``/``, ``@``, ``#``, ``?`` or a
space), ``key=value`` and ``key: value`` for names such as ``password``, ``PGPASSWORD``,
``sslpassword``, ``token``, ``secret``, ``api_key`` (plain, quoted, or JSON quoted inside JSON),
``Authorization: Bearer ...``, a bare ``Bearer``/``Basic`` credential of 8 or more characters, and
a positional ``auth=('user', 'secret')`` tuple (the whole tuple goes, as the position of the
secret is not visible).

Forms it cannot recognise safely, and leaves alone, because removing them would take ordinary text
with them: a secret with nothing around it to mark it (``"wrong word hunter2"``), a key whose name
holds none of the words above (``pw=``, ``pass=``, ``key=``), a ``Bearer`` or ``Basic`` value
shorter than 8 characters with no header name, ``user:password@host`` with no scheme in front, a URL password with spaces whose words are over 256 characters and not the first one, or that holds an "@" or more than nine words, a secret split across two log lines, and one that
was encoded, hashed or truncated before it reached the text. Keep such values out of messages.

Only what this library writes is cleaned. The exception that reaches a caller keeps its type and
text, so a service that logs it must pass it through ``redact_secrets`` or
``redacted_exception_chain`` itself.

Every pattern is anchored so a scan never restarts inside a long run of characters, which keeps
the cost linear in the input length.
"""

import re
import traceback
from typing import Final


REDACTED: Final = "***"

# A URL token: the scheme, then everything up to whitespace. The lookbehind makes a long run of
# scheme characters start only once. The last "@" in the token ends the user-info, so a password
# holding "/", "@", "#" or "?" cannot end it early.
_URL: Final = re.compile(r"(?<![A-Za-z0-9+.\-])([A-Za-z][A-Za-z0-9+.\-]*://)(\S*)")

# A URL whose user-info holds a literal space ("amqp://u:a b@h"): the first word has a colon,
# up to eight more space-separated words follow, and an "@" closes it. Words may hold "/", so a
# password like "a/b c" is covered; the word limit and possessive quantifiers keep a failed scan
# to a bounded amount of work per scheme.
_SPACED_URL: Final = re.compile(r"(?<![A-Za-z0-9+.\-])([A-Za-z][A-Za-z0-9+.\-]*://)[^\s/@:]*:[^\s@]{0,256}+(?:[ \t]++[^\s@]{0,256}+){1,8}+@")
# The same when a password word is longer than the cap above: fail closed and take everything up
# to the next "@" within 2000 characters.
_LONG_SPACED_URL: Final = re.compile(r"(?<![A-Za-z0-9+.\-])([A-Za-z][A-Za-z0-9+.\-]*://)[^\s/@:]*:[^\s@]{257}+[^\n@]{0,2000}+@")

# The quote characters around a key or value: plain, or JSON that was itself quoted and so shows
# a backslash first (\"password\": \"x\"). The escaped forms come first in each alternation.
_ESC_QUOTED: Final = r"""\\++["'](?:[^\\]++|\\++(?!["']))*+(?:\\++["']|\Z)"""

# key=value, key: value, 'key': 'value', "key":"value", libpq password='a b', ?password=x,
# PGPASSWORD=x, sslpassword=x. A quoted value may hold spaces and backslash escapes; an
# unterminated quote runs to the end. A key is a whole word that contains one of the names; the
# lookahead scans a word once, and the possessive key never gives characters back, so a long run
# of word characters costs one pass however often it repeats a name.
_NAMES: Final = r"password|passwd|pwd|passphrase|secret|token|api[_-]?key|access[_-]?key|credentials?"
_KEY_VALUE: Final = re.compile(
    r"""(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*?(?:password|passwd|pwd|passphrase|secret|token|api[_-]?key|access[_-]?key|credentials?))"""
    r"""(?P<key>[A-Za-z0-9_-]++)"""
    r"""(?P<sep>(?:\\+["']|["'])?\s*+[:=]\s*+)"""
    # An outer name ("InvalidPassword: ...") must not swallow an inner "password='a b'": skip it
    # and let the inner one match on its own. Only after ": " does this apply, so a value that merely
    # contains a name ("password=mysecret: refused") is still removed.
    r"(?!(?<=:[ \t])[\\'\"]*+(?:" + _NAMES + r")[A-Za-z0-9_-]*+[\\'\"]?+\s*+[:=])"
    r"(?:" + _ESC_QUOTED + r"""|'(?:[^'\\]|\\.)*(?:'|\Z)|"(?:[^"\\]|\\.)*(?:"|\Z)|[^\s&;]+)""",
    re.IGNORECASE | re.DOTALL,
)

# "Authorization: Bearer x", "Proxy-Authorization: Basic x", authorization='x': the scheme word
# and the credential both go, and so does the rest of the line, because a Digest header holds
# several quoted parameters and the secret one cannot be picked out.
_AUTHORIZATION: Final = re.compile(
    r"""(?<![A-Za-z0-9_])(?P<key>(?:proxy[_-])?authorization)(?P<sep>(?:\\+["']|["'])?\s*+[:=]\s*+)"""
    r"""(?:'(?:[^'\\]|\\.)*(?:'|\Z)|"(?:[^"\\]|\\.)*(?:"|\Z)|[^\r\n]+)""",
    re.IGNORECASE | re.DOTALL,
)

# A bare "Bearer <token>" or "Basic <base64>" with no header name in front of it.
_SCHEME_CREDENTIAL: Final = re.compile(r"(?<![A-Za-z0-9_])(?P<scheme>bearer|basic)[ \t]+[A-Za-z0-9._~+/=\-]{8,}", re.IGNORECASE)

# Positional credentials: auth=('user', 'x'), auth: ("user", "x"), basic_auth=(...). The whole
# tuple goes, because its second item is the secret and which item is which is not visible.
_AUTH_TUPLE: Final = re.compile(
    r"""(?<![A-Za-z0-9_])(?P<key>[A-Za-z0-9_]*auth)(?P<sep>["']?\s*[:=]\s*)"""
    r"""\((?:'(?:[^'\\]|\\.)*(?:'|\Z)|"(?:[^"\\]|\\.)*(?:"|\Z)|[^)'"])*(?:\)|\Z)""",
    re.IGNORECASE | re.DOTALL,
)


def _url(match: re.Match[str]) -> str:
    scheme, rest = match.group(1), match.group(2)
    at = rest.rfind("@")
    return match.group(0) if at < 0 else f"{scheme}{REDACTED}@{rest[at + 1 :]}"


def redact_secrets(text: str | bytes) -> str:
    """Return ``text`` with URL user-info and password-like values replaced by ``***``."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    text = _SPACED_URL.sub(lambda m: f"{m.group(1)}{REDACTED}@", text)
    text = _LONG_SPACED_URL.sub(lambda m: f"{m.group(1)}{REDACTED}@", text)
    text = _URL.sub(_url, text)
    text = _AUTH_TUPLE.sub(lambda m: f"{m.group('key')}{m.group('sep')}({REDACTED})", text)
    text = _AUTHORIZATION.sub(lambda m: f"{m.group('key')}{m.group('sep')}{REDACTED}", text)
    text = _SCHEME_CREDENTIAL.sub(lambda m: f"{m.group('scheme')} {REDACTED}", text)
    return _KEY_VALUE.sub(lambda m: f"{m.group('key')}{m.group('sep')}{REDACTED}", text)


def redacted_exception_chain(exc: BaseException, *, limit: int = 20) -> str:
    """Describe an exception, its causes, contexts, notes and group members, with secrets removed.

    Meant for log lines: the result names every exception type in the chain and keeps the
    (redacted) message of each, at most ``limit`` of them.
    """
    parts: list[str] = []
    seen: set[int] = set()
    pending: list[BaseException] = [exc]
    while pending and len(parts) < limit:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        try:
            message = str(current)
        except Exception:
            message = "<unprintable>"
        notes = " ".join(str(note) for note in getattr(current, "__notes__", ()))
        parts.append(f"{type(current).__name__}: {redact_secrets(f'{message} {notes}'.strip())}")
        pending.extend(getattr(current, "exceptions", ()))
        for link in (current.__cause__, current.__context__):
            if link is not None:
                pending.append(link)
    return " <- ".join(parts)


def redacted_traceback(exc: BaseException) -> str:
    """Format ``exc`` with its traceback, causes and contexts, with secrets removed.

    Use it where a log call would pass ``exc_info``: the handler then formats the raw exception,
    message text and all, after this library has lost control of it.
    """
    try:
        return redact_secrets("".join(traceback.format_exception(exc)).rstrip())
    except Exception:
        return f"{type(exc).__name__}: <unprintable>"
