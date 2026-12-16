"""The Daraz (Bangladesh) merchant adapter."""

import hashlib
import logging
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

import httpx

from app.links import cookies
from app.links.merchants import (
    PAGE_KEY_PART,
    SHOP_KEY_PART,
    ConnectionExpired,
    CredentialForm,
    Credentials,
    GenerationFailed,
    Product,
    Refresh,
    SessionCheckFailed,
)

logger = logging.getLogger(__name__)

_SITE_HOSTS = frozenset({"daraz.com.bd", "www.daraz.com.bd"})
_SHORT_HOSTS = frozenset({"s.daraz.com.bd", "c.daraz.com.bd"})
_CANONICAL_HOST = "www.daraz.com.bd"

# The affiliate dashboard, whose cookies make the Daraz connection.
DASHBOARD_HOST = "adsense.daraz.com.bd"
# The registrable domain the dashboard's cookies may be set for.
_SITE = "daraz.com.bd"

# The dashboard's Link Convertor (ticket 02, captured 2026-12-02): a JSON POST of the page
# URL, answered with both a short link (https://s.daraz.com.bd/…) and a deep link (the
# app's daraz:// scheme, which Telegram doesn't make tappable). We post the short link.
_GENERATOR_URL = f"https://{DASHBOARD_HOST}/newOffer/link-convert-v2.json"
# A cheap request that needs the dashboard session (the Link Convertor's SubID list). It
# answers with a login redirect (or 401/403) once the session has ended.
_SESSION_CHECK_URL = f"https://{DASHBOARD_HOST}/subId-templates/list.json"

# A Daraz product Test connection converts.
_TEST_PRODUCT = Product(
    key="daraz:114800407:1032614035",
    clean_url=(
        "https://www.daraz.com.bd/products/"
        "odonil-natural-air-freshener-jasmine-mist-48gpack-of-4-i114800407-s1032614035.html"
    ),
)

EXPIRED = (
    "Daraz asked to log in again. Log in to adsense.daraz.com.bd, then paste fresh cookies in "
    "the portal."
)

# Daraz's campaign and feature pages: one router page, which `wh_pid` names the page of.
_PAGES_HOST = "pages.daraz.com.bd"
# The page for sharing one person's freebie task (a Freebie link, see CONTEXT.md), as the
# end of its `wh_pid`. The same feature's other pages (slash-choose) are not.
_FREEBIE_SHARE_PAGE = "/slash/slash-share"

# What a Page link's query carries besides the page and how it is displayed: who shared
# it and where from. A clean URL has none of it. Names, and the starts of names.
_PAGE_TRACKING = frozenset(
    {
        "spm",
        "scm",
        "exlaz",
        "dsource",
        "laz_share_info",
        "laz_token",
        "laz_trackid",
        "mkttid",
        "clicktrackinfo",
    }
)
_PAGE_TRACKING_PREFIXES = ("sub_", "utm_")
# The path every page is served from; `wh_pid` says which page.
_PAGE_ROUTER_PATH = "/wow/gcp/route/daraz/bd/upr/router"
# A page's name as `wh_pid` gives it: a path, like "/lazada/channel/bd/slash/slash-choose".
_PAGE_NAME = re.compile(r"/[A-Za-z0-9._~/-]*[A-Za-z0-9._~-]/?")
# The longest product key the database keeps (the `product_key` columns in app.models).
_KEY_LIMIT = 100

# The last path segment of a product page: "<name>-i<itemId>[-s<skuId>].html", where the
# name may be empty.
_PRODUCT_PAGE = re.compile(r"(?:^|-)i(\d+)(?:-s(\d+))?\.html$")


# A seller's shop (a Shop link, CONTEXT.md): its home page, "/shop/<name>", with or
# without a closing slash. Nothing deeper: no such link has been seen in a post.
_SHOP_PAGE = re.compile(r"/shop/([A-Za-z0-9._-]+)/?")


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


