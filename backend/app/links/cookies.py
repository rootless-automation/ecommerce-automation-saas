"""Browser cookies pasted by the operator, as Cookie-Editor's "Export → JSON" writes them:
a JSON list of objects with (at least) `name`, `value` and `domain`, plus `hostOnly`,
`path`, `expirationDate` and other fields that are ignored here.

    [{"domain": ".daraz.com.bd", "hostOnly": false, "name": "…", "value": "…",
      "path": "/", "expirationDate": 1799999999.5, "secure": true, …}]
"""

import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any

from app.links.merchants import CredentialsRefused

MAX_PASTE_CHARS = 64 * 1024
MAX_COOKIES = 300

# RFC 6265 cookie names are tokens; values must not break the Cookie header.
_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_BAD_VALUE = re.compile(r"[;\x00-\x1f\x7f]")

EMPTY = "Paste the cookies exported from Cookie-Editor."
TOO_LARGE = "This is too large to be a cookie export."
NOT_JSON = "This isn't JSON. In Cookie-Editor choose Export → JSON, then paste the result."
NOT_A_LIST = "Expected a list of cookies, as Cookie-Editor's Export → JSON writes it."
NO_COOKIES = "There are no cookies in this export."
TOO_MANY = "There are too many cookies in this export."
BAD_COOKIE = (
    "Each cookie needs a name, value and domain, as Cookie-Editor's Export → JSON writes them."
)
BAD_CHARACTERS = "A cookie in this export has characters a browser cookie can't have."
ALL_EXPIRED = "These cookies have expired. Log in again, then export fresh cookies."


@dataclass(frozen=True)
class Cookie:
    name: str
    value: str
    domain: str
    host_only: bool

    def applies_to(self, host: str) -> bool:
        """The browser would send it to `host` (RFC 6265 domain matching)."""
        domain = self.domain.lstrip(".")
        return host == domain if self.host_only else _within(host, domain)

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value,
            "domain": self.domain,
            "host_only": self.host_only,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Cookie":
        return cls(data["name"], data["value"], data["domain"], data["host_only"])


def parse_export(pasted: str, *, host: str, site: str) -> list[Cookie]:
    """The pasted cookies that a browser would send to `host`, among those set by `site`
    (the registrable domain `host` belongs to, so that a cookie for a whole public suffix
    such as ".com.bd" is not taken). Refuses (with a reason for the operator) anything that
    is not a Cookie-Editor JSON export with such cookies."""
    if not pasted.strip():
        raise CredentialsRefused(EMPTY)
    if len(pasted) > MAX_PASTE_CHARS:
        raise CredentialsRefused(TOO_LARGE)
    try:
        exported = json.loads(pasted)
    except ValueError as error:
        raise CredentialsRefused(NOT_JSON) from error
    if not isinstance(exported, list):
        raise CredentialsRefused(NOT_A_LIST)
    if not exported:
        raise CredentialsRefused(NO_COOKIES)
    if len(exported) > MAX_COOKIES:
        raise CredentialsRefused(TOO_MANY)
    applying = [
        (c, entry)
        for entry in exported
        if (c := _cookie(entry)).applies_to(host) and _within(c.domain.lstrip("."), site)
    ]
    if not applying:
        raise CredentialsRefused(
            f"None of these cookies are for {host}. Export them from Cookie-Editor while "
            f"{host} is the open tab."
        )
    now = time.time()
    live = [c for c, entry in applying if _live(entry, now)]
    if not live:
        raise CredentialsRefused(ALL_EXPIRED)
    return live


