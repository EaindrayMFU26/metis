"""The rules code enforces on the runner agent's HTTP calls, whatever the target.

Each is a case where an LLM did something plausible but wrong: a path that escapes the
API, a header that carries a credential, a call the binding forbids.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from metis.core.target_binding import call_matches

if TYPE_CHECKING:
    from collections.abc import Iterable

SUBMIT_METHODS = frozenset({"POST", "PUT", "PATCH"})
"""With a JSON body, the default meaning of a submission."""

_CREDENTIAL_HEADERS = frozenset({"authorization", "cookie", "host"})
_FRAMING_HEADERS = frozenset({"content-length", "transfer-encoding"})
"""httpx sets these from the body, after the user's quoted spans are put in."""

_HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
"""An HTTP token (RFC 9110, section 5.6.2), as h11 requires of a header name."""
_HEADER_VALUE = re.compile(r"(?:[!-~]+(?:[ \t]+[!-~]+)*)?")
"""Visible characters with spaces or tabs between them (RFC 9110, section 5.5).

This refuses everything h11 refuses in a value, such as CR, LF, NUL and a space or tab
at either end, and the other control characters as well.
"""


class ToolRefused(ValueError):
    """A tool call that code refuses, worded for the agent that made it."""


def check_path(path: str) -> None:
    """Refuse a path that is not absolute, plain and as the specification writes it."""
    if (
        not path.startswith("/")
        or "//" in path
        or ".." in path.split("/")
        or "?" in path
        or "#" in path
    ):
        raise ToolRefused(
            f"path must be an absolute path on the target as the specification "
            f"writes it, without // or .. or a query: {path!r}"
        )


def check_call(method: str, path: str, forbidden: Iterable[str]) -> None:
    """Refuse a bad path, then a call the binding forbids; every tool that sends uses it."""
    check_path(path)
    if any(call_matches(pattern, method, path) for pattern in forbidden):
        raise ToolRefused(f"{method} {path} is forbidden by the target binding")


def check_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """The agent's extra headers, each one valid HTTP; it can never set a credential.

    The headers come from JSON that the model wrote, so their types are checked too.
    Each must be one that httpx can encode and h11 will send, so that a bad header
    comes back to the agent as a refusal, not as a transport failure.
    """
    if not headers:
        return {}
    if not isinstance(headers, dict):
        raise ToolRefused("headers must be an object of header names to text")
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise ToolRefused(f"header {name!r} must be text")
        if not (name.isascii() and value.isascii()):
            raise ToolRefused(f"header {name!r} must use ASCII characters only")
        if not _HEADER_NAME.fullmatch(name):
            raise ToolRefused(
                f"header {name!r} must be a valid HTTP header name: "
                "letters, digits and !#$%&'*+-.^_`|~ only"
            )
        if not _HEADER_VALUE.fullmatch(value):
            raise ToolRefused(
                f"header {name!r} must not have control characters other than tab, "
                "or a space or tab at either end"
            )
        if name.lower() in _FRAMING_HEADERS:
            raise ToolRefused(
                f"you cannot set the {name} header; httpx sets it from the body"
            )
        if name.lower() in _CREDENTIAL_HEADERS:
            raise ToolRefused(
                f"you cannot set the {name} header; code adds credentials"
            )
    return dict(headers)
