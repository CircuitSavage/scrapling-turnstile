"""Turnstile helpers for a Scrapling ``StealthyFetcher`` page.

``StealthyFetcher`` hands your ``page_action`` a Playwright-style page. Current
Scrapling drives Chromium through Patchright; older releases ran Camoufox. The
flow here is DOM-first and works on both: read the sitekey off the widget, get
a token from Peak, write it into ``cf-turnstile-response``, and fire the widget
callback. No clicking, no waiting on a spinner that will never resolve from a
datacenter IP.

Three things about Scrapling shape this module. Scrapling runs ``page_action``
before it applies ``wait_selector``, so the solver waits for the widget itself
(``wait=``). A Patchright page evaluates JavaScript in an isolated world where
the site's ``data-callback`` function does not exist, so the injection asks
for the main world. And a widget drawn with ``turnstile.render()`` sits in a
closed shadow root with no ``data-sitekey`` attribute, so the sitekey is also
read from the page's frame list, and ``WATCH_SCRIPT`` (an ``init_script`` file)
records the render call so its callback can be run.

``StealthyFetcher.fetch`` is synchronous and its ``page_action`` gets a *sync*
Playwright page, so the primary helpers here are sync. Async twins are provided
for ``StealthyFetcher.async_fetch``.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from urllib.parse import unquote

from .peak import PeakError, request_token

# Seconds to keep looking for the widget before giving up.
DEFAULT_WAIT = 10.0
_POLL_SECONDS = 0.25

# Absolute path of the init script that records turnstile.render() calls.
# Pass it to Scrapling: StealthyFetcher.fetch(url, init_script=WATCH_SCRIPT, ...)
WATCH_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watch.js")

# Elements that carry the sitekey as an attribute.
_SITEKEY_SELECTORS = (
    ".cf-turnstile[data-sitekey]",
    "[data-sitekey]",
)

# In-page lookup. Order: a turnstile.render() call recorded by WATCH_SCRIPT,
# a data-sitekey attribute, an iframe the DOM can see (its src is parsed in
# Python by sitekey_from_src).
_READ_SITEKEY_JS = r"""() => {
  const seen = window.__stWidgets || [];
  for (let i = seen.length - 1; i >= 0; i--) {
    if (seen[i] && seen[i].sitekey) return String(seen[i].sitekey);
  }
  const el = document.querySelector('[data-sitekey]');
  if (el) return el.getAttribute('data-sitekey');
  const frame = document.querySelector("iframe[src*='challenges.cloudflare.com']");
  if (frame) return frame.getAttribute('src');
  return null;
}"""

_SRC_QUERY_RE = re.compile(r"[?&]sitekey=([^&#]+)")
_SRC_PATH_RE = re.compile(r"/([0-9]x[0-9A-Za-z_-]{16,})(?=[/?#]|$)")


def sitekey_from_src(src):
    """Pull the sitekey out of a Turnstile iframe URL, or return None.

    Cloudflare puts it in the path today
    (``.../turnstile/f/av0/rch/abcde/0x4AAAAAAA.../auto/...``). Older widgets
    used a ``?sitekey=`` parameter. Both forms are read.
    """
    if not src or not isinstance(src, str) or "challenges.cloudflare.com" not in src:
        return None
    match = _SRC_QUERY_RE.search(src)
    if match:
        return unquote(match.group(1))
    match = _SRC_PATH_RE.search(src)
    return match.group(1) if match else None


def _clean_sitekey(value):
    """Accept a bare sitekey or an iframe src that holds one."""
    if not value or not isinstance(value, str):
        return None
    if "challenges.cloudflare.com" in value:
        return sitekey_from_src(value)
    return value


def _sitekey_from_frames(page):
    """Read the sitekey from the widget's frame URL.

    turnstile.render() puts the iframe in a closed shadow root, so page
    JavaScript and selectors can't reach it. The driver still lists the frame.
    """
    try:
        frames = list(page.frames)
    except Exception:
        return None
    for frame in frames:
        try:
            sitekey = sitekey_from_src(frame.url)
        except Exception:
            sitekey = None
        if sitekey:
            return sitekey
    return None

# If the browser already passed Turnstile on its own, the response field is filled.
# Read it so we can skip a paid solve entirely.
_READ_EXISTING_TOKEN_JS = r"""() => {
  const f = document.querySelector('[name="cf-turnstile-response"]');
  const v = f && f.value ? f.value.trim() : '';
  return v.length > 20 ? v : null;
}"""

# Write the token into every response field (making a hidden input if the widget
# hasn't rendered one), then call the widget's data-callback and every callback
# WATCH_SCRIPT recorded from turnstile.render(), each distinct function once,
# so the host page's own success handler runs.
_INJECT_TOKEN_JS = r"""(token) => {
  const name = 'cf-turnstile-response';
  let fields = Array.from(document.querySelectorAll(`[name="${name}"]`));
  if (fields.length === 0) {
    const input = document.createElement('input');
    input.type = 'hidden';
    input.name = name;
    (document.querySelector('form') || document.body).appendChild(input);
    fields = [input];
  }
  for (const f of fields) {
    f.value = token;
    f.dispatchEvent(new Event('input', { bubbles: true }));
    f.dispatchEvent(new Event('change', { bubbles: true }));
  }

  let callbackFired = false;
  const done = [];
  const fire = (cb) => {
    const fn = typeof cb === 'string' ? window[cb] : cb;
    if (typeof fn !== 'function' || done.indexOf(fn) !== -1) return;
    done.push(fn);
    try { fn(token); callbackFired = true; } catch (e) {}
  };
  const widget = document.querySelector('.cf-turnstile[data-callback], [data-callback]');
  if (widget) fire(widget.getAttribute('data-callback'));
  for (const w of (window.__stWidgets || [])) fire(w && w.callback);
  return callbackFired;
}"""


def _no_sitekey(wait: float) -> str:
    return (
        "No Turnstile sitekey on the page after %gs. Has the widget rendered "
        "yet? Raise wait=... if the widget loads late, or pass sitekey=... if "
        "you already know it." % max(wait, 0.0)
    )


def _evaluate_main_world(page, script, *args):
    """Run ``script`` where the site's own JavaScript lives.

    Patchright (under current Scrapling) isolates ``evaluate`` by default and
    takes ``isolated_context=False`` to reach the page's ``window``. Plain
    Playwright and Camoufox pages reject that keyword, so fall back to the
    bare call.
    """
    try:
        return page.evaluate(script, *args, isolated_context=False)
    except TypeError:
        return page.evaluate(script, *args)


async def _async_evaluate_main_world(page, script, *args):
    try:
        return await page.evaluate(script, *args, isolated_context=False)
    except TypeError:
        return await page.evaluate(script, *args)


def _pause(page, seconds: float) -> None:
    waiter = getattr(page, "wait_for_timeout", None)
    if callable(waiter):
        waiter(seconds * 1000)
    else:  # pragma: no cover - every Playwright page has wait_for_timeout
        time.sleep(seconds)


def _wait_for_sitekey(page, wait: float):
    deadline = time.monotonic() + max(wait, 0.0)
    while True:
        sitekey = read_sitekey(page)
        if sitekey or time.monotonic() >= deadline:
            return sitekey
        _pause(page, _POLL_SECONDS)


async def _async_wait_for_sitekey(page, wait: float):
    deadline = time.monotonic() + max(wait, 0.0)
    while True:
        sitekey = await async_read_sitekey(page)
        if sitekey or time.monotonic() >= deadline:
            return sitekey
        await asyncio.sleep(_POLL_SECONDS)


# --------------------------------------------------------------------------- #
# Sync helpers, for StealthyFetcher.fetch(page_action=...)
# --------------------------------------------------------------------------- #


def read_sitekey(page):
    """Return the Turnstile sitekey rendered on ``page``, or None.

    Checks once. Looks at ``data-sitekey`` attributes, a ``turnstile.render()``
    call recorded by ``WATCH_SCRIPT``, an iframe in the DOM, then the page's
    frame list, which holds the widget frame of an explicitly rendered widget.
    """
    for selector in _SITEKEY_SELECTORS:
        try:
            element = page.query_selector(selector)
            sitekey = element.get_attribute("data-sitekey") if element else None
        except Exception:
            sitekey = None
        if sitekey:
            return sitekey
    try:
        sitekey = _clean_sitekey(_evaluate_main_world(page, _READ_SITEKEY_JS))
    except Exception:
        sitekey = None
    return sitekey or _sitekey_from_frames(page)


def existing_token(page):
    """Return a token the browser already earned on its own, if the field is set.

    Scrapling's stealth is good enough that many low-risk widgets clear without
    help. Check here first and you avoid paying for a solve you don't need.
    """
    try:
        return page.evaluate(_READ_EXISTING_TOKEN_JS)
    except Exception:
        return None


def inject_token(page, token: str) -> bool:
    """Write ``token`` into the response field(s) and fire the widget callback.

    Returns True if a callback ran: the ``data-callback`` function, or one
    that ``WATCH_SCRIPT`` recorded from a ``turnstile.render()`` call.
    """
    return bool(_evaluate_main_world(page, _INJECT_TOKEN_JS, token))


def solve_turnstile(
    page,
    api_key: str | None = None,
    proxy: str | None = None,
    sitekey: str | None = None,
    timeout: float = 180.0,
    use_existing: bool = True,
    wait: float = DEFAULT_WAIT,
) -> str:
    """Get a valid Turnstile token onto a Scrapling ``page`` and inject it.

    Order of play: if the browser already filled ``cf-turnstile-response`` and
    ``use_existing`` is set, return that token untouched. Otherwise wait up to
    ``wait`` seconds for the sitekey, ask Peak for a token, inject it, and fire
    the widget callback so your submit or navigation goes through.

    Args:
        page: The sync Playwright ``Page`` handed to your ``page_action`` by
            ``StealthyFetcher.fetch``, sitting on a Turnstile-gated URL.
        api_key: Peak key (``pk_...``). Falls back to ``PEAK_API_KEY``.
        proxy: Proxy to hand Peak, e.g. ``http://user:pass@host:port``. Use the
            same egress the fetch uses so the token matches the session. With
            no proxy the solve goes out as Peak's proxyless task.
        sitekey: Skip the DOM read and use this sitekey.
        timeout: Seconds to wait on Peak.
        use_existing: Return a token the browser already earned instead of solving.
        wait: Seconds to keep looking for the sitekey. Scrapling runs the
            ``page_action`` before its own ``wait_selector``, so a widget that
            renders late needs this. ``0`` reads the page once.

    For a widget drawn with ``turnstile.render()``, pass
    ``init_script=WATCH_SCRIPT`` to the fetch so the page's own callback is
    recorded and run with the token.

    Returns:
        The Turnstile token (also injected into the page).

    Raises:
        PeakError: no sitekey on the page, or Peak could not solve it.
        PeakProxyError: a PeakError subclass, for Peak's ``proxy_error``.
    """
    if use_existing:
        already = existing_token(page)
        if already:
            return already

    if sitekey is None:
        sitekey = _wait_for_sitekey(page, wait)
    if not sitekey:
        raise PeakError(_no_sitekey(wait))

    token = request_token(
        sitekey,
        page.url,
        api_key=api_key,
        proxy=proxy,
        timeout=timeout,
    )
    inject_token(page, token)
    return token


def turnstile_action(
    api_key: str | None = None,
    proxy: str | None = None,
    sitekey: str | None = None,
    timeout: float = 180.0,
    use_existing: bool = True,
    wait: float = DEFAULT_WAIT,
):
    """Build a ``page_action`` for ``StealthyFetcher.fetch(page_action=...)``.

    Scrapling calls the action with the page and expects the page back. This
    wraps :func:`solve_turnstile` in that contract, so a whole protected fetch
    is one line::

        page = StealthyFetcher.fetch(url, page_action=turnstile_action())

    The keyword arguments match :func:`solve_turnstile`.

    Scrapling catches an exception raised inside a ``page_action`` and logs it
    as ``Error executing page_action: ...``; the fetch still returns. Watch the
    log, or call :func:`solve_turnstile` in your own action to catch
    :class:`PeakError` yourself.
    """

    def _action(page):
        solve_turnstile(
            page,
            api_key=api_key,
            proxy=proxy,
            sitekey=sitekey,
            timeout=timeout,
            use_existing=use_existing,
            wait=wait,
        )
        return page

    return _action


# --------------------------------------------------------------------------- #
# Async helpers, for StealthyFetcher.async_fetch(page_action=...)
# --------------------------------------------------------------------------- #


async def async_read_sitekey(page):
    """Async twin of :func:`read_sitekey` for ``async_fetch`` pages."""
    for selector in _SITEKEY_SELECTORS:
        try:
            element = await page.query_selector(selector)
            sitekey = await element.get_attribute("data-sitekey") if element else None
        except Exception:
            sitekey = None
        if sitekey:
            return sitekey
    try:
        sitekey = _clean_sitekey(await _async_evaluate_main_world(page, _READ_SITEKEY_JS))
    except Exception:
        sitekey = None
    return sitekey or _sitekey_from_frames(page)


async def async_existing_token(page):
    """Async twin of :func:`existing_token`."""
    try:
        return await page.evaluate(_READ_EXISTING_TOKEN_JS)
    except Exception:
        return None


async def async_inject_token(page, token: str) -> bool:
    """Async twin of :func:`inject_token`."""
    return bool(await _async_evaluate_main_world(page, _INJECT_TOKEN_JS, token))


async def async_solve_turnstile(
    page,
    api_key: str | None = None,
    proxy: str | None = None,
    sitekey: str | None = None,
    timeout: float = 180.0,
    use_existing: bool = True,
    wait: float = DEFAULT_WAIT,
) -> str:
    """Async twin of :func:`solve_turnstile` for ``StealthyFetcher.async_fetch``.

    The blocking Peak call runs in a worker thread so the browser's event loop
    keeps ticking.
    """
    if use_existing:
        already = await async_existing_token(page)
        if already:
            return already

    if sitekey is None:
        sitekey = await _async_wait_for_sitekey(page, wait)
    if not sitekey:
        raise PeakError(_no_sitekey(wait))

    token = await asyncio.to_thread(
        request_token,
        sitekey,
        page.url,
        api_key=api_key,
        proxy=proxy,
        timeout=timeout,
    )
    await async_inject_token(page, token)
    return token


def async_turnstile_action(
    api_key: str | None = None,
    proxy: str | None = None,
    sitekey: str | None = None,
    timeout: float = 180.0,
    use_existing: bool = True,
    wait: float = DEFAULT_WAIT,
):
    """Build an async ``page_action`` for ``StealthyFetcher.async_fetch``."""

    async def _action(page):
        await async_solve_turnstile(
            page,
            api_key=api_key,
            proxy=proxy,
            sitekey=sitekey,
            timeout=timeout,
            use_existing=use_existing,
            wait=wait,
        )
        return page

    return _action