class DarazAdapter:
    def __init__(self, http: httpx.AsyncClient | None = None) -> None:
        """`http`: a client from merchant_http_client(), for generate and check_session."""
        self._http = http

    id = "daraz"
    name = "Daraz"
    credential_form = CredentialForm(
        label="Daraz affiliate dashboard cookies",
        instructions=(
            "Log in to adsense.daraz.com.bd, export its cookies as JSON with Cookie-Editor, "
            "and paste them here."
        ),
        paste="cookies",
        input="text",
        placeholder='[{"domain": ".daraz.com.bd", "name": "…", "value": "…", …}]',
    )
    test_product = _TEST_PRODUCT

    def matches(self, url: str) -> bool:
        return _host(url) in _SITE_HOSTS | _SHORT_HOSTS | {_PAGES_HOST}

    def is_short_link(self, url: str) -> bool:
        return _host(url) in _SHORT_HOSTS

    def is_freebie_link(self, url: str) -> bool:
        # Only the page is looked at: the referral parameters these links carry
        # (taskId, ownerId, laz_share_info) are on pages worth publishing too.
        # Telegram marks "pages.daraz.com.bd/…" as a URL too.
        url = url if "://" in url else "https://" + url
        if _host(url) != _PAGES_HOST:
            return False
        pages = parse_qs(urlsplit(url).query).get("wh_pid", [])
        return any(page.rstrip("/").endswith(_FREEBIE_SHARE_PAGE) for page in pages)

    def extract(self, url: str) -> Product | None:
        host = _host(url)
        if host == _PAGES_HOST:
            return None if self.is_freebie_link(url) else _page(url)
        if host not in _SITE_HOSTS:
            return None
        path = urlsplit(url).path
        if (shop := _SHOP_PAGE.fullmatch(path)) is not None:
            return _shop(shop.group(1))
        found = _PRODUCT_PAGE.search(path.rsplit("/", 1)[-1])
        if found is None:
            return None
        item_id, sku_id = found.groups()
        key = f"daraz:{item_id}" + (f":{sku_id}" if sku_id else "")
        return Product(key=key, clean_url=urlunsplit(("https", _CANONICAL_HOST, path, "", "")))

    async def credentials_from(self, pasted: str) -> Credentials:
        exported = cookies.parse_export(pasted, host=DASHBOARD_HOST, site=_SITE)
        return {"cookies": [c.to_json() for c in exported]}

    async def generate(
        self, product: Product, credentials: Credentials, *, refresh: Refresh | None = None
    ) -> str:
        if self._http is None:
            raise RuntimeError("DarazAdapter needs an HTTP client to generate links")
        try:
            response = await self._http.post(
                _GENERATOR_URL,
                # No SubID: an empty template key.
                json={"jumpUrl": product.clean_url, "subIdTemplateKey": ""},
                headers=_dashboard_headers(credentials) | {"Origin": f"https://{DASHBOARD_HOST}"},
            )
        except httpx.HTTPError as error:
            raise GenerationFailed("Daraz didn't answer. Please try again.") from error
        if _asks_to_log_in(response):
            raise ConnectionExpired(EXPIRED)
        if not response.is_success:
            raise GenerationFailed(f"Daraz answered with an error ({response.status_code}).")
        await _keep_cookies(response, refresh)
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if isinstance(answer, dict) and answer.get("success") is False:
            # Daraz refuses with HTTP 200 and a reason, e.g. a page it can't convert.
            reason = str(answer.get("message") or "").strip() or "no reason given"
            raise GenerationFailed(f"Daraz refused to convert the link: {reason}")
        link = _affiliate_link_from(answer)
        if link is None:
            raise GenerationFailed("Daraz's answer had no affiliate link.")
        return link

    async def check_session(
        self, credentials: Credentials, *, refresh: Refresh | None = None
    ) -> None:
        if self._http is None:
            raise RuntimeError("DarazAdapter needs an HTTP client to check sessions")
        try:
            response = await self._http.get(
                _SESSION_CHECK_URL, headers=_dashboard_headers(credentials)
            )
        except httpx.HTTPError as error:
            raise SessionCheckFailed(f"Daraz didn't answer ({type(error).__name__})") from error
        if _asks_to_log_in(response):
            raise ConnectionExpired(EXPIRED)
        if not response.is_success:
            raise SessionCheckFailed(f"Daraz answered with an error ({response.status_code})")
        await _keep_cookies(response, refresh)
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if not (isinstance(answer, dict) and answer.get("success") is True):
            raise SessionCheckFailed("Daraz's answer to the session check was not a success")


