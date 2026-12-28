"""mitmproxy addon for isolated Google UI tests.

Loaded by mitmdump via ``-s mitmproxy_addon.py``. Configuration is passed via
environment variables so paths with spaces or non-ASCII characters work on
all platforms:

* ``GOOGLE_MOCK_HTML``           — pre-generated search results (SERP) HTML file
* ``GOOGLE_HOMEPAGE_HTML``       — pre-generated Google home page shell HTML file
* ``GOOGLE_MOCK_JOURNAL``        — optional JSON Lines log of proxy decisions
* ``GOOGLE_LIVE_HOMEPAGE``       — ``1`` to pass the Google home page shell and
                                  its static assets through from live Google
                                  (``/search`` is mocked in both modes)
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mitmproxy import http

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_HTML_PATH = PROJECT_ROOT / "fixtures" / "search_results.html"
DEFAULT_HOMEPAGE_HTML_PATH = PROJECT_ROOT / "fixtures" / "homepage.html"

MOCK_SOURCE_HEADER = "x-mitmproxy-mock"
MOCK_SOURCE_VALUE = "google-search"
MOCK_HOMEPAGE_VALUE = "google-homepage"

BLOCKED_HEADER = "x-mitmproxy-blocked"
BLOCKED_VALUE = "external"
BLOCKED_UNMOCKED_GOOGLE_VALUE = "unmocked-google"

# Matches google.com and regional domains such as google.co.uk or google.de,
# including subdomains, but never google.com.attacker.tld or notgoogle.com.
GOOGLE_HOST_RE = re.compile(
    r"(^|\.)google\.(?:[a-z]{2,}\.)?[a-z]{2,}$",
    re.IGNORECASE,
)
SEARCH_PATHS = {"/search"}
HOMEPAGE_PATHS = {"/", "/webhp"}

BLOCKED_EXTERNAL_BODY = (
    b"<!doctype html><html><body>"
    b"External request blocked by mitmproxy during isolated UI tests."
    b"</body></html>"
)


def is_google_host(host: str) -> bool:
    normalized = host.strip().rstrip(".").lower()
    return bool(GOOGLE_HOST_RE.search(normalized))


def is_search_path(path: str) -> bool:
    return urlsplit(path).path in SEARCH_PATHS


def _is_consent_host(host: str) -> bool:
    normalized = host.strip().rstrip(".").lower()
    return is_google_host(normalized) and normalized.startswith("consent.")


def _is_google_static_cdn(host: str) -> bool:
    normalized = host.strip().rstrip(".").lower()
    return normalized.endswith(".gstatic.com") or normalized == "fonts.googleapis.com"


class GoogleSearchMockAddon:
    """Answer ``/search`` (and by default ``/``) from local pre-generated files.

    mitmdump is started with ``connection_strategy=lazy``. Setting
    ``flow.response`` inside ``request`` therefore prevents mitmproxy from
    opening any upstream TCP connection for mocked requests.
    """

    def __init__(
        self,
        html_path: str | Path | None = None,
        journal_path: str | Path | None = None,
        homepage_html_path: str | Path | None = None,
        live_homepage: bool | None = None,
    ) -> None:
        configured_html = html_path or os.environ.get("GOOGLE_MOCK_HTML")
        self.html_path = Path(configured_html) if configured_html else DEFAULT_HTML_PATH

        configured_homepage = homepage_html_path or os.environ.get("GOOGLE_HOMEPAGE_HTML")
        self.homepage_html_path = (
            Path(configured_homepage)
            if configured_homepage
            else DEFAULT_HOMEPAGE_HTML_PATH
        )

        configured_journal = (
            journal_path
            if journal_path is not None
            else os.environ.get("GOOGLE_MOCK_JOURNAL")
        )
        self.journal_path = Path(configured_journal) if configured_journal else None

        if live_homepage is None:
            live_homepage = os.environ.get("GOOGLE_LIVE_HOMEPAGE", "0").strip().lower() in {
                "1",
                "true",
                "yes",
            }
        self.live_homepage = live_homepage
        self._journal_lock = threading.Lock()

    @staticmethod
    def _mock_html_response(body: bytes, source_value: str) -> http.Response:
        return http.Response.make(
            200,
            body,
            headers={
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
                MOCK_SOURCE_HEADER: source_value,
            },
        )

    @staticmethod
    def _blocked_response(header_value: str, body: bytes) -> http.Response:
        return http.Response.make(
            200,
            body,
            headers={
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-store",
                BLOCKED_HEADER: header_value,
            },
        )

    def _write_journal(self, flow: http.HTTPFlow, action: str) -> None:
        if self.journal_path is None:
            return

        url = flow.request.pretty_url
        parsed = urlsplit(url)
        record = {
            "timestamp": time.time(),
            "action": action,
            "method": flow.request.method,
            "url": url,
            "host": flow.request.pretty_host.lower(),
            "path": parsed.path,
            "query": parse_qs(parsed.query, keep_blank_values=True),
        }
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._journal_lock:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            with self.journal_path.open("a", encoding="utf-8") as stream:
                stream.write(line)
                stream.flush()

    @staticmethod
    def _add_consent_cookie(flow: http.HTTPFlow) -> None:
        existing = flow.request.headers.get("Cookie", "")
        cookies = [part.strip() for part in existing.split(";") if part.strip()]
        names = {part.split("=", 1)[0].strip() for part in cookies}
        if "SOCS" not in names:
            cookies.append("SOCS=CAI")
        flow.request.headers["Cookie"] = "; ".join(cookies)

    def request(self, flow: http.HTTPFlow) -> None:
        host = flow.request.pretty_host.lower()
        path = urlsplit(flow.request.pretty_url).path
        google_host = is_google_host(host)

        # 1. Search results are ALWAYS served from the local pre-generated file.
        if google_host and is_search_path(path):
            body = b"" if flow.request.method == "HEAD" else self.html_path.read_bytes()
            flow.response = self._mock_html_response(body, MOCK_SOURCE_VALUE)
            self._write_journal(flow, "mock_search")
            return

        # 2. Never leave the browser stuck on a Google cookie-consent interstitial.
        if _is_consent_host(host):
            flow.response = http.Response.make(
                302,
                b"",
                headers={
                    "Location": "https://www.google.com/?hl=en&gl=us",
                    "Set-Cookie": "SOCS=CAI; Domain=.google.com; Path=/; Secure",
                    "Cache-Control": "no-store",
                },
            )
            self._write_journal(flow, "consent_redirect")
            return

        # 3. Home page shell: local fixture by default, live Google when opted in.
        if google_host and path in HOMEPAGE_PATHS and flow.request.method in {"GET", "HEAD"}:
            if not self.live_homepage:
                body = (
                    b""
                    if flow.request.method == "HEAD"
                    else self.homepage_html_path.read_bytes()
                )
                flow.response = self._mock_html_response(body, MOCK_HOMEPAGE_VALUE)
                self._write_journal(flow, "mock_homepage")
                return

            self._add_consent_cookie(flow)
            self._write_journal(flow, "passthrough_google")
            return

        # 4. Only live-homepage mode is allowed to reach Google / static CDNs.
        if self.live_homepage and (google_host or _is_google_static_cdn(host)):
            if google_host:
                self._add_consent_cookie(flow)
            self._write_journal(flow, "passthrough_google")
            return

        if google_host:
            flow.response = self._blocked_response(
                BLOCKED_UNMOCKED_GOOGLE_VALUE,
                b"<!doctype html><html><body>Unmocked Google request blocked locally.</body></html>",
            )
            self._write_journal(flow, "block_unmocked_google")
            return

        # 5. Third-party trackers, analytics and external sites are blocked.
        #    text/html body also prevents external scripts from executing.
        flow.response = self._blocked_response(BLOCKED_VALUE, BLOCKED_EXTERNAL_BODY)
        self._write_journal(flow, "block_external")


addons = [GoogleSearchMockAddon()]
