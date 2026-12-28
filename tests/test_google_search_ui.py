"""End-to-end UI tests for google.com with /search mocked by mitmproxy.

By default every test is hermetic: mitmproxy serves both the Google home page
shell and search results from pre-generated local fixtures and blocks upstream
calls. Pass ``--live-homepage`` to additionally run the opt-in test against the
live Google home page shell (its /search responses are still mocked).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlsplit

import pytest
from playwright.sync_api import Page, Response, TimeoutError as PlaywrightTimeoutError, expect

from mitmproxy_addon import (
    BLOCKED_VALUE,
    MOCK_HOMEPAGE_VALUE,
    MOCK_SOURCE_VALUE,
    is_google_host,
)
from proxy_manager import MitmProxyServer

CONSENT_BUTTON_PATTERN = re.compile(
    r"^(Accept all|I agree|Принять всё|Согласен|Alle akzeptieren|Tout accepter|Aceptar todo)$",
    re.IGNORECASE,
)


def _is_search_document(response: Response) -> bool:
    parsed = urlsplit(response.url)
    return (
        response.request.resource_type == "document"
        and is_google_host(parsed.hostname or "")
        and parsed.path == "/search"
    )


def _try_dismiss_consent(page: Page) -> bool:
    """Click Google's consent button if it is currently shown on a live page."""
    button = page.get_by_role("button", name=CONSENT_BUTTON_PATTERN).first
    known_id_button = page.locator("#L2AGLb:visible").first

    if known_id_button.count() and known_id_button.is_visible():
        known_id_button.click(timeout=5_000)
        return True
    if button.count() and button.is_visible():
        button.click(timeout=5_000)
        return True
    return False


def _assert_mocked_serp(page: Page, mock_data: dict[str, Any]) -> None:
    """Verify the Google SERP DOM renders the exact pre-generated results."""
    results = mock_data["results"]

    expect(page.locator("#search")).to_be_visible()
    expect(page.locator("#result-stats")).to_have_text(mock_data["stats_text"])
    expect(page.locator("#search .g")).to_have_count(len(results))

    # Exact list comparison also proves that no live results were appended.
    expect(page.locator("#search .g h3")).to_have_text(
        [item["title"] for item in results]
    )
    expect(page.locator("#search .g .VwiC3b")).to_have_text(
        [item["snippet"] for item in results]
    )

    links = page.locator("#search .g a.result-link")
    expect(links).to_have_count(len(results))
    for index, item in enumerate(results):
        expect(links.nth(index)).to_have_attribute("href", item["url"])
        expect(links.nth(index)).to_be_visible()


def _mocked_search_entries(mitmproxy_server: MitmProxyServer) -> list[dict[str, Any]]:
    return [
        entry
        for entry in mitmproxy_server.journal_entries()
        if entry["action"] == "mock_search"
    ]


@pytest.mark.homepage
@pytest.mark.parametrize("submit_method", ["button_click", "press_enter"])
def test_google_homepage_search_renders_pre_generated_results_offline(
    page: Page,
    mitmproxy_server: MitmProxyServer,
    mock_search_data: dict[str, Any],
    submit_method: str,
) -> None:
    # 1. Open https://www.google.com — mitmproxy serves the local home page shell.
    home_response = page.goto(
        "https://www.google.com/?hl=en&gl=us",
        wait_until="domcontentloaded",
        timeout=30_000,
    )
    assert home_response is not None
    assert home_response.headers.get("x-mitmproxy-mock") == MOCK_HOMEPAGE_VALUE

    search_box = page.locator('textarea[name="q"]:visible, input[name="q"]:visible').first
    expect(search_box).to_be_visible()

    # Use a query different from the fixture's pre-filled value: the request must
    # carry what the user typed, while the HTML response stays the static fixture.
    typed_query = "playwright mitmproxy isolated ui query"
    search_box.click()
    search_box.fill(typed_query)
    expect(search_box).to_have_value(typed_query)

    # 2. Submit the Google form like a user: button click or Enter key.
    with page.expect_response(_is_search_document, timeout=15_000) as response_info:
        if submit_method == "button_click":
            page.locator(
                'form[role="search"] button[type="submit"][name="btnK"]'
            ).click()
        else:
            search_box.press("Enter")

    response = response_info.value
    page.wait_for_url(re.compile(r"/search\?"), timeout=15_000)
    page.wait_for_load_state("domcontentloaded")

    # 3. Response came from mitmproxy and browser requested what was typed.
    assert response.status == 200
    assert response.headers.get("x-mitmproxy-mock") == MOCK_SOURCE_VALUE
    assert parse_qs(urlsplit(page.url).query).get("q", []) == [typed_query]

    # 4. UI displays only the pre-generated mock results.
    _assert_mocked_serp(page, mock_search_data)
    expect(page.locator('input[name="q"]').first).to_have_value(
        mock_search_data["query"]
    )

    # 5. Journal proves 100% network isolation: no search or other request
    #    was passed through to a live server.
    mocked_entries = _mocked_search_entries(mitmproxy_server)
    assert any(entry["query"].get("q") == [typed_query] for entry in mocked_entries)

    journal = mitmproxy_server.journal_entries()
    assert any(entry["action"] == "mock_homepage" for entry in journal)
    search_journal = [
        entry
        for entry in journal
        if entry["path"] == "/search" and is_google_host(entry["host"])
    ]
    assert search_journal
    assert all(entry["action"] == "mock_search" for entry in search_journal)
    assert not [entry for entry in journal if entry["action"] == "passthrough_google"]


