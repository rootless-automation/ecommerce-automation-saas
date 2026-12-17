"""A fake Affise, the platform Cartup's affiliate program is hosted on
(api-cartup.affise.com), installed at the outbound HTTP layer with respx: the offers an
account may promote, the account behind a key, and the dashboard's short-link generator.

The request and answer shapes are the real ones, observed on 2026-12-16
(.scratch/cartup/spec.md).
"""

import itertools
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx
import respx

API = "https://api-cartup.affise.com"
TRACKING = "https://cartup.trk2afse.com"

# The API key, affiliate ID and offer of a test's (first) operator.
API_KEY = "0123456789abcdef0123456789abcdef"
AFFILIATE_ID = 17
OFFER_ID = 7

# What the account behind a key is, to Affise: none of it may be stored or logged.
PERSONAL_EMAIL = "operator-private@example.com"


@dataclass
class ShortLinkCall:
    affiliate_id: int
    offer_id: int
    # The page's path, as the call named it (decoded).
    path: str
    api_key: str


@dataclass
class FakeAffise:
    # API key -> (affiliate ID, IDs of the account's live offers).
    accounts: dict[str, tuple[int, list[int]]] = field(default_factory=dict)
    # Short-link calls the fake answered with a link.
    calls: list[ShortLinkCall] = field(default_factory=list)
    # The key of every session check that reached Affise, answered or refused.
    session_checks: list[str | None] = field(default_factory=list)
    # The key of every request that reached Affise, answered or refused.
    sent: list[str | None] = field(default_factory=list)
    _fail: list[int] = field(default_factory=list)
    _answer_next: list[httpx.Response] = field(default_factory=list)
    _codes: Any = field(default_factory=lambda: itertools.count(1))
    # (affiliate ID, offer ID, path) -> the code of the short link made for it. The same again gets
    # the same link, as on Affise.
    links: dict[tuple[int, int, str], str] = field(default_factory=dict)

    def install(self, router: respx.MockRouter) -> None:
        router.route(host="api-cartup.affise.com").mock(side_effect=self._handle)

    def issue_key(
        self,
        api_key: str = API_KEY,
        *,
        affiliate_id: int = AFFILIATE_ID,
        offers: list[int] | None = None,
    ) -> None:
        """An affiliate account with this API key, promoting these live offers (one, by
        default)."""
        self.accounts[api_key] = (affiliate_id, [OFFER_ID] if offers is None else offers)

    def revoke_key(self, api_key: str | None = None) -> None:
        """Affise no longer knows the key (every key, by default)."""
        for key in [api_key] if api_key else list(self.accounts):
            self.accounts.pop(key, None)

    def fail_next(self, status: int, *, times: int = 1) -> None:
        """The next `times` requests fail with this status (Affise having trouble)."""
        self._fail += [status] * times

    def answer_next(self, response: httpx.Response) -> None:
        """The next request with a known key gets this answer, whatever it asked."""
        self._answer_next.append(response)

    def made_for(self, path: str, *, affiliate_id: int = AFFILIATE_ID) -> str:
        """The short link made for the affiliate's page."""
        return f"{TRACKING}/{self.links[(affiliate_id, OFFER_ID, path)]}"

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        api_key = request.headers.get("api-key")
        self.sent.append(api_key)
        path = request.url.path
        if path == "/3.2/partner/me":
            self.session_checks.append(api_key)
        if self._fail:
            return httpx.Response(self._fail.pop(0), text="<html>Bad gateway</html>")
        if api_key is None:
            return httpx.Response(403, json={"status": 2, "error": "Access denied"})
        if api_key not in self.accounts:
            return httpx.Response(403, json={"status": 2, "error": "Invalid token"})
        if self._answer_next:
            return self._answer_next.pop(0)
        affiliate_id, offers = self.accounts[api_key]
        if request.method == "GET" and path == "/3.2/partner/me":
            return httpx.Response(
                200,
                json={
                    "is_token_valid": True,
                    "client_name": "cartup",
                    "user_info": {"email": PERSONAL_EMAIL, "phone": "+8801700000000"},
                },
            )
        if request.method == "GET" and path == "/3.0/partner/live-offers":
            return httpx.Response(
                200,
                json={
                    "status": 1,
                    "offers": [
                        {
                            "id": offer_id,
                            "offer_id": str(offer_id),
                            "title": "Cartup_Affiliate_web_app",
                            "link": f"{TRACKING}/click?pid={affiliate_id}&offer_id={offer_id}",
                        }
                        for offer_id in offers
                    ],
                    "pagination": {"page": 1, "per_page": 50, "total_count": len(offers)},
                },
            )
        parts = path.strip("/").split("/")
        if (
            request.method == "POST"
            and parts[:2] == ["ui", "offers"]
            and parts[3:] == ["short-tracking-uri"]
        ):
            body = json.loads(request.content)
            uri = parse_qs(body["full_uri"])
            call = ShortLinkCall(
                affiliate_id=body["affiliate_id"],
                offer_id=int(parts[2]),
                path=uri["path"][0],
                api_key=api_key,
            )
            # As the dashboard sends it: the same affiliate and offer in the body, the
            # URI and the address.
            if (
                call.affiliate_id != affiliate_id
                or call.offer_id not in offers
                or uri["pid"] != [str(affiliate_id)]
                or uri["offer_id"] != [str(call.offer_id)]
            ):
                return httpx.Response(403, json={"status": 2, "error": "Access denied"})
            self.calls.append(call)
            code = self.links.setdefault(
                (call.affiliate_id, call.offer_id, call.path),
                f"A{call.affiliate_id}x{next(self._codes)}",
            )
            return httpx.Response(200, json={"short_uri": code})
        return httpx.Response(404, json={"status": 2, "error": "Not found"})
