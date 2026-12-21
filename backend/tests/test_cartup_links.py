"""The Cartup adapter recognises Cartup links, and reads each one's product key and clean
URL.

The product, shop and page below are the operator's samples of 2026-12-16
(.scratch/cartup/spec.md); the click IDs are made up.
"""

import pytest

from app.links.cartup import CartupAdapter
from app.links.merchants import is_page_key, is_shop_key

KETTLE = "noha_electric_kettle_18_liter_950843133264731_7wxnzs"
TEA = "mug_free_seylon_family_blend_tea_400g"
VOUCHER_PAGE = "/sl-dpb/mega/mega-16-off-voucher"

# (url, product key, clean URL): what the link points to.
CONVERTIBLE: list[tuple[str, str, str]] = [
    # A product, as a short link leads to it: with the click's ID.
    (
        f"https://cartup.com/product/{KETTLE}?clickid=6b224305693073000179c449",
        f"cartup:{KETTLE}",
        f"https://cartup.com/product/{KETTLE}",
    ),
    (
        f"https://cartup.com/product/{KETTLE}",
        f"cartup:{KETTLE}",
        f"https://cartup.com/product/{KETTLE}",
    ),
    # A slug with no ID at its end.
    (
        f"https://cartup.com/product/{TEA}?clickid=6b224068d9505f00014c90cd",
        f"cartup:{TEA}",
        f"https://cartup.com/product/{TEA}",
    ),
    # Written other ways: the clean URL is the canonical one.
    (
        f"https://www.cartup.com/product/{TEA}",
        f"cartup:{TEA}",
        f"https://cartup.com/product/{TEA}",
    ),
    (
        f"http://cartup.com/product/{TEA}/",
        f"cartup:{TEA}",
        f"https://cartup.com/product/{TEA}",
    ),
    (
        f"https://CARTUP.COM/product/{TEA}#reviews",
        f"cartup:{TEA}",
        f"https://cartup.com/product/{TEA}",
    ),
    (
        f"https://cartup.com/product/{TEA}?utm_source=telegram&clickid=1&ref=someone",
        f"cartup:{TEA}",
        f"https://cartup.com/product/{TEA}",
    ),
    # A seller's shop.
    (
        "https://cartup.com/shop/tenda_official?clickid=6b224304d56b0c0001576a3c",
        "cartup:shop:tenda_official",
        "https://cartup.com/shop/tenda_official",
    ),
    (
        "https://www.cartup.com/shop/tenda_official/",
        "cartup:shop:tenda_official",
        "https://cartup.com/shop/tenda_official",
    ),
    # A campaign page.
    (
        f"https://cartup.com{VOUCHER_PAGE}?clickid=6b22404a8d3e840001318d0a",
        f"cartup:page:{VOUCHER_PAGE}",
        f"https://cartup.com{VOUCHER_PAGE}",
    ),
    (
        f"https://cartup.com{VOUCHER_PAGE}/",
        f"cartup:page:{VOUCHER_PAGE}",
        f"https://cartup.com{VOUCHER_PAGE}",
    ),
    (
        "https://cartup.com/sl-dpb/mega/mega-verified_2",
        "cartup:page:/sl-dpb/mega/mega-verified_2",
        "https://cartup.com/sl-dpb/mega/mega-verified_2",
    ),
    # A dashboard page.
    (
        "https://cartup.com/dashboard/vouchers?clickid=6b22404a8d3e840001318d0a",
        "cartup:page:/dashboard/vouchers",
        "https://cartup.com/dashboard/vouchers",
    ),
    (
        "https://www.cartup.com/dashboard/rewards/daily-check-in/",
        "cartup:page:/dashboard/rewards/daily-check-in",
        "https://cartup.com/dashboard/rewards/daily-check-in",
    ),
]

# Links on Cartup's tracking host: they name their target only once followed.
SHORT_LINKS = [
    "https://cartup.trk2afse.com/UKvAE0",
    "https://cartup.trk2afse.com/aElvM3",
    "http://CARTUP.TRK2AFSE.COM/Y51JWF",
    # The long form, of another affiliate's.
    f"https://cartup.trk2afse.com/click?pid=99&offer_id=7&path=%2Fproduct%2F{TEA}",
    "https://cartup.trk2afse.com/click?pid=99&offer_id=7",
]

# Cartup's other pages: Cartup links with nothing to convert.
NOTHING_TO_CONVERT = [
    "https://cartup.com/",
    "https://cartup.com",
    "https://cartup.com/cart",
    "https://cartup.com/category/watches",
    "https://cartup.com/product",
    "https://cartup.com/product/",
    f"https://cartup.com/product/{TEA}/reviews",
    "https://cartup.com/product/a%20b",
    "https://cartup.com/product/..",
    "https://cartup.com/sl-dpb/../cart",
    "https://cartup.com/shop/",
    "https://cartup.com/shop/tenda_official/products",
    "https://cartup.com/sl-dpb",
    "https://cartup.com/sl-dpb/",
    "https://cartup.com/sl-dpb//mega",
    "https://cartup.com/dashboard",
    "https://cartup.com/dashboard/",
    "https://cartup.com/dashboard/../cart",
    "https://cartup.com/Dashboard/vouchers",
    f"https://cartup.com/PRODUCT/{TEA}",
]

