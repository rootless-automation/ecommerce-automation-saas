"""The link pipeline (merchant-agnostic): finds every link in a forwarded post and works
out what each one is."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, ClassVar, Self

from app.links import telegram
from app.links.content import FoundLink, Location, LocationKind, find_links, remove
from app.links.expander import ExpansionError, LinkExpander
from app.links.merchants import MerchantAdapter
from app.links.social import is_email_link, is_social_link
from app.telegram.updates import ForwardedContent, SourceChannel


class LinkStatus(StrEnum):
    # A merchant product link, waiting to be converted.
    PENDING = "pending"
    # Converted into the operator's affiliate link by the merchant's link generator…
    CONVERTED = "converted"
    # … or with the affiliate link made for the same product earlier.
    CACHED = "cached"
    # Not converted (`error` says why): published with its clean URL unless retried.
    FAILED = "failed"
    # A merchant link that names no product: one of its other pages, or a short link
    # that could not be expanded (`error` says which).
    UNRESOLVED = "unresolved"
    # Not a link of an enabled merchant: kept as it is.
    OTHER = "other"
    # A link or mention pointing back to the source channel: taken out of the post, with
    # its line when no other link is on it.
    REMOVED = "removed"
    # A Freebie link (CONTEXT.md): taken out of a post with something to convert; any
    # other post with one is skipped whole, and its links never stored.
    FREEBIE = "freebie"
    # A Social link (CONTEXT.md), @mentions and email addresses included: taken out of the
    # post, with its line when no other link is on it.
    SOCIAL = "social"


@dataclass(frozen=True)
class LinkResult:
    """What the pipeline made of one link. Locations of links still in the post are in
    the processed post; those of removed links are in the forwarded one."""

    location: Location
    original_url: str
    status: LinkStatus
    # Where the link led once expanded (shorteners), when that differs.
    resolved_url: str | None = None
    merchant: str | None = None
    product_key: str | None = None
    clean_url: str | None = None
    affiliate_url: str | None = None
    error: str | None = None
    # Expanding it failed. Known while the post is processed (to sort a post with a
    # Freebie link), not stored.
    unexpanded: bool = field(default=False, compare=False)

    # The keys of to_json(), also the columns of its stored row (app.models.LinkResultRow).
    FIELDS: ClassVar[tuple[str, ...]] = (
        "location",
        "original_url",
        "status",
        "resolved_url",
        "merchant",
        "product_key",
        "clean_url",
        "affiliate_url",
        "error",
    )

    def to_json(self) -> dict[str, Any]:
        return {
            "location": self.location.to_json(),
            "original_url": self.original_url,
            "status": self.status.value,
            "resolved_url": self.resolved_url,
            "merchant": self.merchant,
            "product_key": self.product_key,
            "clean_url": self.clean_url,
            "affiliate_url": self.affiliate_url,
            "error": self.error,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        return cls(
            location=Location.from_json(data["location"]),
            original_url=data["original_url"],
            status=LinkStatus(data["status"]),
            resolved_url=data.get("resolved_url"),
            merchant=data.get("merchant"),
            product_key=data.get("product_key"),
            clean_url=data.get("clean_url"),
            affiliate_url=data.get("affiliate_url"),
            error=data.get("error"),
        )

    @property
    def is_product(self) -> bool:
        """A merchant product link: one to convert, converted, or failed."""
        return self.status in _PRODUCT_STATUSES

    @property
    def may_hide_a_product(self) -> bool:
        """A merchant's short link that could not be expanded: where it leads is unknown."""
        return self.status == LinkStatus.UNRESOLVED and self.unexpanded

    @property
    def published_url(self) -> str | None:
        """What a product link becomes in the published post: the operator's affiliate
        link, or the clean URL while it has none (so no other affiliate is credited)."""
        if not self.is_product:
            return None
        return self.affiliate_url or self.clean_url


_PRODUCT_STATUSES = frozenset(
    {LinkStatus.PENDING, LinkStatus.CONVERTED, LinkStatus.CACHED, LinkStatus.FAILED}
)


class Skip(StrEnum):
    """Why a post is skipped whole: no draft is made of it, and nothing remembered."""

    # A Freebie link, and nothing else to convert (CONTEXT.md).
    ONLY_FREEBIE = "only_freebie"
    # No text or media left once its links were taken out.
    NOTHING_LEFT = "nothing_left"


_TAKEN_OUT = frozenset({LinkStatus.REMOVED, LinkStatus.FREEBIE, LinkStatus.SOCIAL})
# Taken out with their lines when no link that stays is on them (a Freebie link alone).
_WITH_THEIR_LINES = frozenset({LinkStatus.REMOVED, LinkStatus.SOCIAL})


