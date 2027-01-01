"""Minimal client for the Peak solve API (https://peak.fo).

Standard library only, so adding this to a Scrapling project never pulls extra
packages into your environment. ``request_token`` blocks on the network; that is
fine inside a synchronous ``StealthyFetcher.fetch`` page action, and the async
solver runs it in a worker thread so it never stalls the browser's event loop.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlsplit

SOLVE_URL = "https://api.peak.fo/solve"
DEFAULT_TIMEOUT = 180.0
# Where Peak posts outages. Named in the error for a failed proxyless solve.
STATUS_URL = "https://t.me/peakfostatus"


class PeakError(RuntimeError):
    """Peak returned an error, or the request never got through.

    ``error_code`` is the API's code (``"timeout"``, ``"proxy_error"``,
    ``"missing_fields"`` ...), ``status_code`` the HTTP status and
    ``task_id`` the id Peak gave the task. Each is ``None`` when Peak sent
    none, or when the error was raised before any request went out.
    """

    def __init__(self, message, error_code=None, status_code=None, task_id=None):
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code
        self.task_id = task_id


class PeakProxyError(PeakError):
    """Peak answered ``proxy_error``: it could not connect through a proxy.

    ``proxy_sent`` says whether this call passed a proxy. With one, swap the
    proxy and retry. Without one the proxy that failed is Peak's own, so
    swapping yours changes nothing.
    """

    def __init__(self, message, proxy_sent=False, **kwargs):
        super().__init__(message, **kwargs)
        self.proxy_sent = proxy_sent


def _proxy_host(proxy):
    """Return ``host:port`` of a proxy URL with the credentials left out."""
    try:
        parts = urlsplit(proxy if "://" in proxy else "//" + proxy)
        host, port = parts.hostname, parts.port
    except (ValueError, AttributeError, TypeError):
        return None
    if not host:
        return None
    return f"{host}:{port}" if port else host


def _proxy_hint(proxy):
    """The sentence that says which proxy failed and what to do about it."""
    if proxy:
        host = _proxy_host(proxy)
        which = f"the proxy you passed ({host})" if host else "the proxy you passed"
        return (
            f"Peak could not connect through {which}. Test it with "
            "curl -x from your own machine, then retry with one that answers."
        )
    return (
        "This call sent no proxy, so the proxy that failed is Peak's own. "
        f"A different proxy of yours will not help. Check {STATUS_URL} "
        "and retry later."
    )


def _reply_fields(payload, status):
    """The three error fields, read from a decoded reply (or from nothing)."""
    if not isinstance(payload, dict):
        payload = {}
    return {
        "error_code": payload.get("error_code"),
        "status_code": status,
        "task_id": payload.get("task_id"),
    }


def _error(message, payload, status, proxy):
    """Build PeakError, or PeakProxyError when the reply says ``proxy_error``."""
    fields = _reply_fields(payload, status)
    if fields["error_code"] != "proxy_error":
        return PeakError(message, **fields)
    sep = "" if message.endswith((".", "}")) else "."
    return PeakProxyError(
        f"{message}{sep} {_proxy_hint(proxy)}", proxy_sent=bool(proxy), **fields
    )


def resolve_api_key(api_key: str | None) -> str:
    key = api_key or os.environ.get("PEAK_API_KEY")
    if not key:
        raise PeakError(
            "No Peak API key. Pass api_key=... or set PEAK_API_KEY. "
            "Grab a free one at https://peak.fo."
        )
    return key


def build_body(
    sitekey: str, url: str, proxy: str | None, app_id: str | None = None
) -> dict:
    """Assemble the /solve request body for a Turnstile task.

    Peak has two Turnstile tasks. ``turnstiletask`` solves through your proxy
    and rejects a request that has none; ``turnstiletaskproxyless`` takes just
    the sitekey and URL. Pick by whether a proxy was given.
    """
    if proxy:
        body = {"task_type": "turnstiletask", "url": url, "sitekey": sitekey, "proxy": proxy}
    else:
        body = {"task_type": "turnstiletaskproxyless", "url": url, "sitekey": sitekey}
    if app_id:
        body["appId"] = app_id
    return body


def request_token(
    sitekey: str,
    url: str,
    api_key: str | None = None,
    proxy: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    app_id: str | None = None,
) -> str:
    """Ask Peak for a Turnstile token. Blocking; returns the token string.

    Raises PeakError on a transport failure, a non-200, or a failed solve,
    and its subclass PeakProxyError when Peak reports ``proxy_error``.
    Failed solves come back with success=false and are not billed. ``app_id``
    (or the ``PEAK_APP_ID`` env var) earns you a share of each solve.
    """
    key = resolve_api_key(api_key)
    app_id = app_id or os.environ.get("PEAK_APP_ID") or None
    data = json.dumps(build_body(sitekey, url, proxy, app_id)).encode("utf-8")
    req = urllib.request.Request(
        SOLVE_URL,
        data=data,
        method="POST",
        headers={
            "X-API-Key": key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "scrapling-turnstile/0.2.4 (+https://github.com/CircuitSavage/scrapling-turnstile)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None)
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            refused = json.loads(body)
        except ValueError:
            refused = None
        raise _error(f"Peak HTTP {exc.code}: {body}", refused, exc.code, proxy) from exc
    except urllib.error.URLError as exc:  # pragma: no cover - network path
        raise PeakError(f"Could not reach Peak: {exc.reason}") from exc

    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise PeakError(f"Peak sent back non-JSON: {raw!r}", status_code=status) from exc
    if not isinstance(payload, dict):
        raise PeakError(f"Peak sent back non-JSON: {raw!r}", status_code=status)

    if not payload.get("success"):
        text = payload.get("error", "unknown error")
        raise _error(f"Solve failed: {text}", payload, status, proxy)

    token = (payload.get("data") or {}).get("token")
    if not token:
        raise PeakError(
            f"No token in Peak response: {payload!r}",
            status_code=status,
            task_id=payload.get("task_id"),
        )
    return token
