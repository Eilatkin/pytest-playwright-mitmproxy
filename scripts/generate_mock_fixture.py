"""Generate the static Google home page and SERP HTML fixtures served by mitmproxy.

Run from the repository root:
    python scripts/generate_mock_fixture.py

The generated file is committed to the repository, so mitmproxy never needs to
build markup or contact Google to answer a search request.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = PROJECT_ROOT / "mock_data" / "search_results.json"
DEFAULT_OUTPUT = PROJECT_ROOT / "fixtures" / "search_results.html"
DEFAULT_HOMEPAGE_SOURCE = PROJECT_ROOT / "mock_data" / "homepage.json"
DEFAULT_HOMEPAGE_OUTPUT = PROJECT_ROOT / "fixtures" / "homepage.html"


def _result_block(index: int, item: dict[str, str]) -> str:
    title = html.escape(item["title"], quote=True)
    url = html.escape(item["url"], quote=True)
    display_url = html.escape(item["display_url"], quote=True)
    snippet = html.escape(item["snippet"], quote=True)
    return f"""      <div class="MjjYud">
        <div class="g" data-result-index="{index}">
          <div class="yuRUbf">
            <a class="result-link" href="{url}">
              <h3 class="LC20lb">{title}</h3>
            </a>
          </div>
          <div class="qLRx3b result-url">{display_url}</div>
          <div class="VwiC3b result-snippet">{snippet}</div>
        </div>
      </div>"""


def build_search_results_html(data: dict[str, Any]) -> str:
    """Build deterministic HTML from structured mock search data."""
    query = html.escape(data["query"], quote=True)
    stats_text = html.escape(data["stats_text"], quote=True)
    blocks = "\n".join(
        _result_block(index, item)
        for index, item in enumerate(data["results"], start=1)
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{query} - Google Search</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: #ffffff;
      color: #202124;
      font-family: Arial, Helvetica, sans-serif;
      font-size: 14px;
    }}
    header {{
      border-bottom: 1px solid #ebebeb;
      padding: 20px 32px 0;
    }}
    .header-row {{ display: flex; align-items: center; gap: 40px; }}
    .logo {{ font-size: 26px; font-weight: 500; letter-spacing: -1px; white-space: nowrap; }}
    .logo span:nth-child(1), .logo span:nth-child(4) {{ color: #4285f4; }}
    .logo span:nth-child(2), .logo span:nth-child(6) {{ color: #ea4335; }}
    .logo span:nth-child(3) {{ color: #fbbc05; }}
    .logo span:nth-child(5) {{ color: #34a853; }}
    form[role="search"] {{ display: flex; align-items: center; flex: 1; max-width: 692px; }}
    input[name="q"] {{
      width: 100%;
      border: 1px solid #dfe1e5;
      border-radius: 24px;
      padding: 11px 20px;
      font-size: 16px;
      outline: none;
    }}
    input[name="q"]:focus {{ border-color: #4285f4; box-shadow: 0 1px 6px rgba(32, 33, 36, 0.2); }}
    button[type="submit"] {{ position: absolute; width: 1px; height: 1px; opacity: 0; }}
    nav {{ margin: 18px 0 0 130px; color: #70757a; font-size: 13px; }}
    nav span {{ display: inline-block; padding: 0 14px 12px; }}
    nav .active {{ color: #1a73e8; border-bottom: 3px solid #1a73e8; font-weight: 500; }}
    main {{ margin-left: 162px; max-width: 652px; padding-top: 12px; }}
    #result-stats {{ color: #70757a; font-size: 13px; margin: 12px 0 22px; }}
    .g {{ padding: 0 0 28px; margin: 0 0 4px; }}
    .yuRUbf a {{ text-decoration: none; }}
    .yuRUbf a:hover h3 {{ text-decoration: underline; }}
    h3.LC20lb {{ color: #1a0dab; font-size: 20px; font-weight: 400; line-height: 1.3; margin: 0 0 6px; }}
    .result-url {{ color: #4d5156; font-size: 13px; margin-bottom: 6px; }}
    .VwiC3b {{ color: #4d5156; font-size: 14px; line-height: 1.58; }}
    footer {{ border-top: 1px solid #dadce0; background: #f2f2f2; color: #70757a; margin-top: 30px; padding: 14px 32px; font-size: 13px; }}
  </style>
</head>
<body>
  <header>
    <div class="header-row">
      <div class="logo" aria-label="Google"><span>G</span><span>o</span><span>o</span><span>g</span><span>l</span><span>e</span></div>
      <form action="/search" method="get" role="search">
        <input type="text" name="q" value="{query}" aria-label="Search" autocomplete="off">
        <button type="submit" aria-label="Google Search">Search</button>
      </form>
    </div>
    <nav aria-label="Search categories">
      <span class="active">All</span><span>Images</span><span>News</span><span>Videos</span><span>Maps</span>
    </nav>
  </header>
  <main id="main">
    <div id="result-stats">{stats_text}</div>
    <div id="search">
{blocks}
    </div>
  </main>
  <footer>Mocked search results fixture — generated locally, not retrieved from Google Search.</footer>
</body>
</html>
"""


