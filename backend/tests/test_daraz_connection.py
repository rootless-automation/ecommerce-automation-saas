"""The Daraz connection in the portal: paste cookies, see the status, test, disconnect and
wipe (ticket 08)."""

import base64
import json

import httpx
import pytest
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from tests.conftest import OPERATOR_TELEGRAM_ID, OTHER_OPERATOR_TELEGRAM_ID, LogIn, Portal
from tests.fake_daraz import FakeDaraz, cookie_editor_export
from tests.review_helpers import stored_text

SESSION_COOKIES = {"lzd_sid": "s3cr3t-session-id-4417", "_tb_token_": "s3cr3t-tb-token-9921"}


async def connected_operator(log_in: LogIn, fake_daraz: FakeDaraz) -> Portal:
    fake_daraz.log_in(SESSION_COOKIES)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    saved = await operator.connect_daraz(cookie_editor_export(SESSION_COOKIES))
    assert saved.status_code == 200, saved.text
    return operator


def assert_no_secret(response: httpx.Response) -> None:
    for value in SESSION_COOKIES.values():
        assert value not in response.text
        assert value not in str(response.headers)


async def test_without_cookies_daraz_is_not_connected(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    connection = (await operator.daraz_connection()).json()

    assert connection["status"] == "not_connected"
    assert connection["last_verified_at"] is None
    assert "Cookie-Editor" in connection["credential_form"]["instructions"]
    assert (connection["credential_form"]["paste"], connection["credential_form"]["input"]) == (
        "cookies",
        "text",
    )


async def test_saving_valid_cookies_makes_the_connection_active(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)

    connection = (await operator.daraz_connection()).json()

    assert connection["status"] == "active"
    assert connection["last_error"] is None
    assert connection["connected_at"]


async def test_test_connection_shows_an_affiliate_link_made_with_the_operators_cookies(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)

    tested = await operator.test_daraz()

    assert tested.status_code == 200
    body = tested.json()
    # The short link, not the app-only daraz:// deep link Daraz also answers with.
    assert body["affiliate_url"] == "https://s.daraz.com.bd/s.AFF1"
    assert body["error"] is None
    assert body["connection"]["status"] == "active"
    assert body["connection"]["last_verified_at"]
    [call] = fake_daraz.calls
    assert call.cookies == SESSION_COOKIES
    assert call.product_url.startswith("https://www.daraz.com.bd/")


async def test_a_login_redirect_on_test_marks_the_connection_expired(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)
    fake_daraz.end_session()

    tested = (await operator.test_daraz()).json()
    connection = (await operator.daraz_connection()).json()

    assert tested["affiliate_url"] is None
    assert "paste fresh cookies" in tested["error"].lower()
    assert connection["status"] == "expired"
    assert connection["last_error"] == tested["error"]
    assert connection["last_verified_at"] is None


async def test_when_daraz_has_trouble_test_shows_the_error_and_keeps_the_status(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)
    fake_daraz.fail_next(503)

    tested = (await operator.test_daraz()).json()

    assert tested["affiliate_url"] is None
    assert "503" in tested["error"]
    assert tested["connection"]["status"] == "active"
    assert tested["connection"]["last_error"] == tested["error"]


async def test_when_daraz_refuses_to_convert_test_shows_its_reason(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)
    fake_daraz.refuse_next("This product is not available for affiliate")

    tested = (await operator.test_daraz()).json()

    assert tested["affiliate_url"] is None
    assert "This product is not available for affiliate" in tested["error"]
    assert tested["connection"]["status"] == "active"


async def test_pasting_fresh_cookies_after_expiry_makes_it_active_again(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)
    fake_daraz.end_session()
    await operator.test_daraz()
    fresh = {"lzd_sid": "s3cr3t-new-session", "_tb_token_": "s3cr3t-new-token"}
    fake_daraz.log_in(fresh)

    saved = await operator.connect_daraz(cookie_editor_export(fresh))
    tested = (await operator.test_daraz()).json()

    assert saved.json()["status"] == "active"
    assert saved.json()["last_error"] is None
    assert tested["affiliate_url"]
    assert fake_daraz.calls[-1].cookies == fresh


async def test_only_cookies_that_apply_to_the_affiliate_dashboard_are_sent(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    fake_daraz.log_in(SESSION_COOKIES)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    export = json.loads(cookie_editor_export(SESSION_COOKIES))
    export += json.loads(cookie_editor_export({"host_only": "x"}, domain="adsense.daraz.com.bd"))
    export += json.loads(cookie_editor_export({"shop_only": "y"}, domain="www.daraz.com.bd"))

    await operator.connect_daraz(json.dumps(export))
    await operator.test_daraz()

    assert fake_daraz.calls[0].cookies == {**SESSION_COOKIES, "host_only": "x"}


@pytest.mark.parametrize(
    ("pasted", "reason"),
    [
        ("", "paste"),
        ("lzd_sid=abc; _tb_token_=def", "json"),
        ("[{]", "json"),
        ('{"name": "lzd_sid", "value": "abc"}', "list"),
        ("[]", "no cookies"),
        ('[{"name": "lzd_sid"}]', "name, value and domain"),
        ('[{"name": "lzd_sid", "value": 5, "domain": ".daraz.com.bd"}]', "name, value and domain"),
        ('["lzd_sid"]', "name, value and domain"),
        (cookie_editor_export({"SID": "abc"}, domain=".google.com"), "adsense.daraz.com.bd"),
        (cookie_editor_export({"shop": "abc"}, domain="www.daraz.com.bd"), "adsense.daraz.com.bd"),
        (cookie_editor_export({"evil": "abc"}, domain=".notdaraz.com.bd"), "adsense.daraz.com.bd"),
        (cookie_editor_export({"wide": "abc"}, domain=".com.bd"), "adsense.daraz.com.bd"),
    ],
    ids=[
        "empty",
        "header string",
        "broken json",
        "object",
        "empty list",
        "no value",
        "value not text",
        "not objects",
        "another site",
        "the daraz shop",
        "lookalike domain",
        "whole country domain",
    ],
)
async def test_malformed_or_foreign_cookies_are_refused_with_a_reason(
    log_in: LogIn, fake_daraz: FakeDaraz, pasted: str, reason: str
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect_daraz(pasted)

    assert saved.status_code == 422
    assert reason in saved.json()["detail"].lower()
    assert (await operator.daraz_connection()).json()["status"] == "not_connected"


async def test_a_refused_paste_keeps_the_existing_connection(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)

    await operator.connect_daraz("not cookies")
    tested = (await operator.test_daraz()).json()

    assert tested["affiliate_url"]


async def test_an_oversized_paste_is_refused(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect_daraz(cookie_editor_export({"big": "x" * 200_000}))

    assert saved.status_code == 422
    assert "too large" in saved.json()["detail"].lower()


async def test_api_responses_never_contain_the_cookies(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    fake_daraz.log_in(SESSION_COOKIES)
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    responses = [
        await operator.connect_daraz(cookie_editor_export(SESSION_COOKIES)),
        await operator.daraz_connection(),
        await operator.test_daraz(),
    ]
    fake_daraz.end_session()
    responses += [
        await operator.test_daraz(),
        await operator.daraz_connection(),
        await operator.disconnect_daraz(),
    ]

    for response in responses:
        assert_no_secret(response)


async def test_cookies_are_stored_encrypted(
    log_in: LogIn, fake_daraz: FakeDaraz, app: FastAPI
) -> None:
    await connected_operator(log_in, fake_daraz)

    stored = await stored_text(app)

    for value in SESSION_COOKIES.values():
        assert value not in stored
        assert value.encode().hex() not in stored


async def test_disconnect_and_wipe(log_in: LogIn, fake_daraz: FakeDaraz, app: FastAPI) -> None:
    fake_daraz.log_in(SESSION_COOKIES)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    stored_before = await stored_text(app)
    await operator.connect_daraz(cookie_editor_export(SESSION_COOKIES))

    disconnected = await operator.disconnect_daraz()
    connection = (await operator.daraz_connection()).json()
    tested = await operator.test_daraz()

    assert disconnected.status_code == 204
    assert connection["status"] == "not_connected"
    assert tested.status_code == 409
    assert fake_daraz.calls == []
    # Nothing of the connection is left in storage.
    assert await stored_text(app) == stored_before


async def test_testing_without_a_connection_is_refused(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    tested = await operator.test_daraz()

    assert tested.status_code == 409
    assert "paste" in tested.json()["detail"].lower()
    assert fake_daraz.calls == []


async def test_operators_cannot_read_or_change_each_others_connection(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)
    other = await log_in(OTHER_OPERATOR_TELEGRAM_ID)

    others_view = (await other.daraz_connection()).json()
    others_test = await other.test_daraz()
    await other.disconnect_daraz()
    operators_view = (await operator.daraz_connection()).json()
    operators_test = (await operator.test_daraz()).json()

    assert others_view["status"] == "not_connected"
    assert others_test.status_code == 409
    assert operators_view["status"] == "active"
    assert operators_test["affiliate_url"]
    assert len(fake_daraz.calls) == 1


async def test_another_operators_cookies_are_kept_apart(
    log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await connected_operator(log_in, fake_daraz)
    other = await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    others_cookies = {"lzd_sid": "other-session", "_tb_token_": "other-token"}
    await other.connect_daraz(cookie_editor_export(others_cookies))

    await operator.test_daraz()

    assert fake_daraz.calls[0].cookies == SESSION_COOKIES


async def test_connection_changes_need_the_csrf_token(log_in: LogIn, fake_daraz: FakeDaraz) -> None:
    operator = await connected_operator(log_in, fake_daraz)

    forged = [
        await operator.http.put(
            "/api/connections/daraz", json={"cookies": cookie_editor_export({"a": "b"})}
        ),
        await operator.http.post("/api/connections/daraz/test"),
        await operator.http.delete("/api/connections/daraz"),
    ]

    assert [r.status_code for r in forged] == [403] * 3
    assert fake_daraz.calls == []
    assert (await operator.daraz_connection()).json()["status"] == "active"


async def test_unknown_merchants_are_not_found(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    response = await operator.http.get("/api/connections/amazon")

    assert response.status_code == 404


async def test_connections_need_a_logged_in_operator(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/connections/daraz")

    assert response.status_code == 401


@pytest.mark.settings(credentials_master_key="")
async def test_without_a_master_key_cookies_are_not_saved(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect_daraz(cookie_editor_export(SESSION_COOKIES))

    assert saved.status_code == 503
    assert (await operator.daraz_connection()).json()["status"] == "not_connected"


@pytest.mark.parametrize("key", ["not base64!", base64.b64encode(b"too short").decode()])
def test_a_malformed_master_key_stops_the_service_at_start(settings: Settings, key: str) -> None:
    with pytest.raises(ValueError, match="CREDENTIALS_MASTER_KEY"):
        create_app(settings.model_copy(update={"credentials_master_key": key}))


async def test_cookies_saved_under_another_master_key_ask_to_be_pasted_again(
    log_in: LogIn, fake_daraz: FakeDaraz, settings: Settings
) -> None:
    operator = await connected_operator(log_in, fake_daraz)
    # The service restarts with a new master key.
    rekeyed = create_app(
        settings.model_copy(update={"credentials_master_key": base64.b64encode(bytes(32)).decode()})
    )
    async with (
        rekeyed.router.lifespan_context(rekeyed),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=rekeyed),
            base_url="https://app.test",
            cookies=operator.http.cookies,
        ) as browser,
    ):
        tested = await browser.post(
            "/api/connections/daraz/test", headers={"X-CSRF-Token": operator.csrf_token}
        )

    assert tested.status_code == 409
    assert "connect again" in tested.json()["detail"].lower()
    assert fake_daraz.calls == []


async def test_a_paste_sent_as_json_instead_of_text_is_refused_without_echoing_it(
    log_in: LogIn,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.http.put(
        "/api/connections/daraz",
        json={"cookies": json.loads(cookie_editor_export(SESSION_COOKIES))},
        headers={"X-CSRF-Token": operator.csrf_token},
    )

    assert saved.status_code == 422
    assert_no_secret(saved)
