"""Seam 2: the Daraz adapter recognises Daraz links, and reads each one's product key and
clean URL.

STAND-IN SAMPLES. Ticket 02 has not yet delivered its 20 real URLs from source channels.
The rows below follow the shapes Daraz uses (short links, product pages with tracking or
with another affiliate's code, with and without a SKU, campaign and store pages). Swap in
the real samples when ticket 02 records them; the expectations follow the spec's rules.
"""

import pytest

from app.links.daraz import DarazAdapter

# (url, matches, product key, clean URL). Product key None: a Daraz page that is not a
# product. Short links match (they are Daraz links) but name no product until expanded.
SAMPLES: list[tuple[str, bool, str | None, str | None]] = [
    (
        "https://www.daraz.com.bd/products/xiaomi-redmi-note-13-i350436789-s1712345678.html",
        True,
        "daraz:350436789:1712345678",
        "https://www.daraz.com.bd/products/xiaomi-redmi-note-13-i350436789-s1712345678.html",
    ),
    (
        "https://www.daraz.com.bd/products/walton-fan-i210987654.html",
        True,
        "daraz:210987654",
        "https://www.daraz.com.bd/products/walton-fan-i210987654.html",
    ),
    (
        "https://www.daraz.com.bd/products/earbuds-i401234567-s1800000001.html"
        "?spm=a2a0e.searchlist.list.3.5f3c1b2aXyZ&search=1",
        True,
        "daraz:401234567:1800000001",
        "https://www.daraz.com.bd/products/earbuds-i401234567-s1800000001.html",
    ),
    (
        # Another affiliate's tracking.
        "https://www.daraz.com.bd/products/power-bank-i333222111-s1650000002.html"
        "?laz_trackid=2:mm_150000000_51300000_2010000000:clkgg3abc&mkttid=clkgg3abc"
        "&exlaz=e_abc%3D%3D&dsource=share&laz_share_info=123_100_200_0_100_0",
        True,
        "daraz:333222111:1650000002",
        "https://www.daraz.com.bd/products/power-bank-i333222111-s1650000002.html",
    ),
    (
        "https://www.daraz.com.bd/products/rice-cooker-i287654321.html?utm_source=telegram"
        "&utm_medium=social&utm_campaign=1111",
        True,
        "daraz:287654321",
        "https://www.daraz.com.bd/products/rice-cooker-i287654321.html",
    ),
    (
        # A fragment is not part of the product.
        "https://www.daraz.com.bd/products/t-shirt-i299999999-s1700000003.html#reviews",
        True,
        "daraz:299999999:1700000003",
        "https://www.daraz.com.bd/products/t-shirt-i299999999-s1700000003.html",
    ),
    (
        # No www, plain http: the clean URL is the canonical one.
        "http://daraz.com.bd/products/smart-watch-i366666666.html?spm=abc",
        True,
        "daraz:366666666",
        "https://www.daraz.com.bd/products/smart-watch-i366666666.html",
    ),
    (
        # Upper-case host.
        "https://WWW.DARAZ.COM.BD/products/keyboard-i311111111-s1600000004.html",
        True,
        "daraz:311111111:1600000004",
        "https://www.daraz.com.bd/products/keyboard-i311111111-s1600000004.html",
    ),
    (
        # A product page whose name part is empty.
        "https://www.daraz.com.bd/products/-i344444444.html",
        True,
        "daraz:344444444",
        "https://www.daraz.com.bd/products/-i344444444.html",
    ),
    (
        # The name part is in Bengali (percent-encoded).
        "https://www.daraz.com.bd/products/%E0%A6%B6%E0%A6%BE%E0%A6%A1%E0%A6%BC%E0%A6%BF"
        "-i355555555-s1750000005.html?spm=x",
        True,
        "daraz:355555555:1750000005",
        "https://www.daraz.com.bd/products/%E0%A6%B6%E0%A6%BE%E0%A6%A1%E0%A6%BC%E0%A6%BF"
        "-i355555555-s1750000005.html",
    ),
    (
        # Mobile share links sometimes carry the IDs only in the path.
        "https://www.daraz.com.bd/products/i377777777-s1760000006.html",
        True,
        "daraz:377777777:1760000006",
        "https://www.daraz.com.bd/products/i377777777-s1760000006.html",
    ),
    # Short links: Daraz links, but the product is only known once expanded.
    ("https://s.daraz.com.bd/s.ZK4Ab", True, None, None),
    ("https://s.daraz.com.bd/s.Yq9Lm?share=1", True, None, None),
    ("https://c.daraz.com.bd/t/c.YyAbC", True, None, None),
    ("https://c.daraz.com.bd/t/c.0Bz7Q?sub_aff_id=someone", True, None, None),
    # A seller's shop (a Shop link): converted, its home page whatever the link carried.
    (
        "https://www.daraz.com.bd/shop/walton-official-store/",
        True,
        "daraz:shop:walton-official-store",
        "https://www.daraz.com.bd/shop/walton-official-store",
    ),
    # Daraz pages that are not products.
    ("https://www.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1", True, None, None),
    ("https://www.daraz.com.bd/catalog/?q=earbuds", True, None, None),
    # Not Daraz.
    ("https://www.daraz.pk/products/earbuds-i401234567.html", False, None, None),
    ("https://evil-daraz.com.bd.example.com/products/x-i401234567.html", False, None, None),
]