def build_homepage_html(data: dict[str, Any]) -> str:
    """Build a self-contained Google home page shell with a native GET form.

    No scripts, fonts or images are loaded from external hosts, so opening this
    page performs zero upstream requests and always renders identically.
    """
    title = html.escape(data["title"], quote=True)
    search_label = html.escape(data["search_label"], quote=True)
    submit_text = html.escape(data["submit_button_text"], quote=True)
    lucky_text = html.escape(data["lucky_button_text"], quote=True)

    logo_letters = []
    palette = ["#4285F4", "#EA4335", "#FBBC05", "#4285F4", "#34A853", "#EA4335"]
    for index, char in enumerate(data["logo_text"]):
        color = palette[index % len(palette)]
        logo_letters.append(f'<span style="color:{color}">{html.escape(char)}</span>')
    logo_html = "".join(logo_letters)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: Arial, Helvetica, sans-serif; color: #202124; background: #fff; min-height: 100vh; display: flex; flex-direction: column; }}
    .topbar {{ display: flex; justify-content: flex-end; align-items: center; gap: 20px; padding: 18px 28px; font-size: 13px; color: #3c4043; }}
    .center {{ flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 0 20px 110px; }}
    .logo {{ font-size: 92px; font-weight: 500; letter-spacing: -6px; line-height: 1.1; margin-bottom: 26px; user-select: none; font-family: 'Product Sans', Arial, sans-serif; }}
    form.tsf {{ width: 100%; max-width: 584px; display: flex; flex-direction: column; align-items: center; }}
    .input-wrap {{ width: 100%; display: flex; align-items: center; border: 1px solid #dfe1e5; border-radius: 24px; padding: 6px 16px; box-shadow: none; background: #fff; }}
    .input-wrap:hover {{ box-shadow: 0 1px 6px rgba(32, 33, 36, 0.18); border-color: rgba(223, 225, 229, 0); }}
    .input-wrap:focus-within {{ box-shadow: 0 1px 6px rgba(32, 33, 36, 0.22); border-color: transparent; }}
    .search-icon {{ width: 20px; height: 20px; margin-right: 12px; fill: #9aa0a6; flex-shrink: 0; }}
    textarea[name="q"] {{ flex: 1; border: 0; outline: 0; resize: none; font-size: 16px; line-height: 24px; padding: 7px 0; color: #202124; background: transparent; font-family: inherit; }}
    .buttons {{ margin-top: 28px; display: flex; gap: 12px; }}
    button[type="submit"] {{ background: #f8f9fa; color: #3c4043; border: 1px solid #f8f9fa; border-radius: 4px; height: 36px; padding: 0 16px; font-size: 14px; cursor: pointer; font-family: inherit; }}
    button[type="submit"]:hover {{ border-color: #dadce0; box-shadow: 0 1px 1px rgba(0,0,0,0.1); background: #f8f9fa; }}
    .footer {{ background: #f2f2f2; border-top: 1px solid #dadce0; color: #70757a; font-size: 14px; padding: 14px 30px; display: flex; justify-content: space-between; }}
  </style>
</head>
<body>
  <div class="topbar"><span>Gmail</span><span>Images</span></div>
  <div class="center">
    <div class="logo" aria-label="Google">{logo_html}</div>
    <form class="tsf" id="searchform" action="/search" method="get" role="search">
      <div class="input-wrap">
        <svg class="search-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M15.5 14h-.79l-.28-.27A6.47 6.47 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>
        <textarea name="q" rows="1" aria-label="{search_label}" title="{search_label}" autocomplete="off"></textarea>
      </div>
      <div class="buttons">
        <button type="submit" name="btnK" value="{submit_text}" aria-label="{submit_text}">{submit_text}</button>
        <button type="submit" name="btnI" value="{lucky_text}" aria-label="{lucky_text}">{lucky_text}</button>
      </div>
    </form>
  </div>
  <footer class="footer"><span>Local Google UI fixture</span><span>Mocked by mitmproxy</span></footer>
  <script>
    // Mirrors google.com's textarea behaviour: Enter submits, Shift+Enter adds a line break.
    document.querySelector('textarea[name="q"]').addEventListener('keydown', function (event) {{
      if (event.key === 'Enter' && !event.shiftKey) {{
        event.preventDefault();
        event.currentTarget.form.requestSubmit();
      }}
    }});
  </script>
</body>
</html>
"""


def _write_html(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


def generate(
    source: Path = DEFAULT_SOURCE,
    output: Path = DEFAULT_OUTPUT,
    homepage_source: Path = DEFAULT_HOMEPAGE_SOURCE,
    homepage_output: Path = DEFAULT_HOMEPAGE_OUTPUT,
) -> tuple[Path, Path]:
    data = json.loads(source.read_text(encoding="utf-8"))
    homepage_data = json.loads(homepage_source.read_text(encoding="utf-8"))
    search_path = _write_html(output, build_search_results_html(data))
    homepage_path = _write_html(homepage_output, build_homepage_html(homepage_data))
    return search_path, homepage_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--homepage-source", type=Path, default=DEFAULT_HOMEPAGE_SOURCE)
    parser.add_argument("--homepage-output", type=Path, default=DEFAULT_HOMEPAGE_OUTPUT)
    args = parser.parse_args()
    search_path, homepage_path = generate(
        args.source,
        args.output,
        args.homepage_source,
        args.homepage_output,
    )
    print(f"Generated {search_path}")
    print(f"Generated {homepage_path}")


if __name__ == "__main__":
    main()
