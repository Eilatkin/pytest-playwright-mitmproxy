"""Fast unit tests for the mitmproxy addon (no browser or internet needed)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mitmproxy import http
from mitmproxy.test import tflow

from mitmproxy_addon import (
    BLOCKED_UNMOCKED_GOOGLE_VALUE,
    BLOCKED_VALUE,
    DEFAULT_HOMEPAGE_HTML_PATH,
    DEFAULT_HTML_PATH,
    MOCK_HOMEPAGE_VALUE,
    MOCK_SOURCE_VALUE,
    GoogleSearchMockAddon,
    is_google_host,
)
from scripts.generate_mock_fixture import (
    DEFAULT_HOMEPAGE_SOURCE,
    DEFAULT_SOURCE,
    build_homepage_html,
    build_search_results_html,
)


def make_flow(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> http.HTTPFlow:
    flow = tflow.tflow()
    flow.request = http.Request.make(method, url, headers=headers or {})
    return flow


@pytest.fixture
def addon(tmp_path: Path) -> GoogleSearchMockAddon:
    return GoogleSearchMockAddon(
        html_path=DEFAULT_HTML_PATH,
        homepage_html_path=DEFAULT_HOMEPAGE_HTML_PATH,
        journal_path=tmp_path / "journal.jsonl",
        live_homepage=False,
    )


def read_journal(addon: GoogleSearchMockAddon) -> list[dict]:
    assert addon.journal_path is not None
    return [
        json.loads(line)
        for line in addon.journal_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_google_search_is_served_from_local_html_fixture(
    addon: GoogleSearchMockAddon,
) -> None:
    flow = make_flow(
        "https://www.google.com/search?q=pytest+playwright+mitmproxy&hl=en"
    )
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.status_code == 200
    assert flow.response.content == DEFAULT_HTML_PATH.read_bytes()
    assert flow.response.headers["Content-Type"] == "text/html; charset=utf-8"
    assert flow.response.headers["x-mitmproxy-mock"] == MOCK_SOURCE_VALUE
    assert "no-store" in flow.response.headers["Cache-Control"]

    entries = read_journal(addon)
    assert len(entries) == 1
    assert entries[0]["action"] == "mock_search"
    assert entries[0]["query"]["q"] == ["pytest playwright mitmproxy"]
    assert entries[0]["query"]["hl"] == ["en"]


def test_search_stays_mocked_even_in_live_homepage_mode(tmp_path: Path) -> None:
    addon = GoogleSearchMockAddon(
        html_path=DEFAULT_HTML_PATH,
        homepage_html_path=DEFAULT_HOMEPAGE_HTML_PATH,
        journal_path=tmp_path / "live.jsonl",
        live_homepage=True,
    )
    flow = make_flow("https://www.google.com/search?q=abc")
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.headers["x-mitmproxy-mock"] == MOCK_SOURCE_VALUE
    assert flow.response.content == DEFAULT_HTML_PATH.read_bytes()


def test_head_request_to_search_has_no_body(addon: GoogleSearchMockAddon) -> None:
    flow = make_flow("https://www.google.com/search?q=test", method="HEAD")
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.status_code == 200
    assert flow.response.content == b""
    assert flow.response.headers["x-mitmproxy-mock"] == MOCK_SOURCE_VALUE


@pytest.mark.parametrize("host", ["google.com", "www.google.com", "www.google.co.uk", "google.de"])
def test_regional_google_search_is_mocked(addon: GoogleSearchMockAddon, host: str) -> None:
    flow = make_flow(f"https://{host}/search?q=abc")
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.headers["x-mitmproxy-mock"] == MOCK_SOURCE_VALUE


@pytest.mark.parametrize("path", ["/", "/webhp", "/?hl=en"])
def test_homepage_shell_is_served_locally_in_isolated_mode(
    addon: GoogleSearchMockAddon, path: str
) -> None:
    flow = make_flow(f"https://www.google.com{path}")
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.headers["x-mitmproxy-mock"] == MOCK_HOMEPAGE_VALUE
    assert flow.response.content == DEFAULT_HOMEPAGE_HTML_PATH.read_bytes()
    assert read_journal(addon)[-1]["action"] == "mock_homepage"


def test_unmocked_google_request_is_blocked_in_isolated_mode(
    addon: GoogleSearchMockAddon,
) -> None:
    flow = make_flow("https://www.google.com/xjs/_/js/k=xjs.s.en.js")
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.headers["x-mitmproxy-blocked"] == BLOCKED_UNMOCKED_GOOGLE_VALUE
    assert read_journal(addon)[-1]["action"] == "block_unmocked_google"


def test_live_homepage_mode_passes_google_pages_through_with_consent_cookie(
    tmp_path: Path,
) -> None:
    addon = GoogleSearchMockAddon(
        html_path=DEFAULT_HTML_PATH,
        homepage_html_path=DEFAULT_HOMEPAGE_HTML_PATH,
        journal_path=tmp_path / "journal.jsonl",
        live_homepage=True,
    )
    flow = make_flow(
        "https://www.google.com/?hl=en",
        headers={"Cookie": "NID=existing-cookie"},
    )
    addon.request(flow)

    assert flow.response is None  # mitmproxy will pass it to upstream
    cookies = flow.request.headers["Cookie"]
    assert "NID=existing-cookie" in cookies
    assert "SOCS=CAI" in cookies

    flow_with_socs = make_flow(
        "https://www.google.com/images/logo.png",
        headers={"Cookie": "SOCS=existing-value"},
    )
    addon.request(flow_with_socs)
    assert flow_with_socs.response is None
    assert flow_with_socs.request.headers["Cookie"].count("SOCS=") == 1


def test_consent_interstitial_redirects_back_to_google(
    addon: GoogleSearchMockAddon,
) -> None:
    flow = make_flow("https://consent.google.com/m?continue=https://www.google.com")
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.status_code == 302
    assert flow.response.headers["Location"] == "https://www.google.com/?hl=en&gl=us"
    assert "SOCS=CAI" in flow.response.headers["Set-Cookie"]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/search?q=not-google",
        "https://evilgoogle.com/search?q=lookalike",
        "https://google.com.evil.example/search?q=lookalike",
        "https://www.google-analytics.com/g/collect",
    ],
)
def test_external_and_lookalike_hosts_are_blocked(
    addon: GoogleSearchMockAddon, url: str
) -> None:
    flow = make_flow(url)
    addon.request(flow)

    assert flow.response is not None
    assert flow.response.status_code == 200
    assert flow.response.headers["x-mitmproxy-blocked"] == BLOCKED_VALUE
    assert "x-mitmproxy-mock" not in flow.response.headers
    assert read_journal(addon)[-1]["action"] == "block_external"


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("google.com", True),
        ("www.google.com", True),
        ("www.google.co.uk", True),
        ("notgoogle.com", False),
        ("google.com.attacker.tld", False),
        ("example.com", False),
    ],
)
def test_is_google_host(host: str, expected: bool) -> None:
    assert is_google_host(host) is expected


def test_committed_fixtures_match_mock_source_data() -> None:
    data = json.loads(DEFAULT_SOURCE.read_text(encoding="utf-8"))
    assert DEFAULT_HTML_PATH.read_text(encoding="utf-8") == build_search_results_html(data)

    homepage_data = json.loads(DEFAULT_HOMEPAGE_SOURCE.read_text(encoding="utf-8"))
    assert (
        DEFAULT_HOMEPAGE_HTML_PATH.read_text(encoding="utf-8")
        == build_homepage_html(homepage_data)
    )