def test_twenty_samples() -> None:
    assert len(SAMPLES) == 20


@pytest.mark.parametrize(("url", "matches", "product_key", "clean_url"), SAMPLES)
def test_daraz_link_recognition(
    url: str, matches: bool, product_key: str | None, clean_url: str | None
) -> None:
    daraz = DarazAdapter()

    assert daraz.matches(url) is matches
    product = daraz.extract(url)
    if product_key is None:
        assert product is None
    else:
        assert product is not None
        assert (product.key, product.clean_url) == (product_key, clean_url)


_ROUTER = "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router"
_SHARE = "%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-share"

# Freebie links: Daraz's page for sharing one person's freebie task, as operators met them
# (2026-12-09), and the same page written other ways.
FREEBIE_LINKS = [
    f"{_ROUTER}?hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1&disable_smb=true"
    f"&wh_pid={_SHARE}&taskId=54632759&ownerId=700555110010&dsource=share"
    "&laz_share_info=7066632402_0_12300_700555110010_7066634402_referral"
    "&laz_token=10d34bed396345971617cc9136e0ce76&exlaz=e_mC6GmVw4%3D&sub_aff_id=social_share"
    "&sub_id2=7066632402&sub_id3=700555110010&sub_id6=CPI_EXLAZ",
    f"{_ROUTER}?hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1&disable_smb=true"
    f"&wh_pid={_SHARE}&taskId=54640528&ownerId=700555110010&dsource=share"
    "&laz_share_info=7066629479_0_12300_700555110010_7066631479_referral"
    "&laz_token=c26819faee2710185aaf96d66131e86f&sub_aff_id=social_share&sub_id2=7066629479",
    f"{_ROUTER}?hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1&disable_smb=true"
    f"&wh_pid={_SHARE}&taskId=54628932&ownerId=700555110010&dsource=share"
    "&laz_share_info=7066625542_0_12300_700555110010_7066627542_referral"
    "&laz_token=11aedafe54768e2b56917998d5e50e1e&sub_aff_id=social_share&sub_id2=7066625542",
    f"{_ROUTER}?hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1&disable_smb=true"
    f"&wh_pid={_SHARE}&taskId=54640551&ownerId=700047183147&dsource=share"
    "&laz_share_info=7066611911_0_12300_700047183147_7066613911_referral"
    "&laz_token=49fb922c8c3df82e68c6b609edaa594e&sub_aff_id=social_share&sub_id2=7066611911",
    # Nothing but the page: the referral parameters are not what makes it one.
    f"{_ROUTER}?wh_pid={_SHARE}",
    # Not percent-encoded, upper-case host, no scheme (as Telegram marks bare links).
    f"{_ROUTER}?wh_pid=/lazada/channel/bd/slash/slash-share&taskId=1",
    f"https://PAGES.DARAZ.COM.BD/wow/gcp/route/daraz/bd/upr/router?hybrid=1&wh_pid={_SHARE}",
    f"pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid={_SHARE}",
]