def test_search_results_page_matches_pre_generated_html_fixture(
    page: Page,
    mitmproxy_server: MitmProxyServer,
    mock_search_data: dict[str, Any],
    mock_html_path: Path,
) -> None:
    query = mock_search_data["query"]
    target_url = f"https://www.google.com/search?q={quote_plus(query)}"

    response = page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)

    assert response is not None
    assert response.status == 200
    assert response.headers.get("x-mitmproxy-mock") == MOCK_SOURCE_VALUE
    # Exact match with the pre-generated fixture: no live HTML mixed in.
    assert response.text() == mock_html_path.read_text(encoding="utf-8")

    _assert_mocked_serp(page, mock_search_data)
    expect(page.locator('input[name="q"]').first).to_have_value(query)

    mocked_entries = _mocked_search_entries(mitmproxy_server)
    assert len(mocked_entries) == 1
    assert mocked_entries[0]["query"]["q"] == [query]
    assert not [
        entry
        for entry in mitmproxy_server.journal_entries()
        if entry["action"] == "passthrough_google"
    ]


def test_mock_result_links_point_to_expected_urls_without_external_fetch(
    page: Page,
    mitmproxy_server: MitmProxyServer,
    mock_search_data: dict[str, Any],
) -> None:
    query = mock_search_data["query"]
    page.goto(
        f"https://www.google.com/search?q={quote_plus(query)}",
        wait_until="domcontentloaded",
    )

    first_url = mock_search_data["results"][0]["url"]
    first_link = page.locator("#search .g a.result-link").first
    expect(first_link).to_have_attribute("href", first_url)

    with page.expect_response(
        lambda r: r.request.resource_type == "document"
        and (urlsplit(r.url).hostname or "") == "example.com",
        timeout=15_000,
    ) as response_info:
        first_link.click()

    response = response_info.value
    expect(page).to_have_url(first_url)
    # Proxy blocked the external site, proving clicks never leave the sandbox.
    assert response.headers.get("x-mitmproxy-blocked") == BLOCKED_VALUE
    assert len(_mocked_search_entries(mitmproxy_server)) == 1


def test_non_google_search_url_is_not_served_from_google_fixture(
    page: Page,
    mitmproxy_server: MitmProxyServer,
    mock_search_data: dict[str, Any],
) -> None:
    response = page.goto(
        "https://example.com/search?q=not-google",
        wait_until="domcontentloaded",
        timeout=30_000,
    )

    assert response is not None
    assert response.status == 200
    assert response.headers.get("x-mitmproxy-blocked") == BLOCKED_VALUE
    assert response.headers.get("x-mitmproxy-mock") is None

    content = page.content()
    for item in mock_search_data["results"]:
        assert item["title"] not in content

    assert _mocked_search_entries(mitmproxy_server) == []
    blocked = [
        entry
        for entry in mitmproxy_server.journal_entries()
        if entry["action"] == "block_external" and entry["host"] == "example.com"
    ]
    assert blocked and blocked[0]["path"] == "/search"


@pytest.mark.live_homepage
def test_live_google_homepage_form_submits_to_mocked_search(
    live_homepage_page: tuple[Page, MitmProxyServer],
    mock_search_data: dict[str, Any],
) -> None:
    """Opt-in smoke check that real google.com's form works with mocked /search.

    Requires internet access to Google and is skipped unless ``--live-homepage``
    is passed. Even here, search results never come from a live backend.
    """
    page, live_server = live_homepage_page
    home_response = page.goto(
        "https://www.google.com/?hl=en&gl=us",
        wait_until="domcontentloaded",
        timeout=45_000,
    )
    if home_response is not None and home_response.status >= 500:
        pytest.skip(
            f"Live Google home page shell is unreachable via mitmproxy "
            f"(HTTP {home_response.status}). Hermetic tests cover the UI offline."
        )

    search_box = page.locator('textarea[name="q"]:visible, input[name="q"]:visible').first
    try:
        search_box.wait_for(state="visible", timeout=15_000)
    except PlaywrightTimeoutError:
        _try_dismiss_consent(page)
        try:
            search_box.wait_for(state="visible", timeout=20_000)
        except PlaywrightTimeoutError as exc:
            if "502 Bad Gateway" in page.title():
                pytest.skip(f"Live Google upstream failed: {page.title()}")
            raise exc

    typed_query = "pytest playwright mitmproxy live shell"
    search_box.fill(typed_query)
    with page.expect_response(_is_search_document, timeout=30_000) as response_info:
        search_box.press("Enter")

    response = response_info.value
    page.wait_for_url(re.compile(r"/search\?"), timeout=15_000)
    assert response.status == 200
    assert response.headers.get("x-mitmproxy-mock") == MOCK_SOURCE_VALUE
    assert parse_qs(urlsplit(page.url).query).get("q") == [typed_query]

    _assert_mocked_serp(page, mock_search_data)
    mocked_entries = _mocked_search_entries(live_server)
    assert any(entry["query"].get("q") == [typed_query] for entry in mocked_entries)