def _page(url: str) -> Product | None:
    """The page a Page link (CONTEXT.md) points to, which its `wh_pid` names: None unless
    it has exactly one, that reads as a page's name. Its clean URL keeps the query as it
    was written, in order, without the tracking: the page, and how the app displays it."""
    parts = urlsplit(url)
    named = parse_qs(parts.query).get("wh_pid", [])
    if len(named) != 1 or not _PAGE_NAME.fullmatch(named[0]):
        return None
    name = named[0].rstrip("/")
    kept = [
        field
        for field in parts.query.split("&")
        if field and not _is_page_tracking(unquote(field.split("=", 1)[0]).lower())
    ]
    key = f"daraz:{PAGE_KEY_PART}:{name}"
    if parts.path != _PAGE_ROUTER_PATH or len(key) > _KEY_LIMIT:
        # A digest for a name that doesn't fit, and for a page behind another path: it
        # may be another page, and must not share the first one's affiliate link.
        digest = hashlib.sha256(f"{parts.path}?{name}".encode()).hexdigest()[:40]
        key = f"daraz:{PAGE_KEY_PART}:sha256:{digest}"
    return Product(
        key=key, clean_url=urlunsplit(("https", _PAGES_HOST, parts.path, "&".join(kept), ""))
    )


def _shop(name: str) -> Product:
    """The shop a Shop link (CONTEXT.md) points to. Its clean URL is the shop's home and
    nothing else: the query of a shared shop link is tracking, or a tab of the shop that
    the Link Convertor was not checked to keep. One shop however its name is capitalised;
    the clean URL keeps the name as it was written."""
    key = f"daraz:{SHOP_KEY_PART}:{name.lower()}"
    if len(key) > _KEY_LIMIT:
        digest = hashlib.sha256(name.lower().encode()).hexdigest()[:40]
        key = f"daraz:{SHOP_KEY_PART}:sha256:{digest}"
    return Product(
        key=key, clean_url=urlunsplit(("https", _CANONICAL_HOST, f"/shop/{name}", "", ""))
    )


def _is_page_tracking(name: str) -> bool:
    return name in _PAGE_TRACKING or name.startswith(_PAGE_TRACKING_PREFIXES)


def _dashboard_headers(credentials: Credentials) -> dict[str, str]:
    """What a request to the dashboard sends as the logged-in operator."""
    session = [cookies.Cookie.from_json(c) for c in credentials["cookies"]]
    return {
        "Cookie": cookies.cookie_header(session),
        "Accept": "application/json",
        "Referer": f"https://{DASHBOARD_HOST}/",
    }


async def _keep_cookies(response: httpx.Response, refresh: Refresh | None) -> None:
    """Keep the cookies the dashboard set in this answer, as the operator's browser would:
    a session whose stored cookies fall behind the dashboard's may be ended. Only for an
    answer of the logged-in dashboard: one that asks to log in sets a logged-out
    visitor's cookies, and an error page's are not the session's either."""
    changes = cookies.parse_set_cookie(
        response.headers.get_list("Set-Cookie"), host=DASHBOARD_HOST, site=_SITE
    )
    if not changes:
        return
    # Names and attributes (domain, lifetime…) only: the values are the operator's session.
    logger.info(
        "Daraz set cookies: %s",
        ", ".join(
            f"{set_.cookie.name} ({' '.join(set_.attributes) or 'no attributes'})"
            for set_ in changes
        ),
    )
    if refresh is None:
        return

    def with_these_set(credentials: Credentials) -> Credentials:
        stored = [cookies.Cookie.from_json(c) for c in credentials["cookies"]]
        kept = cookies.updated(stored, changes)
        return {**credentials, "cookies": [c.to_json() for c in kept]}

    try:
        await refresh(with_these_set)
    except Exception:
        # The call to Daraz itself went well: its answer still counts.
        logger.exception("cookies Daraz set could not be kept")


def _asks_to_log_in(response: httpx.Response) -> bool:
    """A login redirect, or 401/403: the dashboard session has ended."""
    if response.status_code in (401, 403):
        return True
    if response.is_redirect:
        location = response.headers.get("Location", "").lower()
        return "login" in location or _host(location) == "member.daraz.com.bd"
    return False


def _affiliate_link_from(answer: Any) -> str | None:
    """The short link in the Link Convertor's answer (data.shortLink): a Daraz https link,
    or None."""
    data = answer.get("data") if isinstance(answer, dict) else None
    link = data.get("shortLink") if isinstance(data, dict) else None
    if not isinstance(link, str) or not link.startswith("https://"):
        return None
    host = _host(link)
    return link if host == _SITE or host.endswith("." + _SITE) else None
