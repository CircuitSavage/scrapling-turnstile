"""Error mapping tests. No network: Peak's replies are canned and served
through a patched urlopen, so the real reply parsing in ``request_token`` runs.

The reply bodies are copies of what api.peak.fo sent on 2026-12-21 and
2026-12-24. Run with: pytest -q
"""

import asyncio
import io
import json
import urllib.error

import pytest

from scrapling_turnstile import (
    PeakError,
    PeakProxyError,
    async_solve_turnstile,
    request_token,
    solve_turnstile,
    turnstile_action,
)
from scrapling_turnstile import peak
from scrapling_turnstile.peak import _proxy_host

SITEKEY = "0x4AAAAAAABkMYinukE8nzYS"
URL = "https://protected.example/login"

PROXY_REPLY = {
    "success": False,
    "error": "Proxy connection failed - verify proxy format (http://user:pass@ip:port) and availability",
    "error_code": "proxy_error",
    "task_id": "57ae8ca3-cfb1-406d-b8c7-b651c2aa22b8",
}
TIMEOUT_REPLY = {
    "success": False,
    "error": "Request timed out - try again or use a faster proxy",
    "error_code": "timeout",
    "task_id": "03ecced5-fc7d-484b-ba9f-1cab2a2dd682",
}
UNKNOWN_REPLY = {
    "success": False,
    "error": "Solve failed - please try again",
    "error_code": "unknown",
    "task_id": "c1a6e6a6-a8c0-4db3-b3a3-054693ddb2cb",
}
MISSING_FIELDS_REPLY = {
    "success": False,
    "error": "Missing required fields: sitekey, url, proxy",
    "error_code": "missing_fields",
}


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def replying(monkeypatch, body, status=200):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

    def fake_urlopen(req, timeout=None):
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "error", {}, io.BytesIO(raw))
        return FakeResponse(raw)

    monkeypatch.setattr(peak.urllib.request, "urlopen", fake_urlopen)


def call(**kwargs):
    return request_token(SITEKEY, URL, api_key="pk_test_key", **kwargs)


class Page:
    """A page the solver must not touch: the sitekey is passed in and the
    solve fails before any injection."""

    url = URL

    def evaluate(self, *args, **kwargs):
        return None


class AsyncPage:
    url = URL

    async def evaluate(self, *args, **kwargs):
        return None


def test_proxy_error_with_a_proxy_names_the_host_and_hides_the_login(monkeypatch):
    replying(monkeypatch, PROXY_REPLY)
    with pytest.raises(PeakProxyError) as ctx:
        call(proxy="http://scott:tiger@203.0.113.7:8080")
    exc = ctx.value
    assert exc.proxy_sent is True
    assert exc.error_code == "proxy_error"
    assert exc.status_code == 200
    assert exc.task_id == PROXY_REPLY["task_id"]
    text = str(exc)
    assert text.startswith("Solve failed: " + PROXY_REPLY["error"] + ". ")
    assert "(203.0.113.7:8080)" in text
    assert "scott" not in text and "tiger" not in text


def test_proxy_error_without_a_proxy_points_at_peak(monkeypatch):
    replying(monkeypatch, PROXY_REPLY)
    with pytest.raises(PeakProxyError) as ctx:
        call()
    exc = ctx.value
    assert exc.proxy_sent is False
    assert "sent no proxy" in str(exc)
    assert peak.STATUS_URL in str(exc)
    assert "curl" not in str(exc)


def test_proxy_error_is_still_a_peak_error(monkeypatch):
    assert issubclass(PeakProxyError, PeakError)
    replying(monkeypatch, PROXY_REPLY)
    with pytest.raises(PeakError):
        call(proxy="http://203.0.113.7:8080")


def test_proxy_in_a_format_urlsplit_cannot_read(monkeypatch):
    replying(monkeypatch, PROXY_REPLY)
    with pytest.raises(PeakProxyError) as ctx:
        call(proxy="203.0.113.7:8080:scott:tiger")
    assert "the proxy you passed." in str(ctx.value)
    assert "tiger" not in str(ctx.value)


def test_proxy_host():
    assert _proxy_host("http://u:p@proxy.example:3128") == "proxy.example:3128"
    assert _proxy_host("u:p@10.0.0.1:1080") == "10.0.0.1:1080"
    assert _proxy_host("socks5://10.0.0.1:1080") == "10.0.0.1:1080"
    assert _proxy_host("http://proxy.example") == "proxy.example"
    assert _proxy_host("1.2.3.4:8080:u:p") is None
    assert _proxy_host("") is None


def test_solve_turnstile_raises_it_through_a_page(monkeypatch):
    replying(monkeypatch, PROXY_REPLY)
    with pytest.raises(PeakProxyError) as ctx:
        solve_turnstile(
            Page(),
            api_key="pk_test_key",
            sitekey=SITEKEY,
            proxy="http://scott:tiger@203.0.113.7:8080",
            use_existing=False,
        )
    assert ctx.value.proxy_sent is True
    assert ctx.value.task_id == PROXY_REPLY["task_id"]
    assert "tiger" not in str(ctx.value)


