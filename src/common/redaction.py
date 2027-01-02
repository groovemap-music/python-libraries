"""Remove credentials from text that is about to be logged.

Connection errors often quote the connection string they failed on. ``redact_secrets`` removes
what an operator never needs (passwords, tokens, URL user-info) and keeps what they do (scheme,
host, port, database name). It errs toward removing too much: when a URL cannot be split safely,
everything up to the last ``@`` of that whitespace-delimited token goes.

Every pattern is anchored so a scan never restarts inside a long run of characters, which keeps
the cost linear in the input length.
"""

import re
from typing import Final


REDACTED: Final = "***"

# A URL token: the scheme, then everything up to whitespace. The lookbehind makes a long run of
# scheme characters start only once. The last "@" in the token ends the user-info, so a password
# holding "/", "@", "#" or "?" cannot end it early.
_URL: Final = re.compile(r"(?<![A-Za-z0-9+.\-])([A-Za-z][A-Za-z0-9+.\-]*://)(\S*)")

# key=value, key: value, 'key': 'value', "key":"value", libpq password='a b', ?password=x.
# A quoted value may hold spaces and backslash escapes; an unterminated quote runs to the end.
_KEY_VALUE: Final = re.compile(
    r"""(?<![A-Za-z0-9])(?P<key>(?:password|passwd|pwd|passphrase|secret|token|api[_-]?key|access[_-]?key|credentials?)[A-Za-z0-9_]*)"""
    r"""(?P<sep>["']?\s*[:=]\s*)"""
    r"""(?:'(?:[^'\\]|\\.)*(?:'|\Z)|"(?:[^"\\]|\\.)*(?:"|\Z)|[^\s&;]+)""",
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
    text = _URL.sub(_url, text)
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