NOT_CARTUP = [
    "https://www.daraz.com.bd/products/walton-fan-i210987654.html",
    "https://s.daraz.com.bd/s.abc",
    f"https://notcartup.com/product/{TEA}",
    f"https://cartup.com.evil.example/product/{TEA}",
    f"https://shop.cartup.com/product/{TEA}",
    "https://blog.cartup.com/",
    "https://cartup.affise.com/v2/sign/in",
    "https://other.trk2afse.com/UKvAE0",
    "https://t.me/cartup",
    "not a link",
]


@pytest.mark.parametrize(("url", "product_key", "clean_url"), CONVERTIBLE)
def test_a_cartup_link_names_what_it_points_to(url: str, product_key: str, clean_url: str) -> None:
    adapter = CartupAdapter()

    assert adapter.matches(url)
    assert not adapter.is_short_link(url)
    product = adapter.extract(url)
    assert product is not None
    assert (product.key, product.clean_url) == (product_key, clean_url)


@pytest.mark.parametrize("url", SHORT_LINKS)
def test_a_link_on_the_tracking_host_is_a_short_link(url: str) -> None:
    adapter = CartupAdapter()

    assert adapter.matches(url)
    assert adapter.is_short_link(url)
    assert adapter.extract(url) is None


@pytest.mark.parametrize("url", NOTHING_TO_CONVERT)
def test_other_pages_of_the_site_are_cartup_links_with_nothing_to_convert(url: str) -> None:
    adapter = CartupAdapter()

    assert adapter.matches(url)
    assert not adapter.is_short_link(url)
    assert adapter.extract(url) is None


@pytest.mark.parametrize("url", NOT_CARTUP)
def test_other_links_are_not_cartup_links(url: str) -> None:
    adapter = CartupAdapter()

    assert not adapter.matches(url)
    assert not adapter.is_short_link(url)
    assert adapter.extract(url) is None


@pytest.mark.parametrize("url", [*(u for u, _, _ in CONVERTIBLE), *SHORT_LINKS, *NOT_CARTUP])
def test_cartup_has_no_freebie_link(url: str) -> None:
    assert not CartupAdapter().is_freebie_link(url)


def test_shops_and_pages_are_told_from_products_by_their_keys() -> None:
    adapter = CartupAdapter()

    def key(url: str) -> str:
        product = adapter.extract(url)
        assert product is not None
        return product.key

    shop = key("https://cartup.com/shop/tenda_official")
    page = key(f"https://cartup.com{VOUCHER_PAGE}")
    product = key(f"https://cartup.com/product/{TEA}")

    assert is_shop_key(shop) and not is_page_key(shop)
    assert is_page_key(page) and not is_shop_key(page)
    assert not is_shop_key(product) and not is_page_key(product)


@pytest.mark.parametrize("slug", ["page", "shop"])
def test_a_product_named_like_a_kind_of_link_is_still_a_product(slug: str) -> None:
    product = CartupAdapter().extract(f"https://cartup.com/product/{slug}")

    assert product is not None
    assert not is_page_key(product.key) and not is_shop_key(product.key)
    assert product.key.startswith("cartup:")
    assert product.clean_url == f"https://cartup.com/product/{slug}"


def test_a_slug_is_kept_as_it_is_written() -> None:
    adapter = CartupAdapter()

    lower = adapter.extract("https://cartup.com/product/red_mug")
    upper = adapter.extract("https://cartup.com/product/Red_Mug")

    assert lower is not None and upper is not None
    assert lower.key != upper.key
    assert upper.clean_url == "https://cartup.com/product/Red_Mug"


@pytest.mark.parametrize(
    ("path", "prefix"),
    [
        ("/product/" + "a" * 120, "cartup:sha256:"),
        ("/shop/" + "b" * 120, "cartup:shop:sha256:"),
        ("/sl-dpb/mega/" + "c" * 120, "cartup:page:sha256:"),
        ("/dashboard/" + "d" * 120, "cartup:page:sha256:"),
    ],
)
def test_a_name_too_long_for_a_product_key_is_shortened_to_a_digest(path: str, prefix: str) -> None:
    adapter = CartupAdapter()

    product = adapter.extract(f"https://cartup.com{path}?clickid=1")
    other = adapter.extract(f"https://cartup.com{path}x")

    assert product is not None and other is not None
    assert product.key.startswith(prefix)
    assert len(product.key) <= 100
    assert product.key != other.key
    # The clean URL still names the whole page.
    assert product.clean_url == f"https://cartup.com{path}"