def test_turnstile_action_lets_it_out_for_scrapling_to_log(monkeypatch):
    replying(monkeypatch, PROXY_REPLY)
    action = turnstile_action(api_key="pk_test_key", sitekey=SITEKEY, use_existing=False)
    with pytest.raises(PeakProxyError) as ctx:
        action(Page())
    assert ctx.value.proxy_sent is False


def test_async_solve_raises_it_too(monkeypatch):
    replying(monkeypatch, PROXY_REPLY)
    with pytest.raises(PeakProxyError) as ctx:
        asyncio.run(
            async_solve_turnstile(
                AsyncPage(),
                api_key="pk_test_key",
                sitekey=SITEKEY,
                proxy="http://scott:tiger@proxy.example:3128",
                use_existing=False,
            )
        )
    assert ctx.value.proxy_sent is True
    assert "(proxy.example:3128)" in str(ctx.value)
    assert "tiger" not in str(ctx.value)


@pytest.mark.parametrize("reply", [TIMEOUT_REPLY, UNKNOWN_REPLY])
def test_other_codes_stay_plain_peak_errors_with_fields(monkeypatch, reply):
    replying(monkeypatch, reply)
    with pytest.raises(PeakError) as ctx:
        call(proxy="http://203.0.113.7:8080")
    exc = ctx.value
    assert type(exc) is PeakError
    assert str(exc) == "Solve failed: " + reply["error"]
    assert exc.error_code == reply["error_code"]
    assert exc.status_code == 200
    assert exc.task_id == reply["task_id"]


def test_http_400_keeps_its_text_and_gains_fields(monkeypatch):
    replying(monkeypatch, MISSING_FIELDS_REPLY, status=400)
    with pytest.raises(PeakError) as ctx:
        call()
    exc = ctx.value
    assert type(exc) is PeakError
    assert str(exc) == "Peak HTTP 400: " + json.dumps(MISSING_FIELDS_REPLY)
    assert exc.error_code == "missing_fields"
    assert exc.status_code == 400
    assert exc.task_id is None


def test_http_error_carrying_proxy_error_maps_too(monkeypatch):
    replying(monkeypatch, PROXY_REPLY, status=502)
    with pytest.raises(PeakProxyError) as ctx:
        call(proxy="http://scott:tiger@203.0.113.7:8080")
    exc = ctx.value
    assert exc.status_code == 502
    assert str(exc).startswith("Peak HTTP 502: ")
    assert "(203.0.113.7:8080)" in str(exc)
    assert "tiger" not in str(exc)


def test_http_error_with_a_body_that_is_no_json(monkeypatch):
    replying(monkeypatch, b"<html>502 Bad Gateway</html>", status=502)
    with pytest.raises(PeakError) as ctx:
        call()
    assert type(ctx.value) is PeakError
    assert ctx.value.status_code == 502
    assert ctx.value.error_code is None
    assert str(ctx.value) == "Peak HTTP 502: <html>502 Bad Gateway</html>"


def test_http_200_with_a_body_that_is_no_json(monkeypatch):
    replying(monkeypatch, b"<html>hello</html>")
    with pytest.raises(PeakError) as ctx:
        call()
    assert "non-JSON" in str(ctx.value)
    assert ctx.value.status_code == 200


def test_json_that_is_no_object(monkeypatch):
    replying(monkeypatch, ["x"])
    with pytest.raises(PeakError) as ctx:
        call()
    assert "non-JSON" in str(ctx.value)
    assert ctx.value.status_code == 200


def test_reply_without_a_code(monkeypatch):
    replying(monkeypatch, {"success": False, "error": "insufficient balance"})
    with pytest.raises(PeakError) as ctx:
        call()
    assert str(ctx.value) == "Solve failed: insufficient balance"
    assert ctx.value.error_code is None
    assert ctx.value.task_id is None


def test_success_reply_without_a_token(monkeypatch):
    replying(monkeypatch, {"success": True, "data": {}, "task_id": "t-1"})
    with pytest.raises(PeakError) as ctx:
        call()
    assert str(ctx.value).startswith("No token in Peak response")
    assert ctx.value.task_id == "t-1"
    assert ctx.value.status_code == 200


def test_errors_raised_before_any_request_have_empty_fields(monkeypatch):
    monkeypatch.delenv("PEAK_API_KEY", raising=False)
    with pytest.raises(PeakError) as ctx:
        request_token(SITEKEY, URL)
    exc = ctx.value
    assert "No Peak API key" in str(exc)
    assert exc.error_code is None and exc.status_code is None and exc.task_id is None


def test_success_still_returns_the_token(monkeypatch):
    replying(monkeypatch, {"success": True, "data": {"token": "XXXX.TEST"}})
    assert call() == "XXXX.TEST"
