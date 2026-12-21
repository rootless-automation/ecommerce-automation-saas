"""The Cartup merchant adapter (.scratch/cartup/spec.md).

Cartup's affiliate program is hosted on Affise. The operator's connection is their Affise
API key: no login session, nothing to keep alive. Its links are not converted in posts
until ticket 03 makes this an enabled adapter.
"""

import hashlib
import logging
import re
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit, urlunsplit

import httpx

from app.links.merchants import (
    PAGE_KEY_PART,
    SHOP_KEY_PART,
    ConnectionExpired,
    CredentialForm,
    Credentials,
    CredentialsRefused,
    GenerationFailed,
    Product,
    Refresh,
    SessionCheckFailed,
)

logger = logging.getLogger(__name__)

_SITE_HOSTS = frozenset({"cartup.com", "www.cartup.com"})
# The host of Cartup's own canonical URLs.
_CANONICAL_HOST = "cartup.com"
# Affise's tracking host for Cartup. Affiliates' links live here, in a short form
# ("/UKvAE0") and a long one ("/click?pid=…&offer_id=…&path=…"); either answers with a
# redirect to the page on the site.
TRACKING_HOST = "cartup.trk2afse.com"

# Affise's API for Cartup's program, which its affiliate dashboard (cartup.affise.com)
# calls too. Every call here was made with the API key alone on 2026-12-16.
API = "https://api-cartup.affise.com"
# The offers the account may promote. Each one's `link` is the operator's tracking link
# for it, which names their affiliate ID (`pid`) and the offer (`offer_id`).
_LIVE_OFFERS_URL = f"{API}/3.0/partner/live-offers"
# The account behind the key: the cheap request of the session check. Its answer is
# the operator's personal data (email, phone, address, balances): never kept or logged.
_SESSION_CHECK_URL = f"{API}/3.2/partner/me"
# The dashboard's ShortLink button: the link generator. Not one of Affise's documented
# partner calls, so it may change without notice (ADR-0012).
_SHORT_LINK_URL = API + "/ui/offers/{offer_id}/short-tracking-uri"

# The key in the dashboard's profile, under Security (cartup.affise.com/v2/profile/api-key).
_API_KEY = re.compile(r"[0-9a-fA-F]{32}")
# The code of a short link, as the generator answers it ("UKvAE0").
_SHORT_CODE = re.compile(r"[A-Za-z0-9_-]{1,32}")

EXPIRED = (
    "Cartup refused the API key. Copy the key from Profile → Security on cartup.affise.com and "
    "paste it in the portal."
)

# One segment of a path: a product's slug, a shop's name, a part of a page's path.
# Never "." or "..", which a browser reads as a way around the path.
_NAME = r"(?!\.{1,2}(?:/|$))[A-Za-z0-9._~-]+"
# A product page, "/product/<slug>". The slug is the product: Cartup's canonical URL has
# nothing else, and a slug may or may not end in an ID.
_PRODUCT_PAGE = re.compile(rf"/product/({_NAME})/?")
# A seller's shop (a Shop link, CONTEXT.md): its home page, and nothing deeper.
_SHOP_PAGE = re.compile(rf"/shop/({_NAME})/?")
# A campaign page or a dashboard page (a Page link, CONTEXT.md), e.g.
# "/sl-dpb/mega/mega-16-off-voucher" or "/dashboard/vouchers".
_PAGE = re.compile(rf"(/(?:sl-dpb|dashboard)(?:/{_NAME})+)/?")

# Product keys that would read as another kind of link's, were a product's slug one of
# these: "cartup:page" is a page's key, "cartup:shop" a shop's (app.links.merchants).
_KIND_PARTS = frozenset({PAGE_KEY_PART, SHOP_KEY_PART})
# The longest product key the database keeps (the `product_key` columns in app.models).
_KEY_LIMIT = 100


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


