"""The link part of the review summary."""

from collections.abc import Sequence

from app.links.content import LocationKind
from app.links.merchants import MerchantAdapter
from app.links.pipeline import LinkResult, LinkStatus
from app.links.social import is_email_link

# Keep the summary well inside Telegram's 4096-character message limit.
_MAX_LISTED = 10
_MAX_URL_CHARS = 120


_CONVERTED = frozenset({LinkStatus.CONVERTED, LinkStatus.CACHED})


def _short(url: str) -> str:
    return url if len(url) <= _MAX_URL_CHARS else url[: _MAX_URL_CHARS - 1] + "…"


def _listed(items: list[str]) -> list[str]:
    lines = [f"• {item}" for item in items[:_MAX_LISTED]]
    if len(items) > _MAX_LISTED:
        lines.append(f"• … and {len(items) - _MAX_LISTED} more")
    return lines


def _social_removed(social: list[LinkResult]) -> str | None:
    """The kinds present: "Removed 2 social media links, 1 @mention and 1 email address."."""
    mentions = sum(1 for link in social if link.location.kind == LocationKind.MENTION)
    emails = sum(
        1
        for link in social
        if link.location.kind == LocationKind.EMAIL or is_email_link(link.original_url)
    )
    counted = [
        (len(social) - mentions - emails, "social media link", "social media links"),
        (mentions, "@mention", "@mentions"),
        (emails, "email address", "email addresses"),
    ]
    parts = [f"{n} {one if n == 1 else many}" for n, one, many in counted if n]
    if not parts:
        return None
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"Removed {listed}."


def _links(count: int) -> str:
    return f"{count} link{'s' if count != 1 else ''}"


def _item(link: LinkResult, failed: list[LinkResult], one_reason: bool) -> str:
    if not link.is_product:
        return f"{_short(link.original_url)} ({link.error})"
    if link not in failed:
        return str(link.product_key)
    return f"{link.product_key} ✗" + ("" if one_reason else f" {link.error}")


def link_summary(links: Sequence[LinkResult], adapters: Sequence[MerchantAdapter]) -> list[str]:
    """Lines listing the post's merchant links (with product keys, and whether each was
    converted) and its other links."""
    lines: list[str] = []
    for adapter in adapters:
        # A Freebie link taken out is not one of the merchant's links to publish.
        mine = [
            link
            for link in links
            if link.merchant == adapter.id and link.status != LinkStatus.FREEBIE
        ]
        if not mine:
            continue
        products = [link for link in mine if link.is_product]
        failed = [link for link in products if link.status not in _CONVERTED]
        done = len(products) == len(mine) and not failed
        lines.append(f"{adapter.name} ×{len(mine)}" + (" ✓" if done else ""))
        # One reason for every failed link is given once, in the warning.
        one_reason = len({link.error for link in failed}) == 1
        if failed:
            why = f": {failed[0].error}" if one_reason else " (reasons below)"
            lines.append(f"⚠ {len(failed)} of {_links(len(products))} failed{why}")

        lines += _listed([_item(link, failed, one_reason) for link in mine])
    if not any(link.merchant for link in links):
        names = " or ".join(adapter.name for adapter in adapters)
        lines.append(f"ℹ No {names} links found — publishing earns nothing")
    others = [link for link in links if link.status == LinkStatus.OTHER]
    if others:
        lines.append(f"Other links: {len(others)}")
        lines += _listed([_short(link.original_url) for link in others])
    removed = sum(1 for link in links if link.status == LinkStatus.REMOVED)
    if removed:
        lines.append(f"Removed {removed} link{'s' if removed > 1 else ''} to the source channel.")
    if social := _social_removed([link for link in links if link.status == LinkStatus.SOCIAL]):
        lines.append(social)
    freebies = sum(1 for link in links if link.status == LinkStatus.FREEBIE)
    if freebies:
        lines.append(
            f"🎁 Removed {freebies} Freebie link{'s' if freebies > 1 else ''}: "
            f"check the text around {'them' if freebies > 1 else 'it'}. Waits for you to publish."
        )
    return lines