def _cookie(entry: Any) -> Cookie:
    if not isinstance(entry, dict):
        raise CredentialsRefused(BAD_COOKIE)
    name, value, domain = entry.get("name"), entry.get("value"), entry.get("domain")
    if not (isinstance(name, str) and isinstance(value, str) and isinstance(domain, str)):
        raise CredentialsRefused(BAD_COOKIE)
    if not name or not domain.strip("."):
        raise CredentialsRefused(BAD_COOKIE)
    if not _NAME.fullmatch(name) or _BAD_VALUE.search(value):
        raise CredentialsRefused(BAD_CHARACTERS)
    domain = domain.lower()
    host_only = entry.get("hostOnly")
    if not isinstance(host_only, bool):
        host_only = not domain.startswith(".")
    return Cookie(name, value, domain, host_only)


def _within(domain: str, site: str) -> bool:
    """`domain` is `site` or one of its subdomains."""
    return domain == site or domain.endswith("." + site)


def _live(entry: dict[str, Any], now: float) -> bool:
    """Session cookies (no expiry) and cookies that have not expired yet."""
    expires = entry.get("expirationDate")
    return not isinstance(expires, int | float) or isinstance(expires, bool) or expires > now


@dataclass(frozen=True)
class SetCookie:
    """A cookie a server set in an answer (one Set-Cookie header)."""

    cookie: Cookie
    # Set already expired: how a server deletes a cookie.
    deleted: bool
    # The attributes it was set with ("domain=.daraz.com.bd", "max-age=3600",
    # "httponly"…), for the logs.
    attributes: tuple[str, ...]


def parse_set_cookie(headers: Sequence[str], *, host: str, site: str) -> list[SetCookie]:
    """The cookies these Set-Cookie headers of an answer from `host` set, as a browser
    would take them: for `host` alone, or for a domain `host` belongs to within `site`.
    Anything else is left out."""
    return [found for header in headers if (found := _set_cookie(header, host, site))]


def _set_cookie(header: str, host: str, site: str) -> SetCookie | None:
    pair, *rest = header.split(";")
    name, separator, value = pair.partition("=")
    name, value = name.strip(), value.strip()
    if not separator or not _NAME.fullmatch(name) or _BAD_VALUE.search(value):
        return None
    attributes = {
        key.strip().lower(): attribute_value.strip()
        for key, _, attribute_value in (attribute.partition("=") for attribute in rest)
        if key.strip()
    }
    domain = attributes.get("domain", "").lower().lstrip(".")
    if domain:
        if not (_within(domain, site) and _within(host, domain)):
            return None
        cookie = Cookie(name, value, "." + domain, host_only=False)
    else:
        cookie = Cookie(name, value, host, host_only=True)
    described = tuple(f"{key}={value}" if value else key for key, value in attributes.items())
    return SetCookie(cookie, _already_expired(attributes), described)


def _already_expired(attributes: dict[str, str]) -> bool:
    """The cookie was set with an expiry that has passed. Max-Age wins over Expires
    (RFC 6265), unless it is not a number; with neither it is a session cookie."""
    try:
        return int(attributes.get("max-age", "")) <= 0
    except ValueError:
        pass
    try:
        expires = parsedate_to_datetime(attributes.get("expires", ""))
    except (TypeError, ValueError):
        return False
    if expires.tzinfo is None:
        # A date without a zone is GMT, as HTTP dates are.
        expires = expires.replace(tzinfo=UTC)
    return expires.timestamp() <= time.time()


def updated(cookies: Sequence[Cookie], changes: Sequence[SetCookie]) -> list[Cookie]:
    """`cookies` after a server set `changes`: a cookie set again takes its new value in
    its place, a deleted one is dropped, and a new one is added (up to MAX_COOKIES)."""
    kept = {_identity(c): c for c in cookies}
    for change in changes:
        identity = _identity(change.cookie)
        if change.deleted:
            kept.pop(identity, None)
        elif identity in kept or len(kept) < MAX_COOKIES:
            kept[identity] = change.cookie
    return list(kept.values())


def _identity(cookie: Cookie) -> tuple[str, str]:
    return cookie.name, cookie.domain.lstrip(".")


def cookie_header(cookies: list[Cookie]) -> str:
    return "; ".join(f"{c.name}={c.value}" for c in cookies)