class CartupAdapter:
    def __init__(self, http: httpx.AsyncClient | None = None) -> None:
        """`http`: a client from merchant_http_client(), for calls to Affise."""
        self._http = http

    id = "cartup"
    name = "Cartup"
    credential_form = CredentialForm(
        label="Cartup API key",
        instructions=(
            "Log in to cartup.affise.com, open your profile (your name, top right), and "
            "choose Security. Copy the API-key shown there and paste it here."
        ),
        paste="API key",
        input="secret",
        placeholder="32 letters and digits",
    )
    # A Cartup product Test connection converts.
    test_product = Product(
        key="cartup:noha_electric_kettle_18_liter_950843133264731_7wxnzs",
        clean_url=(
            "https://cartup.com/product/noha_electric_kettle_18_liter_950843133264731_7wxnzs"
        ),
    )

    def matches(self, url: str) -> bool:
        return _host(url) in _SITE_HOSTS | {TRACKING_HOST}

    def is_short_link(self, url: str) -> bool:
        return _host(url) == TRACKING_HOST

    def is_freebie_link(self, url: str) -> bool:
        # Cartup has no page for sharing one person's freebie task.
        return False

    def extract(self, url: str) -> Product | None:
        if _host(url) not in _SITE_HOSTS:
            return None
        path = urlsplit(url).path
        if (product := _PRODUCT_PAGE.fullmatch(path)) is not None:
            slug = product.group(1)
            # Names are kept as written: Cartup's slugs are case-sensitive.
            return _product(_key(slug, digest=slug in _KIND_PARTS), f"/product/{slug}")
        if (shop := _SHOP_PAGE.fullmatch(path)) is not None:
            name = shop.group(1)
            return _product(_key(name, kind=SHOP_KEY_PART), f"/shop/{name}")
        if (page := _PAGE.fullmatch(path)) is not None:
            return _product(_key(page.group(1), kind=PAGE_KEY_PART), page.group(1))
        return None

    async def credentials_from(self, pasted: str) -> Credentials:
        api_key = pasted.strip()
        if not _API_KEY.fullmatch(api_key):
            raise CredentialsRefused(
                "That is not a Cartup API key: it is 32 letters and digits, under Profile → "
                "Security on cartup.affise.com."
            )
        # Whose key it is and which offer they promote, asked once: every link names both.
        try:
            response = await self._client().get(
                _LIVE_OFFERS_URL, params={"limit": 50, "page": 1}, headers=_headers(api_key)
            )
        except httpx.HTTPError as error:
            raise CredentialsRefused("Cartup didn't answer. Please try again.") from error
        if _refuses_key(response):
            raise CredentialsRefused(
                "Cartup refused this API key. Copy it again from Profile → Security on "
                "cartup.affise.com."
            )
        if not response.is_success:
            raise CredentialsRefused(
                f"Cartup answered with an error ({response.status_code}). Please try again."
            )
        offers = _json(response).get("offers")
        if not isinstance(offers, list):
            raise CredentialsRefused("Cartup's answer did not list your offers.")
        if len(offers) != 1:
            raise CredentialsRefused(
                "Your Cartup account has no live offer."
                if not offers
                else f"Your Cartup account has {len(offers)} live offers, and the system "
                "can't tell which one your links belong to."
            )
        account = _account_of(offers[0])
        if account is None:
            raise CredentialsRefused("Cartup's offer did not name your affiliate ID.")
        affiliate_id, offer_id = account
        return {"api_key": api_key, "affiliate_id": affiliate_id, "offer_id": offer_id}

    async def generate(
        self, product: Product, credentials: Credentials, *, refresh: Refresh | None = None
    ) -> str:
        affiliate_id, offer_id = credentials["affiliate_id"], credentials["offer_id"]
        # The page's path alone, as the dashboard's DeepLink box takes it.
        path = quote(urlsplit(product.clean_url).path, safe="")
        try:
            response = await self._client().post(
                _SHORT_LINK_URL.format(offer_id=offer_id),
                json={
                    "affiliate_id": affiliate_id,
                    "full_uri": f"pid={affiliate_id}&offer_id={offer_id}&path={path}",
                },
                headers=_headers(credentials["api_key"]),
            )
        except httpx.HTTPError as error:
            raise GenerationFailed("Cartup didn't answer. Please try again.") from error
        if _refuses_key(response):
            raise ConnectionExpired(EXPIRED)
        if not response.is_success:
            raise GenerationFailed(f"Cartup answered with an error ({response.status_code}).")
        code = _json(response).get("short_uri")
        if not isinstance(code, str) or not _SHORT_CODE.fullmatch(code):
            raise GenerationFailed("Cartup's answer had no short link.")
        return f"https://{TRACKING_HOST}/{code}"

    async def check_session(
        self, credentials: Credentials, *, refresh: Refresh | None = None
    ) -> None:
        try:
            response = await self._client().get(
                _SESSION_CHECK_URL, headers=_headers(credentials["api_key"])
            )
        except httpx.HTTPError as error:
            raise SessionCheckFailed(f"Cartup didn't answer ({type(error).__name__})") from error
        if _refuses_key(response):
            raise ConnectionExpired(EXPIRED)
        if not response.is_success:
            raise SessionCheckFailed(f"Cartup answered with an error ({response.status_code})")

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            raise RuntimeError("CartupAdapter needs an HTTP client to call Affise")
        return self._http


def _headers(api_key: str) -> dict[str, str]:
    return {"api-key": api_key, "Accept": "application/json"}


def _refuses_key(response: httpx.Response) -> bool:
    """Affise answers 403 to a key it does not know ("Invalid token"), and to none."""
    return response.status_code in (401, 403)


def _json(response: httpx.Response) -> dict[str, Any]:
    """The answer's JSON object; empty when it is anything else."""
    try:
        answer = response.json()
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def _account_of(offer: Any) -> tuple[int, int] | None:
    """The affiliate ID and the offer's ID, as the offer's tracking link names them."""
    link = offer.get("link") if isinstance(offer, dict) else None
    if not isinstance(link, str):
        return None
    try:
        query = parse_qs(urlsplit(link).query)
    except ValueError:
        return None
    ids = [query.get(name, [""])[0] for name in ("pid", "offer_id")]
    if not all(value.isascii() and value.isdigit() for value in ids):
        return None
    return int(ids[0]), int(ids[1])


def _key(name: str, *, kind: str | None = None, digest: bool = False) -> str:
    """The product key of a product ("cartup:<slug>"), or of a shop or a page
    ("cartup:<kind>:<name>"). A digest stands in for a name that doesn't fit, and for
    one `digest` says would be misread."""
    prefix = f"{CartupAdapter.id}:" + (f"{kind}:" if kind else "")
    key = prefix + name
    if digest or len(key) > _KEY_LIMIT:
        key = f"{prefix}sha256:{hashlib.sha256(name.encode()).hexdigest()[:40]}"
    return key


def _product(key: str, path: str) -> Product:
    """What a link points to, with its clean URL: the page's canonical address and
    nothing else. The query of a Cartup link is the click that led there (`clickid`)
    or other tracking."""
    return Product(key=key, clean_url=urlunsplit(("https", _CANONICAL_HOST, path, "", "")))