# Daraz's other pages (Page links), products and short links: never Freebie links.
NOT_FREEBIE_LINKS = [
    # The freebie chooser, on the same feature.
    f"{_ROUTER}?hybrid=1&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-choose"
    "&hide_h5_title=true&spm=a2a0e.tm80335411.icons.d5_LazAuto",
    # A campaign page.
    f"{_ROUTER}?pha=true&hybrid=1"
    "&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale"
    "&spm=a2a0e.tm80335411.campaignbanner.1",
    # A channel page shared by another affiliate: the same share parameters as a freebie.
    f"{_ROUTER}?hybrid=1&wh_pid=%2Flazada%2Fchannel%2Fbd%2Felectronics-2024%2FelectroSpace"
    "&exlaz=e_TIEF94&dsource=share"
    "&laz_share_info=7066658284_1_9300_700009863871_7066660284_copy-shareoffer-campaign-default"
    "&laz_token=b1656484b345dda1bf3fad725380cbf5",
    # A page whose name only starts like the share page's, and one with no page at all.
    f"{_ROUTER}?wh_pid={_SHARE}-rules",
    f"{_ROUTER}?hybrid=1&taskId=54632759&ownerId=700555110010",
    # The page named somewhere else than in wh_pid, or on another host.
    f"{_ROUTER}?wh_pid=%2Flazada%2Fchannel%2Fbd%2Fhome&next={_SHARE}",
    f"https://www.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid={_SHARE}",
    f"https://pages.daraz.pk/wow/gcp/route/daraz/pk/upr/router?wh_pid={_SHARE}",
    f"https://pages.daraz.com.bd.example.com/router?wh_pid={_SHARE}",
    # A product shared from the app, and a short link (only known once expanded).
    "https://www.daraz.com.bd/products/power-bank-i333222111-s1650000002.html"
    "?dsource=share&laz_share_info=123_100_200_0_100_referral",
    "https://s.daraz.com.bd/s.ZK4Ab",
    "not a link",
]


@pytest.mark.parametrize("url", FREEBIE_LINKS)
def test_a_freebie_link_is_recognised(url: str) -> None:
    assert DarazAdapter().is_freebie_link(url) is True


@pytest.mark.parametrize("url", NOT_FREEBIE_LINKS)
def test_other_daraz_links_are_not_freebie_links(url: str) -> None:
    assert DarazAdapter().is_freebie_link(url) is False


_DISPLAY = "hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1"

# (url, product key, clean URL): Page links as operators met them (2026-12-09), which the
# Link Convertor converts (`.scratch/freebie-links/` ticket 02).
PAGE_LINKS: list[tuple[str, str, str]] = [
    (
        # A campaign page.
        f"{_ROUTER}?pha=true&{_DISPLAY}&wx_navbar_transparent=true"
        "&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale"
        "&spm=a2a0e.tm80335411.campaignbanner.1",
        "daraz:page:/lazada/megascenario/bd/12-12-sale-2026/12-12-sale",
        f"{_ROUTER}?pha=true&{_DISPLAY}&wx_navbar_transparent=true"
        "&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale",
    ),
    (
        # The freebie chooser: a page like any other.
        f"{_ROUTER}?{_DISPLAY}&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-choose"
        "&hide_h5_title=true&lzd_navbar_hidden=true&disable_pull_refresh=true"
        "&spm=a2a0e.tm80335411.icons.d5_LazAuto",
        "daraz:page:/lazada/channel/bd/slash/slash-choose",
        f"{_ROUTER}?{_DISPLAY}&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-choose"
        "&hide_h5_title=true&lzd_navbar_hidden=true&disable_pull_refresh=true",
    ),
    (
        # Shared by another affiliate: none of their tracking is left.
        f"{_ROUTER}?{_DISPLAY}&wh_pid=%2Flazada%2Fchannel%2Fbd%2Felectronics-2024%2FelectroSpace"
        "&exlaz=e_TIEF94%252Fg451&dsource=share"
        "&laz_share_info=7066658284_1_9300_700009863871_7066660284_copy-shareoffer"
        "&laz_token=b1656484b345dda1bf3fad725380cbf5&sub_aff_id=social_share&sub_id2=7066658284"
        "&utm_source=telegram&laz_trackid=2:mm_1&mkttid=clk&scm=1.2&clickTrackInfo=abc",
        "daraz:page:/lazada/channel/bd/electronics-2024/electroSpace",
        f"{_ROUTER}?{_DISPLAY}&wh_pid=%2Flazada%2Fchannel%2Fbd%2Felectronics-2024%2FelectroSpace",
    ),
    (
        # Only the page; plain http, upper-case host, a fragment.
        "http://PAGES.DARAZ.COM.BD/wow/gcp/route/daraz/bd/upr/router"
        "?wh_pid=/lazada/channel/bd/electronics-2024/electroSpace#top",
        "daraz:page:/lazada/channel/bd/electronics-2024/electroSpace",
        f"{_ROUTER}?wh_pid=/lazada/channel/bd/electronics-2024/electroSpace",
    ),
]


