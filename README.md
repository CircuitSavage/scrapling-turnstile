<a href="https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile">
  <img src="https://raw.githubusercontent.com/CircuitSavage/scrapling-turnstile/main/assets/peak-banner.png" alt="Peak: solve Cloudflare Turnstile and the 5-second challenge" width="100%">
</a>

# scrapling-turnstile

Solve Cloudflare Turnstile inside a [Scrapling](https://github.com/D4Vinci/Scrapling) `StealthyFetcher` fetch. It reads the sitekey off the page, gets a token from [Peak](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile), writes it into `cf-turnstile-response`, and fires the widget callback. The fetch clears the Turnstile/403 wall and you parse the page you asked for.

```python
from scrapling.fetchers import StealthyFetcher
from scrapling_turnstile import turnstile_action

page = StealthyFetcher.fetch(url, page_action=turnstile_action(api_key="pk_your_api_key"))
print(page.css_first("h1::text"))
```

## Why this exists

`StealthyFetcher` drives a stealth browser: Chromium through Patchright on current Scrapling (checked on 0.5.2), Camoufox on older releases. Plenty of low-risk Turnstile widgets pass on that fingerprint alone, and this package checks for that first. If `cf-turnstile-response` is already filled, you get that token for free. Scrapling also has its own `solve_cloudflare=True`, which clicks the widget in the browser. Try it; it costs nothing.

The wall shows up when the widget scores the session as risky. Turnstile weighs the IP and the session history far more than the checkbox. From a datacenter IP with no trusted past, the widget holds a fetch at the "Verifying..." spinner or loops it through an invisible challenge that never resolves, and Scrapling hands you a 403 or the challenge HTML. Waiting longer does nothing, because Cloudflare's risk engine mints the token and the click does not.

When the native pass and the click both stall, this reads the sitekey, sends it to Peak, and injects the token Cloudflare's `siteverify` will accept. Drop in an API key and the blocked fetch keeps moving.

## Install

```bash
pip install scrapling scrapling-turnstile
scrapling install   # one-time: pull the browser Scrapling drives
```

The package has no runtime dependencies. It drives the Scrapling page you already have.

## Quickstart

`turnstile_action()` returns a `page_action` you pass to `StealthyFetcher.fetch`. Scrapling calls it with the live page, the action waits for the widget, solves and injects, and you get a parsed response back.

```python
import os
from scrapling.fetchers import StealthyFetcher
from scrapling_turnstile import turnstile_action

page = StealthyFetcher.fetch(
    "https://protected.example/login",
    headless=True,
    page_action=turnstile_action(
        api_key=os.environ["PEAK_API_KEY"],
        wait=10,                         # seconds to wait for the widget
    ),
)

print("status:", page.status)
print("title:", page.css_first("title::text"))
```

Scrapling runs the `page_action` before it applies `wait_selector`, so `wait_selector=".cf-turnstile"` cannot hold the action back until the widget exists. The action polls for the sitekey itself for up to `wait` seconds (default 10).

Set the key once and let it read from the environment:

```bash
export PEAK_API_KEY=pk_your_api_key   # Windows: set PEAK_API_KEY=pk_your_api_key
```

```python
page_action=turnstile_action()   # picks up PEAK_API_KEY
```

Prefer to drive the page yourself? Call the solver inside your own action:

```python
from scrapling_turnstile import solve_turnstile

def action(page):
    solve_turnstile(page, proxy="http://user:pass@host:port")
    page.click("button[type=submit]")
    return page

page = StealthyFetcher.fetch(url, page_action=action)
```

A full runnable script is in [`examples/scrapling_example.py`](./examples/scrapling_example.py).

### Async

`StealthyFetcher.async_fetch` gets an async page, so use the async twins:

```python
from scrapling.fetchers import StealthyFetcher
from scrapling_turnstile import async_turnstile_action

page = await StealthyFetcher.async_fetch(
    url,
    page_action=async_turnstile_action(api_key="pk_your_api_key"),
)
```

## Native pass vs. an API solve

Scrapling's stealth and Peak cover different failure modes. Use them together.

- **Let Scrapling try first.** `StealthyFetcher` on a clean fingerprint clears most non-interactive widgets with no solve at all. Give it a real locale and, for anything that matters, a residential or ISP `proxy`. `turnstile_action` returns that free token when it finds one, so you pay nothing on the pages that were never going to block you.
- **Solve through Peak when it stalls.** Datacenter egress, a high-risk sitekey, or an aggressive site will hold the widget open no matter how good the browser is. That is the case Peak handles: it returns a token minted against the sitekey, independent of your fetch's browser session.
- **Match the egress.** If you pass a `proxy` to Peak, use the same IP the fetch goes out on. A site is more likely to reject a token solved on one network and replayed from another.

## What it does not do

- **Not the full-page interstitial.** The Cloudflare "Just a moment" page that gates a whole domain and sets `cf_clearance` is a different challenge from an embedded Turnstile widget. This package handles the widget, the one that renders a `cf-turnstile` element and a `cf-turnstile-response` field. For the interstitial, Peak has a separate `cloudflare5stask`, which needs a proxy; see the [docs](https://peak.fo/docs/turnstile?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile).
- **Not reCAPTCHA or hCaptcha.** Turnstile only.
- **No magic on a banned IP.** If the target already blocked your IP range, get a better egress first. A valid token on a burned network still gets refused.

## API

### `turnstile_action(api_key=None, proxy=None, sitekey=None, timeout=180.0, use_existing=True, wait=10.0)`

Build a `page_action` for `StealthyFetcher.fetch(page_action=...)`. Solves, injects, and returns the page, which is the contract Scrapling expects. Keyword arguments match `solve_turnstile`.

### `solve_turnstile(page, api_key=None, proxy=None, sitekey=None, timeout=180.0, use_existing=True, wait=10.0)`

Get a valid Turnstile token onto a `page` and inject it. Returns the token. Call it from inside your own `page_action` when you want to do more than solve.

- `page`: the sync Playwright page handed to your action by `StealthyFetcher.fetch`, on a Turnstile-gated URL.
- `api_key`: Peak key (`pk_...`). Falls back to `PEAK_API_KEY`.
- `proxy`: optional proxy handed to Peak, e.g. `http://user:pass@host:port`. Use the same egress as the fetch. With a proxy the solve is Peak's `turnstiletask`; without one it is `turnstiletaskproxyless`. Both bill the same rate.
- `sitekey`: skip the DOM read and use this sitekey.
- `timeout`: seconds to wait on Peak.
- `use_existing`: if `True` (default), return a token Scrapling already earned instead of paying for a solve.
- `wait`: seconds to keep looking for the sitekey before raising (default 10). `0` reads the page once.

### `read_sitekey(page)`

Return the Turnstile sitekey rendered on the page (from `.cf-turnstile[data-sitekey]`, any `[data-sitekey]`, or the `challenges.cloudflare.com` iframe `src`), or `None`.

### `existing_token(page)`

Return the token in `cf-turnstile-response` if Scrapling already passed the widget, else `None`.

### `inject_token(page, token)`

Write `token` into the response field(s) and fire the widget's `data-callback` in the page's main JavaScript world. Returns `True` if a callback was found and called.

### `request_token(sitekey, url, api_key=None, proxy=None, timeout=180.0)`

The raw, blocking Peak call, in case you want the token without a page. Returns the token string or raises `PeakError`.

**Async twins:** `async_turnstile_action`, `async_solve_turnstile`, `async_read_sitekey`, `async_existing_token`, `async_inject_token`. Same signatures, for `StealthyFetcher.async_fetch`.

## How it works

1. If `use_existing`, read `cf-turnstile-response`; a filled field means Scrapling already passed, so return that token and skip the solve.
2. Poll for the sitekey for up to `wait` seconds: the widget's `data-sitekey`, or the Cloudflare iframe `src` when the widget rendered implicitly.
3. Call Peak `POST https://api.peak.fo/solve` with the `sitekey` and `url: page.url`, authenticated with the `X-API-Key` header. With a `proxy` the body carries `task_type: "turnstiletask"` and the proxy; without one it carries `task_type: "turnstiletaskproxyless"`. Peak returns `{"success": true, "data": {"token": "..."}}`.
4. Inject the token into every `cf-turnstile-response` field (creating a hidden input if the widget hasn't rendered one) and invoke the widget's `data-callback`, so the host page's success handler runs. On a Patchright page the injection runs with `isolated_context=False`, because the callback lives on the site's own `window`.

The sync path calls Peak inline, which is fine inside a synchronous `fetch` action. The async path runs the blocking call in a worker thread so the browser's event loop keeps ticking.

## Earn with your app ID

Set the `PEAK_APP_ID` environment variable to earn 5% of every solve this package routes to Peak, paid as Peak solve credit. It is optional, works across every entry point (sync and async), and does not change whether a solve succeeds or how fast it returns.

```bash
export PEAK_APP_ID=app_your_id   # Windows: set PEAK_APP_ID=app_your_id
```

Create an app id at [peak.fo/dashboard/developer](https://peak.fo/dashboard/developer); details at [peak.fo/earn](https://peak.fo/earn).

## Powered by Peak

This uses [Peak](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile), a solver built for Cloudflare Turnstile and the 5-second challenge.

- **$0.90 per 1,000** successful Turnstile solves, down to **$0.35 at volume**.
- **Pay only for successes.** Peak does not bill a failed solve.
- **1,000 free solves** to start, no card.

→ [Get a free API key](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile) · [Turnstile docs](https://peak.fo/docs/turnstile?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile) · [Pricing](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile#pricing)

## Troubleshooting

Every failure raises `PeakError`, and the message tells you which step broke. Scrapling catches anything a `page_action` raises and writes it to its log as `Error executing page_action: ...`, then returns the response anyway. With `turnstile_action()` the error shows up in that log line. To catch it in code, call `solve_turnstile(page)` inside your own action.

- **`Peak HTTP 400: {"success":false,"error":"Missing required fields: sitekey, url, proxy","error_code":"missing_fields"}`** You are on 0.2.1 or older and called without `proxy=`. Those versions always sent `turnstiletask`, which Peak rejects when no proxy comes with it, so every no-proxy call failed. Upgrade: `pip install -U scrapling-turnstile`. From 0.2.2 a call with no proxy goes out as `turnstiletaskproxyless`.
- **The token lands in the field and `data-callback` never runs (0.2.1 or older on current Scrapling).** Scrapling's Patchright page evaluates JavaScript in an isolated world, where the site's callback function does not exist, so `inject_token` returned `False` on every page. 0.2.2 injects in the main world. Upgrade.
- **`PeakError: No Turnstile sitekey on the page. Has the widget rendered yet?`** The solver polled for `wait` seconds and no widget appeared. Raise `wait=` for a slow page. `wait_selector` does not help here, because Scrapling applies it after the `page_action`; that ordering made 0.2.1 and older fail on any widget that rendered late. A widget built by `turnstile.render()` with no `data-sitekey` attribute still exposes the key in the `challenges.cloudflare.com` iframe `src`. If you know the key, pass `sitekey=`. [How to find a Cloudflare Turnstile sitekey](https://blog.peak.fo/how-to-find-a-cloudflare-turnstile-sitekey/) shows where sites hide it.
- **`PeakError: No Peak API key.`** Neither `api_key=` nor `PEAK_API_KEY` held a key. Keys start with `pk_`; the free one comes from the [dashboard](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=scrapling-turnstile).
- **`PeakError: Peak HTTP <status>: ...`** Peak refused the request, and the body after the colon is Peak's own reason. Check the key and the balance first.
- **`PeakError: Could not reach Peak: ...`** The request never left your network. Check DNS, the firewall, and any `HTTPS_PROXY` variable in the environment, since `urllib` honours it.
- **`PeakError: Solve failed: ...`** Peak answered with `success: false` and did not bill the solve. Common causes: a sitekey that does not belong to `page.url`, or a `proxy=` Peak could not connect through. The [Cloudflare Turnstile error codes](https://blog.peak.fo/cloudflare-turnstile-error-codes/) post covers the widget-side codes (110200, 300030, 600010 and the rest).
- **The token is in the field and the page does not move (0.2.2).** `inject_token` returns `True` only when it found a `data-callback` function and called it. A site that passes a closure to `turnstile.render({callback: ...})` keeps that function out of reach. Write your own `page_action`, call `solve_turnstile(page)`, then click the submit button. [cf-turnstile-response is empty](https://blog.peak.fo/cf-turnstile-response-empty/) and [the cf-turnstile-response token explained](https://blog.peak.fo/the-cf-turnstile-response-token-explained/) cover the field.
- **`page.status` is still 403 after the action.** The status belongs to the first navigation, which happened before the solve. Submit the form or navigate again inside your `page_action` and read the page you land on. If the site refuses the token itself, check its age (single-use, 300 seconds) and pass `proxy=` with the fetch's own egress. [Cloudflare Turnstile 403](https://blog.peak.fo/cloudflare-turnstile-403-scraper-fix/) covers the refusal.
- **The fetch lands on "Just a moment..." with no widget.** That page is the managed 5-second challenge, a separate check that wants a `cf_clearance` cookie. [Turnstile token vs cookie](https://blog.peak.fo/cloudflare-turnstile-token-vs-cookie/) explains the difference, and [the Cloudflare 5-second challenge explained](https://blog.peak.fo/the-cloudflare-5-second-challenge-explained/) covers the interstitial.

Two longer reads for this stack: [How to scrape Cloudflare-protected sites without getting blocked](https://blog.peak.fo/how-to-scrape-cloudflare-protected-sites-without-getting-blocked/) (also on [Hashnode](https://peakfo.hashnode.dev/how-to-scrape-cloudflare-protected-sites-without-getting-blocked)) and the [2026 Turnstile developer guide](https://blog.peak.fo/how-to-solve-cloudflare-turnstile-in-2026-dev-guide/).

## Related

Same solve, wired into other stacks: [patchright-turnstile](https://github.com/CircuitSavage/patchright-turnstile) (the driver under current Scrapling's `StealthyFetcher`) · [camoufox-turnstile](https://github.com/CircuitSavage/camoufox-turnstile) (the browser older Scrapling ran) · [playwright-turnstile](https://github.com/CircuitSavage/playwright-turnstile) · [nodriver-turnstile](https://github.com/CircuitSavage/nodriver-turnstile) · [pydoll-turnstile](https://github.com/CircuitSavage/pydoll-turnstile) · [drissionpage-turnstile](https://github.com/CircuitSavage/drissionpage-turnstile) · [selenium-turnstile](https://github.com/CircuitSavage/selenium-turnstile) · [botasaurus-turnstile](https://github.com/CircuitSavage/botasaurus-turnstile) · [scrapy-turnstile](https://github.com/CircuitSavage/scrapy-turnstile) · [cloudscraper-turnstile](https://github.com/CircuitSavage/cloudscraper-turnstile) (a `requests.Session` drop-in, no browser) · [turnstile-curl](https://github.com/CircuitSavage/turnstile-curl) · [crawlee-turnstile](https://github.com/CircuitSavage/crawlee-turnstile) · [puppeteer-extra-plugin-turnstile](https://github.com/CircuitSavage/puppeteer-extra-plugin-turnstile) · [browser-use-turnstile](https://github.com/CircuitSavage/browser-use-turnstile) · [crawl4ai-turnstile](https://github.com/CircuitSavage/crawl4ai-turnstile). Full list in [awesome-turnstile-solvers](https://github.com/CircuitSavage/awesome-turnstile-solvers).

[cloudflare-turnstile-reversed](https://github.com/CircuitSavage/cloudflare-turnstile-reversed) documents the challenge flow, the widget parameters and the fingerprinting the widget runs before it hands out a token.

## Legitimate use

Built for automation, QA, and scraping public data. Respect each site's Terms of Service and `robots.txt`, and don't point it at credential-stuffing or other abuse. How you use it is on you.

## License

MIT. See [LICENSE](./LICENSE).