@dataclass(frozen=True)
class ProcessedPost:
    content: ForwardedContent
    links: list[LinkResult]

    @property
    def freebie_link(self) -> str | None:
        """The post's first Freebie link (where a short link led), if it has one."""
        return next(
            (
                link.resolved_url or link.original_url
                for link in self.links
                if link.status == LinkStatus.FREEBIE
            ),
            None,
        )

    @property
    def skip(self) -> Skip | None:
        """Why the post is skipped whole, if it is. With a Freebie link and no product or
        Page link of an enabled merchant, nor a short link of one that could not be
        expanded (it may lead to a product), there is nothing to publish; otherwise its
        Freebie links were taken out. A post emptied by taking out its links (a WhatsApp
        line and nothing else, say) can't be sent at all."""
        if self.freebie_link is not None and not any(
            link.is_product or link.may_hide_a_product for link in self.links
        ):
            return Skip.ONLY_FREEBIE
        if (
            not (self.content.text or "").strip()
            and not self.content.media
            and any(link.status in _TAKEN_OUT for link in self.links)
        ):
            return Skip.NOTHING_LEFT
        return None


def _absolute(url: str) -> str:
    """Telegram marks "daraz.com.bd/…" as a URL too; give it a scheme to parse it."""
    return url if "://" in url or is_email_link(url) else "https://" + url


async def process(
    content: ForwardedContent,
    *,
    adapters: Sequence[MerchantAdapter],
    expander: LinkExpander,
) -> ProcessedPost:
    """Find every link in the post and work out what each one is; take out those that
    point back to the source channel and the Social links (each with its line when nothing
    else is linked there), and the Freebie links of a post with something to convert
    (`ProcessedPost.skip`). Links are looked at concurrently."""
    router = _Router(adapters, expander, content.source_channel)
    classified = await asyncio.gather(*(router.classify(f) for f in find_links(content)))
    links = list(classified)
    removal = remove(
        content,
        [link.location for link in links if link.status in _TAKEN_OUT],
        whole_lines=[link.location for link in links if link.status in _WITH_THEIR_LINES],
    )
    return ProcessedPost(
        removal.content,
        [
            link
            if link.status in _TAKEN_OUT
            else replace(link, location=removal.relocate(link.location))
            for link in links
        ],
    )


@dataclass(frozen=True)
class _Router:
    adapters: Sequence[MerchantAdapter]
    expander: LinkExpander
    source: SourceChannel | None

    async def classify(self, found: FoundLink) -> LinkResult:
        link = LinkResult(found.location, found.url, LinkStatus.OTHER)
        if found.location.kind == LocationKind.MENTION:
            if self.source is not None and telegram.mentions(found.url, self.source):
                return replace(link, status=LinkStatus.REMOVED)
            return replace(link, status=LinkStatus.SOCIAL)
        if found.location.kind == LocationKind.EMAIL:
            return replace(link, status=LinkStatus.SOCIAL)
        url = _absolute(found.url)
        adapter = self._adapter(url)
        if not self._understood(url):
            # A shortener, a merchant's short link, or a host nobody knows: see where
            # it leads.
            try:
                resolved = await self.expander.expand(url, arrived=self._understood)
            except ExpansionError as error:
                if adapter is None:
                    return replace(link, error=f"could not expand: {error}", unexpanded=True)
                return replace(
                    link,
                    status=LinkStatus.UNRESOLVED,
                    merchant=adapter.id,
                    error=f"could not expand: {error}",
                    unexpanded=True,
                )
            if resolved != url:
                link = replace(link, resolved_url=resolved)
                url, adapter = resolved, self._adapter(resolved)
        if self.source is not None and telegram.points_to(url, self.source):
            return replace(link, status=LinkStatus.REMOVED)
        if (freebie := self._freebie_adapter(url)) is not None:
            return replace(link, status=LinkStatus.FREEBIE, merchant=freebie.id)
        if is_social_link(url):
            return replace(link, status=LinkStatus.SOCIAL)
        if adapter is None:
            return link
        product = adapter.extract(url)
        if product is None:
            return replace(
                link,
                status=LinkStatus.UNRESOLVED,
                merchant=adapter.id,
                error="not a product, page or shop",
            )
        return replace(
            link,
            status=LinkStatus.PENDING,
            merchant=adapter.id,
            product_key=product.key,
            clean_url=product.clean_url,
        )

    def _adapter(self, url: str) -> MerchantAdapter | None:
        return next((a for a in self.adapters if a.matches(url)), None)

    def _freebie_adapter(self, url: str) -> MerchantAdapter | None:
        return next((a for a in self.adapters if a.is_freebie_link(url)), None)

    def _understood(self, url: str) -> bool:
        """The URL says what it is without being fetched: a merchant's page (not a short
        link), a Freebie link, or a Social link (Telegram links included)."""
        if self._freebie_adapter(url) is not None or is_social_link(url):
            return True
        adapter = self._adapter(url)
        return adapter is not None and not adapter.is_short_link(url)
