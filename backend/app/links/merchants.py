"""The merchant adapter interface: what the link pipeline needs from each merchant."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Protocol

import httpx

# The second part of the product key of a page (a Page link, CONTEXT.md), after the
# merchant: "daraz:page:<the page's name>".
PAGE_KEY_PART = "page"
# The same for a seller's shop (a Shop link, CONTEXT.md): "daraz:shop:<the shop's name>".
SHOP_KEY_PART = "shop"


@dataclass(frozen=True)
class Product:
    """What a merchant link points to and can be converted for: a product, a page of
    the merchant's (a Page link), or a seller's shop (a Shop link)."""

    # The product key, e.g. "daraz:123456:789", "daraz:page:<name>" for a page, or
    # "daraz:shop:<name>" for a shop.
    key: str
    # Its URL with every tracking and affiliate parameter removed.
    clean_url: str


def is_page_key(product_key: str) -> bool:
    """The product key of a page, not of a product."""
    return product_key.split(":")[1:2] == [PAGE_KEY_PART]


def is_shop_key(product_key: str) -> bool:
    """The product key of a shop, not of a product."""
    return product_key.split(":")[1:2] == [SHOP_KEY_PART]


@dataclass(frozen=True)
class CredentialForm:
    """How the portal asks the operator for a merchant connection's credentials."""

    label: str
    instructions: str
    # What the operator pastes, as a message to them names it: "cookies", "API key".
    paste: str


# A merchant connection's credentials as its adapter reads them from what the operator
# pasted (JSON-serialisable; the vault stores them encrypted).
Credentials = Mapping[str, Any]


# What a merchant's answer changes in a connection's credentials (a refreshed session
# cookie, say): given the stored credentials, the ones to store in their place.
CredentialsChange = Callable[[Credentials], Credentials]
# Applies such a change to the connection's stored credentials. Adapters call it when an
# answer carries one, so the stored copy stays the session's latest.
Refresh = Callable[[CredentialsChange], Awaitable[object]]


class CredentialsRefused(Exception):
    """What the operator pasted is not this merchant's credentials; `reason` says why,
    for the operator."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ConnectionExpired(Exception):
    """The merchant asked to log in again: the merchant connection no longer works."""


class SessionCheckFailed(Exception):
    """The session check got no clear answer (the merchant unreachable or having
    trouble): whether the connection works is still unknown. `reason` is for the logs."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class GenerationFailed(Exception):
    """The merchant did not make an affiliate link; `reason` says why, for the operator.
    The connection may still work (the merchant having trouble, say)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class MerchantAdapter(Protocol):
    """Recognises, cleans, and converts one merchant's links."""

    # Stable identifier, the prefix of its product keys ("daraz").
    id: str
    # As the operator sees it ("Daraz").
    name: str
    credential_form: CredentialForm
    # A product of this merchant's that Test connection converts.
    test_product: Product

    def matches(self, url: str) -> bool:
        """The link belongs to this merchant (a product page or not)."""
        ...

    def is_short_link(self, url: str) -> bool:
        """A link of this merchant that only names its product once expanded."""
        ...

    def is_freebie_link(self, url: str) -> bool:
        """A Freebie link (CONTEXT.md): a page of this merchant's that asks readers to
        help one person get a freebie. A post with one is skipped whole. It need not be
        a link `matches` accepts."""
        ...

    def extract(self, url: str) -> Product | None:
        """The product, or the page (a Page link), the link points to; None for this
        merchant's other pages, and for a Freebie link."""
        ...

    async def credentials_from(self, pasted: str) -> Credentials:
        """The credentials to store for what the operator pasted into the credential
        form. The merchant may be asked about them (whose they are, that they work).
        Raises CredentialsRefused."""
        ...

    async def generate(
        self, product: Product, credentials: Credentials, *, refresh: Refresh | None = None
    ) -> str:
        """The operator's affiliate link for the product. Raises ConnectionExpired or
        GenerationFailed. `refresh` keeps what the merchant's answer changes in the
        credentials."""
        ...

    async def check_session(
        self, credentials: Credentials, *, refresh: Refresh | None = None
    ) -> None:
        """Check, with one cheap logged-in request, that the merchant connection still
        works. Raises ConnectionExpired (its message tells the operator what to do) or
        SessionCheckFailed. `refresh` keeps what the merchant's answer changes in the
        credentials."""
        ...


def enabled_adapters(http: httpx.AsyncClient | None = None) -> Sequence[MerchantAdapter]:
    """The merchants whose links are converted, in the order links are matched against
    them. Daraz is the only one, and always enabled, until publishing settings (ticket 11)
    let the operator choose. `http` is for calls to the merchants (generate,
    check_session); recognising links needs none."""
    from app.links.daraz import DarazAdapter

    return (DarazAdapter(http),)


def connectable_adapters(http: httpx.AsyncClient | None = None) -> Sequence[MerchantAdapter]:
    """The merchants an operator can connect. Cartup is one before its links are
    converted (.scratch/cartup, ticket 03 makes it an enabled adapter)."""
    from app.links.cartup import CartupAdapter

    return (*enabled_adapters(http), CartupAdapter(http))


def adapter_for(merchant: str, http: httpx.AsyncClient) -> MerchantAdapter | None:
    """The adapter of the merchant with this ID, if operators can connect it."""
    return next((a for a in connectable_adapters(http) if a.id == merchant), None)


def merchant_name(merchant: str) -> str:
    """The merchant as the operator sees it ("Daraz"); its ID if it is not one of ours."""
    return next((a.name for a in connectable_adapters() if a.id == merchant), merchant)


def merchant_http_client(timeout_seconds: float) -> httpx.AsyncClient:
    """The client for calls to merchants with an operator's credentials. It never keeps
    cookies a merchant sets, so one operator's session cannot leak into another's calls;
    adapters send each operator's cookies themselves, and keep the ones a merchant sets
    in that operator's credentials (Refresh)."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_seconds),
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
        follow_redirects=False,
    )
