from __future__ import annotations

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live-homepage",
        action="store_true",
        default=False,
        help=(
            "Also run opt-in tests that load the real google.com home page "
            "shell from the network (search results remain mocked)."
        ),
    )
