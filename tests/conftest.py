from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Generator

import pytest
from playwright.sync_api import Browser, Page

from mitmproxy_addon import DEFAULT_HOMEPAGE_HTML_PATH, DEFAULT_HTML_PATH
from proxy_manager import MitmProxyServer

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def mock_html_path() -> Path:
    return DEFAULT_HTML_PATH


@pytest.fixture(scope="session")
def mock_homepage_html_path() -> Path:
    return DEFAULT_HOMEPAGE_HTML_PATH


@pytest.fixture(scope="session")
def mock_search_data(project_root: Path) -> dict[str, Any]:
    source = project_root / "mock_data" / "search_results.json"
    return json.loads(source.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def mitmproxy_server() -> Generator[MitmProxyServer, None, None]:
    """Hermetic proxy: both home page shell and /search come from local files."""
    with MitmProxyServer(live_homepage=False) as server:
        yield server


@pytest.fixture(scope="session")
def browser_context_args(
    browser_context_args: dict[str, Any],
    mitmproxy_server: MitmProxyServer,
) -> dict[str, Any]:
    """Route every Playwright browser context through mitmdump.

    * ``ignore_https_errors`` lets Chromium accept mitmproxy's local CA without
      installing the certificate into the operating system trust store.
    * ``service_workers='block'`` prevents cached service-worker responses from
      bypassing the proxy.
    """
    return {
        **browser_context_args,
        "proxy": {"server": mitmproxy_server.server},
        "ignore_https_errors": True,
        "service_workers": "block",
        "locale": "en-US",
        "extra_http_headers": {"Accept-Language": "en-US,en;q=0.9"},
    }


@pytest.fixture(scope="session")
def browser_type_launch_args(
    browser_type_launch_args: dict[str, Any],
) -> dict[str, Any]:
    """Disable Chromium background calls and QUIC for deterministic proxying."""
    extra_args = [
        "--disable-quic",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-sync",
        "--no-first-run",
    ]
    existing = list(browser_type_launch_args.get("args", []))
    return {**browser_type_launch_args, "args": [*existing, *extra_args]}


@pytest.fixture(autouse=True)
def _clean_proxy_journal(
    mitmproxy_server: MitmProxyServer,
) -> None:
    # Function-scoped pages/contexts from the previous test are closed before
    # the next test's setup begins, so this journal belongs only to this test.
    mitmproxy_server.clear_journal()


@pytest.fixture
def live_homepage_page(
    browser: Browser,
    pytestconfig: pytest.Config,
) -> Generator[tuple[Page, MitmProxyServer], None, None]:
    """Separate proxy + context that allow live Google shell passthrough.

    Kept separate from ``mitmproxy_server`` so running opt-in live tests never
    changes the hermetic behaviour of the main proxy fixture.
    """
    if not pytestconfig.getoption("--live-homepage"):
        pytest.skip("Pass --live-homepage to run against the live Google home page")

    server = MitmProxyServer(live_homepage=True).start()
    context = browser.new_context(
        proxy={"server": server.server},
        ignore_https_errors=True,
        service_workers="block",
        locale="en-US",
    )
    try:
        yield context.new_page(), server
    finally:
        context.close()
        server.stop()
