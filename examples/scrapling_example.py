"""Fetch a Turnstile-gated page with Scrapling, solve, and parse the result.

    pip install scrapling scrapling-turnstile
    scrapling install                 # one-time: pull the browser Scrapling drives
    export PEAK_API_KEY=pk_your_key   # Windows: set PEAK_API_KEY=pk_your_key
    python scrapling_example.py

StealthyFetcher's stealth browser often clears a low-risk widget on its own.
``turnstile_action`` returns that free token when it finds one and only calls
Peak when the widget stalls. It waits up to 10 seconds for the widget itself
(``wait=``), because Scrapling runs the page_action before ``wait_selector``.

``init_script=WATCH_SCRIPT`` records ``turnstile.render()`` calls, so a site
that draws the widget from JavaScript gets its own callback run with the token.
"""

import os

from scrapling.fetchers import StealthyFetcher

from scrapling_turnstile import WATCH_SCRIPT, turnstile_action

TARGET = "https://protected.example/login"

# Send Peak the same egress the fetch uses, so the token matches the session.
# Leave as None to solve proxyless.
PROXY = None  # e.g. "http://user:pass@host:port"


def main() -> None:
    page = StealthyFetcher.fetch(
        TARGET,
        headless=True,
        proxy=PROXY,
        # Record turnstile.render() calls before any page script runs.
        init_script=WATCH_SCRIPT,
        # Wait for the widget, solve (or reuse an already-earned token),
        # inject, fire the callback.
        page_action=turnstile_action(
            api_key=os.environ["PEAK_API_KEY"],
            proxy=PROXY,
        ),
    )

    # `page` is a Scrapling Response, ready to parse.
    print("status:", page.status)
    title = page.css_first("title::text")
    print("title:", title)


if __name__ == "__main__":
    main()
