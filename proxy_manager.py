"""Lifecycle manager for an isolated mitmdump subprocess."""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from mitmproxy_addon import (
    DEFAULT_HOMEPAGE_HTML_PATH,
    DEFAULT_HTML_PATH,
    MOCK_SOURCE_HEADER,
    MOCK_SOURCE_VALUE,
    PROJECT_ROOT,
)


class MitmProxyServer:
    """Run mitmdump in its own process and proxy traffic through it.

    mitmdump is launched with ``connection_strategy=lazy`` so requests answered
    by the addon never open a connection to an upstream server.
    """

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int | None = None,
        html_path: str | Path = DEFAULT_HTML_PATH,
        homepage_html_path: str | Path = DEFAULT_HOMEPAGE_HTML_PATH,
        live_homepage: bool = False,
        addon_path: str | Path | None = None,
        startup_timeout: float = 30.0,
    ) -> None:
        self.host = host
        self._requested_port = port
        self.port: int | None = None
        self.html_path = Path(html_path).resolve()
        self.homepage_html_path = Path(homepage_html_path).resolve()
        self.live_homepage = live_homepage
        self.addon_path = Path(
            addon_path or PROJECT_ROOT / "mitmproxy_addon.py"
        ).resolve()
        self.startup_timeout = startup_timeout

        self.confdir: Path | None = None
        self.journal_path: Path | None = None
        self.log_path: Path | None = None
        self.process: subprocess.Popen[bytes] | None = None

        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._log_handle: Any = None

    @property
    def proxy_url(self) -> str:
        if self.port is None:
            raise RuntimeError("Proxy server has not been started")
        return f"http://{self.host}:{self.port}"

    @property
    def server(self) -> str:
        """Alias convenient for Playwright's ``proxy={'server': ...}`` option."""
        return self.proxy_url

    @staticmethod
    def _find_free_port(host: str) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, 0))
            return int(sock.getsockname()[1])

    def _read_log_tail(self, max_chars: int = 4000) -> str:
        if self.log_path is None or not self.log_path.exists():
            return "<mitmdump log file was not created>"
        text = self.log_path.read_text(encoding="utf-8", errors="replace")
        return text[-max_chars:]

    def _healthcheck(self) -> bool:
        """Verify through the HTTP proxy itself that the addon serves the mock."""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=2)
        try:
            target = f"http://www.google.com/search?q={quote('proxy-healthcheck')}"
            connection.request("GET", target, headers={"Connection": "close"})
            response = connection.getresponse()
            body = response.read()
            return (
                response.status == 200
                and response.getheader(MOCK_SOURCE_HEADER) == MOCK_SOURCE_VALUE
                and body == self.html_path.read_bytes()
            )
        except (OSError, http.client.HTTPException):
            return False
        finally:
            connection.close()

    def start(self) -> "MitmProxyServer":
        if not self.html_path.is_file():
            raise FileNotFoundError(
                f"Mock search fixture not found: {self.html_path}. "
                "Run: python scripts/generate_mock_fixture.py"
            )
        if not self.homepage_html_path.is_file():
            raise FileNotFoundError(
                f"Mock homepage fixture not found: {self.homepage_html_path}. "
                "Run: python scripts/generate_mock_fixture.py"
            )
        if not self.addon_path.is_file():
            raise FileNotFoundError(f"mitmproxy addon not found: {self.addon_path}")

        if self._temp_dir is None:
            self._temp_dir = tempfile.TemporaryDirectory(
                prefix="google-mitm-", ignore_cleanup_errors=True
            )
            work_dir = Path(self._temp_dir.name)
            self.confdir = work_dir / "confdir"
            self.confdir.mkdir(parents=True, exist_ok=True)
            self.journal_path = work_dir / "journal.jsonl"
            self.journal_path.write_text("", encoding="utf-8")
            self.log_path = work_dir / "mitmdump.log"

        last_error = ""
        for _attempt in range(3):
            self.port = self._requested_port or self._find_free_port(self.host)
            self._log_handle = open(self.log_path, "ab")  # type: ignore[arg-type]

            env = os.environ.copy()
            env["GOOGLE_MOCK_HTML"] = str(self.html_path)
            env["GOOGLE_HOMEPAGE_HTML"] = str(self.homepage_html_path)
            env["GOOGLE_LIVE_HOMEPAGE"] = "1" if self.live_homepage else "0"
            env["GOOGLE_MOCK_JOURNAL"] = str(self.journal_path)
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"

            command = [
                sys.executable,
                "-c",
                "from mitmproxy.tools.main import mitmdump; mitmdump()",
                "--listen-host",
                self.host,
                "--listen-port",
                str(self.port),
                "--set",
                f"confdir={self.confdir}",
                "--set",
                "connection_strategy=lazy",
                "--set",
                "ssl_insecure=true",
                "--set",
                "http2=true",
                "-s",
                str(self.addon_path),
                "-q",
            ]

            self.process = subprocess.Popen(
                command,
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                env=env,
            )

            deadline = time.monotonic() + self.startup_timeout
            started = False
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    break
                if self._healthcheck():
                    started = True
                    break
                time.sleep(0.15)

            if started:
                self.clear_journal()
                return self

            last_error = self._read_log_tail()
            self._stop_process()
            if self._requested_port is not None:
                break

        self._cleanup_temp_dir()
        raise RuntimeError(
            f"mitmdump did not become ready within {self.startup_timeout}s.\n"
            f"Log tail:\n{last_error}"
        )

    def _stop_process(self) -> None:
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process = None

        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None

    def _cleanup_temp_dir(self) -> None:
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def stop(self) -> None:
        self._stop_process()
        self._cleanup_temp_dir()
        self.port = None

    def clear_journal(self) -> None:
        assert self.journal_path is not None
        for _ in range(5):
            try:
                self.journal_path.write_text("", encoding="utf-8")
                return
            except PermissionError:
                time.sleep(0.05)

    def journal_entries(self) -> list[dict[str, Any]]:
        assert self.journal_path is not None
        if not self.journal_path.exists():
            return []
        text = self.journal_path.read_text(encoding="utf-8")
        entries: list[dict[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                # Ignore a line only if mitmproxy is currently flushing it.
                continue
        return entries

    def __enter__(self) -> "MitmProxyServer":
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()