@pytest.mark.parametrize(("url", "product_key", "clean_url"), PAGE_LINKS)
def test_a_page_link_names_its_page_and_is_cleaned_of_tracking(
    url: str, product_key: str, clean_url: str
) -> None:
    daraz = DarazAdapter()

    assert daraz.matches(url) is True
    assert daraz.is_short_link(url) is False
    product = daraz.extract(url)
    assert product is not None
    assert (product.key, product.clean_url) == (product_key, clean_url)


def test_a_page_name_too_long_for_a_product_key_is_shortened_to_a_digest() -> None:
    daraz = DarazAdapter()
    long_page = "/lazada/channel/bd/" + "x" * 120

    first = daraz.extract(f"{_ROUTER}?wh_pid={long_page}&spm=a")
    again = daraz.extract(f"{_ROUTER}?hybrid=1&wh_pid={long_page}")
    other = daraz.extract(f"{_ROUTER}?wh_pid={long_page}y")

    assert first is not None and again is not None and other is not None
    assert first.key.startswith("daraz:page:") and len(first.key) <= 100
    assert first.key == again.key != other.key


@pytest.mark.parametrize(
    "url",
    [
        # Daraz pages on that host that name no page to convert.
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=",
        "https://pages.daraz.com.bd/",
        # A Freebie link is not a Page link: its post is skipped, nothing is converted.
        FREEBIE_LINKS[0],
        # No page name that could be one: blank, with control characters, or two of them.
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=+",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=%2Fsale%00",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=%2Fsale%0AOther",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=/sale;spm=1",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=/sale&wh_pid=/other",
    ],
)
def test_other_pages_on_the_pages_host_are_daraz_links_with_nothing_to_convert(url: str) -> None:
    daraz = DarazAdapter()

    assert daraz.matches(url) is True
    assert daraz.extract(url) is None


def test_tracking_written_another_way_is_still_removed_from_a_page_link() -> None:
    page = DarazAdapter().extract(f"{_ROUTER}?hybrid=1&wh_pid=/sale&utm%5Fsource=x&%73pm=y&SPM=z")

    assert page is not None
    assert page.clean_url == f"{_ROUTER}?hybrid=1&wh_pid=/sale"


def test_the_same_page_name_is_one_page_however_it_ends() -> None:
    daraz = DarazAdapter()

    plain = daraz.extract(f"{_ROUTER}?wh_pid=/lazada/channel/bd/sale")
    slashed = daraz.extract(f"{_ROUTER}?wh_pid=%2Flazada%2Fchannel%2Fbd%2Fsale%2F")

    assert plain is not None and slashed is not None
    assert plain.key == slashed.key == "daraz:page:/lazada/channel/bd/sale"


def test_a_page_name_under_another_path_is_another_page() -> None:
    daraz = DarazAdapter()

    routed = daraz.extract(f"{_ROUTER}?wh_pid=/lazada/channel/bd/sale")
    elsewhere = daraz.extract(
        "https://pages.daraz.com.bd/wow/i/bd/other?wh_pid=/lazada/channel/bd/sale"
    )

    # Its own affiliate link: never the one cached for the page behind the usual path.
    assert routed is not None and elsewhere is not None
    assert elsewhere.key.startswith("daraz:page:") and elsewhere.key != routed.key
    assert (
        elsewhere.clean_url
        == "https://pages.daraz.com.bd/wow/i/bd/other?wh_pid=/lazada/channel/bd/sale"
    )
