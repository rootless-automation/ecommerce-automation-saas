"""The Cartup merchant adapter: recognising Cartup's links (.scratch/cartup/spec.md).

Cartup's affiliate program is hosted on Affise. Its connection and link generator are
tickets 02 and 03; until then this is not one of the enabled adapters.
"""

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit

from app.links.merchants import PAGE_KEY_PART, SHOP_KEY_PART, Product

_SITE_HOSTS = frozenset({"cartup.com", "www.cartup.com"})
# The host of Cartup's own canonical URLs.
_CANONICAL_HOST = "cartup.com"
# Affise's tracking host for Cartup. Affiliates' links live here, in a short form
# ("/UKvAE0") and a long one ("/click?pid=…&offer_id=…&path=…"); either answers with a
# redirect to the page on the site.
TRACKING_HOST = "cartup.trk2afse.com"

# One segment of a path: a product's slug, a shop's name, a part of a page's path.
# Never "." or "..", which a browser reads as a way around the path.
_NAME = r"(?!\.{1,2}(?:/|$))[A-Za-z0-9._~-]+"
# A product page, "/product/<slug>". The slug is the product: Cartup's canonical URL has
# nothing else, and a slug may or may not end in an ID.
_PRODUCT_PAGE = re.compile(rf"/product/({_NAME})/?")
# A seller's shop (a Shop link, CONTEXT.md): its home page, and nothing deeper.
_SHOP_PAGE = re.compile(rf"/shop/({_NAME})/?")
# A campaign page (a Page link, CONTEXT.md), e.g. "/sl-dpb/mega/mega-16-off-voucher".
_CAMPAIGN_PAGE = re.compile(rf"(/sl-dpb(?:/{_NAME})+)/?")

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
    id = "cartup"
    name = "Cartup"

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
        if (page := _CAMPAIGN_PAGE.fullmatch(path)) is not None:
            return _product(_key(page.group(1), kind=PAGE_KEY_PART), page.group(1))
        return None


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
