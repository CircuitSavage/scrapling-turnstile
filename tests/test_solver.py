"""Unit tests that stub out the browser and the network.

Run with: pytest -q
"""

import pytest

from scrapling_turnstile import (
    PeakError,
    solve_turnstile,
    turnstile_action,
)
from scrapling_turnstile import peak, solver


class FakeElement:
    def __init__(self, sitekey):
        self._sitekey = sitekey

    def get_attribute(self, name):
        return self._sitekey if name == "data-sitekey" else None


class FakePage:
    """Just enough of a sync Playwright/Camoufox page for the solver."""

    def __init__(self, sitekey=None, existing=None):
        self.url = "https://protected.example/login"
        self._sitekey = sitekey
        self._existing = existing
        self.injected = None

    def query_selector(self, selector):
        if selector == ".cf-turnstile[data-sitekey]" and self._sitekey:
            return FakeElement(self._sitekey)
        return None

    def evaluate(self, js, *args):
        if "cf-turnstile-response" in js and "value" in js and not args:
            return self._existing
        if args:  # the inject call
            self.injected = args[0]
            return True
        return self._sitekey  # sitekey fallback read


def test_returns_existing_token_without_solving(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("should not have called Peak")

    monkeypatch.setattr(peak, "request_token", boom)
    monkeypatch.setattr(solver, "request_token", boom)

    page = FakePage(existing="existing-token-value-0123456789")
    token = solve_turnstile(page, api_key="pk_test")
    assert token == "existing-token-value-0123456789"


def test_solves_and_injects(monkeypatch):
    monkeypatch.setattr(solver, "request_token", lambda *a, **k: "SOLVED-TOKEN")

    page = FakePage(sitekey="0x4AAAAAAABkMYinukE8nzKd")
    token = solve_turnstile(page, api_key="pk_test")
    assert token == "SOLVED-TOKEN"
    assert page.injected == "SOLVED-TOKEN"


def test_turnstile_action_returns_page(monkeypatch):
    monkeypatch.setattr(solver, "request_token", lambda *a, **k: "SOLVED-TOKEN")

    page = FakePage(sitekey="0x4AAAAAAABkMYinukE8nzKd")
    action = turnstile_action(api_key="pk_test")
    # Scrapling calls the action with the page and expects the page back.
    assert action(page) is page
    assert page.injected == "SOLVED-TOKEN"


def test_raises_when_no_sitekey():
    page = FakePage(sitekey=None)
    with pytest.raises(PeakError):
        solve_turnstile(page, api_key="pk_test", wait=0)


def test_build_body_shape():
    body = peak.build_body("0xSITEKEY", "https://x.example/", "http://u:p@h:1")
    assert body == {
        "task_type": "turnstiletask",
        "url": "https://x.example/",
        "sitekey": "0xSITEKEY",
        "proxy": "http://u:p@h:1",
    }


def test_build_body_without_proxy_uses_proxyless_task():
    # Peak answers HTTP 400 "Missing required fields: sitekey, url, proxy"
    # when turnstiletask arrives with no proxy.
    for empty in (None, ""):
        body = peak.build_body("0xSITEKEY", "https://x.example/", empty)
        assert body == {
            "task_type": "turnstiletaskproxyless",
            "url": "https://x.example/",
            "sitekey": "0xSITEKEY",
        }


class LateWidgetPage(FakePage):
    """The widget appears only after a few polls, as on a slow page."""

    def __init__(self, sitekey, appears_after):
        super().__init__(sitekey=None)
        self._late_sitekey = sitekey
        self._polls_left = appears_after
        self.waited_ms = []

    def wait_for_timeout(self, ms):
        self.waited_ms.append(ms)
        self._polls_left -= 1
        if self._polls_left <= 0:
            self._sitekey = self._late_sitekey


def test_waits_for_a_widget_that_renders_late(monkeypatch):
    seen = {}

    def fake_request(sitekey, url, **kwargs):
        seen["sitekey"] = sitekey
        return "SOLVED-TOKEN"

    monkeypatch.setattr(solver, "request_token", fake_request)
    page = LateWidgetPage("0x4AAAAAAABkMYinukE8nzKd", appears_after=3)
    assert solve_turnstile(page, api_key="pk_test", wait=5) == "SOLVED-TOKEN"
    assert seen["sitekey"] == "0x4AAAAAAABkMYinukE8nzKd"
    assert len(page.waited_ms) == 3


def test_wait_zero_reads_the_page_once():
    page = LateWidgetPage("0x4AAAAAAABkMYinukE8nzKd", appears_after=1)
    with pytest.raises(PeakError):
        solve_turnstile(page, api_key="pk_test", wait=0)
    assert page.waited_ms == []


class PatchrightLikePage(FakePage):
    """evaluate() takes isolated_context, as Patchright's does."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.inject_kwargs = None

    def evaluate(self, js, *args, **kwargs):
        if args:
            self.inject_kwargs = kwargs
        return super().evaluate(js, *args)


def test_injection_asks_patchright_for_the_main_world(monkeypatch):
    monkeypatch.setattr(solver, "request_token", lambda *a, **k: "SOLVED-TOKEN")
    page = PatchrightLikePage(sitekey="0x4AAAAAAABkMYinukE8nzKd")
    solve_turnstile(page, api_key="pk_test")
    assert page.injected == "SOLVED-TOKEN"
    assert page.inject_kwargs == {"isolated_context": False}


def test_injection_falls_back_when_the_page_rejects_the_keyword(monkeypatch):
    # FakePage.evaluate has no **kwargs, like plain Playwright and Camoufox.
    monkeypatch.setattr(solver, "request_token", lambda *a, **k: "SOLVED-TOKEN")
    page = FakePage(sitekey="0x4AAAAAAABkMYinukE8nzKd")
    assert solver.inject_token(page, "TOKEN-123") is True
    assert page.injected == "TOKEN-123"


class AsyncElement:
    def __init__(self, sitekey):
        self._sitekey = sitekey

    async def get_attribute(self, name):
        return self._sitekey if name == "data-sitekey" else None


class AsyncPatchrightLikePage:
    def __init__(self, sitekey):
        self.url = "https://protected.example/login"
        self._sitekey = sitekey
        self.injected = None
        self.inject_kwargs = None

    async def query_selector(self, selector):
        if selector == ".cf-turnstile[data-sitekey]" and self._sitekey:
            return AsyncElement(self._sitekey)
        return None

    async def evaluate(self, js, *args, **kwargs):
        if args:
            self.injected = args[0]
            self.inject_kwargs = kwargs
            return True
        return None


def test_async_solve_uses_main_world_and_proxyless_task(monkeypatch):
    import asyncio

    sent = {}

    def fake_request(sitekey, url, **kwargs):
        sent.update(peak.build_body(sitekey, url, kwargs.get("proxy")))
        return "SOLVED-TOKEN"

    monkeypatch.setattr(solver, "request_token", fake_request)
    page = AsyncPatchrightLikePage("0x4AAAAAAABkMYinukE8nzKd")
    token = asyncio.run(solver.async_solve_turnstile(page, api_key="pk_test"))
    assert token == "SOLVED-TOKEN"
    assert page.injected == "SOLVED-TOKEN"
    assert page.inject_kwargs == {"isolated_context": False}
    assert sent["task_type"] == "turnstiletaskproxyless"


def test_build_body_omits_app_id_by_default():
    body = peak.build_body("0xSITEKEY", "https://x.example/", None)
    assert "appId" not in body


def test_build_body_includes_app_id_when_given():
    body = peak.build_body("0xSITEKEY", "https://x.example/", None, "app_abc123")
    assert body["appId"] == "app_abc123"


def test_request_token_reads_app_id_from_env(monkeypatch):
    captured = {}

    def fake_build(sitekey, url, proxy, app_id=None):
        captured["app_id"] = app_id
        return {"task_type": "turnstiletaskproxyless", "url": url, "sitekey": sitekey}

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            import json as _j

            return _j.dumps({"success": True, "data": {"token": "T"}}).encode()

    monkeypatch.setenv("PEAK_API_KEY", "pk_x")
    monkeypatch.setenv("PEAK_APP_ID", "app_env")
    monkeypatch.setattr(peak, "build_body", fake_build)
    monkeypatch.setattr(peak.urllib.request, "urlopen", lambda *a, **k: FakeResp())
    peak.request_token("0xSITEKEY", "https://x.example/")
    assert captured["app_id"] == "app_env"


# --------------------------------------------------------------------------- #
# Widgets drawn with turnstile.render(): frame-list sitekey, WATCH_SCRIPT
# --------------------------------------------------------------------------- #

import json
import os
import shutil
import subprocess

from scrapling_turnstile import WATCH_SCRIPT, read_sitekey, sitekey_from_src

PATH_SRC = (
    "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/g/turnstile"
    "/f/av0/rch/usfth/0x4AAAAAAABkMYinukE8nzKd/auto/fbE/new/normal?lang=auto"
)


def test_sitekey_from_src_reads_the_path_form():
    assert sitekey_from_src(PATH_SRC) == "0x4AAAAAAABkMYinukE8nzKd"


def test_sitekey_from_src_reads_the_query_form():
    src = "https://challenges.cloudflare.com/turnstile/if?sitekey=0x4AAAAAAABkMYinukE8nzKd&x=1"
    assert sitekey_from_src(src) == "0x4AAAAAAABkMYinukE8nzKd"


@pytest.mark.parametrize(
    "src",
    [None, "", 42, "https://example.com/0x4AAAAAAABkMYinukE8nzKd/", "https://challenges.cloudflare.com/turnstile/v0/api.js"],
)
def test_sitekey_from_src_rejects_other_urls(src):
    assert sitekey_from_src(src) is None


class FakeFrame:
    def __init__(self, url):
        self.url = url


class ExplicitRenderPage(FakePage):
    """No data-sitekey anywhere; the widget frame shows up in page.frames."""

    def __init__(self, frame_urls, js_value=None):
        super().__init__(sitekey=None)
        self.frames = [FakeFrame(u) for u in frame_urls]
        self._js_value = js_value

    def evaluate(self, js, *args):
        if args:
            self.injected = args[0]
            return False
        if "cf-turnstile-response" in js:
            return None
        return self._js_value


def test_read_sitekey_falls_back_to_the_frame_list():
    page = ExplicitRenderPage(["https://protected.example/login", PATH_SRC])
    assert read_sitekey(page) == "0x4AAAAAAABkMYinukE8nzKd"


def test_read_sitekey_returns_none_without_a_widget_frame():
    page = ExplicitRenderPage(["https://protected.example/login", "about:blank"])
    assert read_sitekey(page) is None


def test_read_sitekey_parses_an_iframe_src_returned_by_page_js():
    page = ExplicitRenderPage([], js_value=PATH_SRC)
    assert read_sitekey(page) == "0x4AAAAAAABkMYinukE8nzKd"


def test_read_sitekey_prefers_a_recorded_render_call():
    page = ExplicitRenderPage([PATH_SRC], js_value="0x4AAAAAAARECORDEDRECORD")
    assert read_sitekey(page) == "0x4AAAAAAARECORDEDRECORD"


def test_read_sitekey_survives_a_page_without_frames_or_working_js():
    class Broken(FakePage):
        def evaluate(self, js, *args):
            raise RuntimeError("execution context destroyed")

    assert read_sitekey(Broken()) is None


def test_solve_uses_the_frame_sitekey(monkeypatch):
    seen = {}

    def fake_request(sitekey, url, **kwargs):
        seen["sitekey"] = sitekey
        return "SOLVED-TOKEN"

    monkeypatch.setattr(solver, "request_token", fake_request)
    page = ExplicitRenderPage(["https://protected.example/login", PATH_SRC])
    assert solve_turnstile(page, api_key="pk_test", wait=0) == "SOLVED-TOKEN"
    assert seen["sitekey"] == "0x4AAAAAAABkMYinukE8nzKd"
    assert page.injected == "SOLVED-TOKEN"


def test_async_read_sitekey_falls_back_to_the_frame_list():
    import asyncio

    page = AsyncPatchrightLikePage(None)
    page.frames = [FakeFrame(PATH_SRC)]
    assert asyncio.run(solver.async_read_sitekey(page)) == "0x4AAAAAAABkMYinukE8nzKd"


def test_no_sitekey_error_names_the_wait():
    page = FakePage(sitekey=None)
    with pytest.raises(PeakError) as err:
        solve_turnstile(page, api_key="pk_test", wait=0)
    assert "after 0s" in str(err.value)


def test_watch_script_is_an_absolute_path_to_a_shipped_file():
    assert os.path.isabs(WATCH_SCRIPT)
    assert os.path.isfile(WATCH_SCRIPT)
    source = open(WATCH_SCRIPT, encoding="utf-8").read()
    assert "__stWidgets" in source
    # api.js refuses to load when "turnstile" is already a window property.
    assert "defineProperty" not in source


def test_versions_agree():
    import scrapling_turnstile

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pyproject = open(os.path.join(root, "pyproject.toml"), encoding="utf-8").read()
    assert 'version = "%s"' % scrapling_turnstile.__version__ in pyproject
    assert "scrapling-turnstile/%s " % scrapling_turnstile.__version__ in open(
        peak.__file__, encoding="utf-8"
    ).read()


NODE = shutil.which("node")

_HARNESS = r"""
const vm = require('vm'), fs = require('fs');
const [watchPath, readJs, injectJs] = [process.argv[2], process.argv[3], process.argv[4]];
const listeners = {};
const fields = [{ value: '', dispatchEvent() {} }];
const document = {
  addEventListener: (t, f) => { (listeners[t] = listeners[t] || []).push(f); },
  querySelector: () => null,
  querySelectorAll: (s) => (s.indexOf('cf-turnstile-response') !== -1 ? fields : []),
};
const win = { document };
win.window = win; win.top = win;
class Event { constructor(t) { this.type = t; } }
const ctx = vm.createContext({ window: win, document, Event, Array, String });
const run = (src) => vm.runInContext(src, ctx);
const out = {};
run(fs.readFileSync(watchPath, 'utf8'));
run(fs.readFileSync(watchPath, 'utf8'));          // a second run must be a no-op
out.turnstileDefinedEarly = 'turnstile' in win;
let rendered = 0, calls = 0, got = null;
win.turnstile = { render() { rendered++; return 'w1'; } };
(listeners.load || []).forEach((f) => f());       // api.js load event
(listeners.load || []).forEach((f) => f());
const cb = (t) => { calls++; got = t; };
out.renderReturn = win.turnstile.render('#w', { sitekey: '0x4AAAAAAAFAKEFAKEFAKEFA', callback: cb });
win.turnstile.render('#w2', { sitekey: '0x4AAAAAAAFAKEFAKEFAKEFA', callback: cb });
out.rendered = rendered;
out.widgets = win.__stWidgets.length;
out.sitekey = run('(' + readJs + ')()');
out.fired = run('(' + injectJs + ')')('TOKEN-XYZ');
out.calls = calls; out.got = got; out.field = fields[0].value;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_watch_script_records_render_and_inject_runs_the_callback_once(tmp_path):
    harness = tmp_path / "harness.js"
    harness.write_text(_HARNESS, encoding="utf-8")
    done = subprocess.run(
        [NODE, str(harness), WATCH_SCRIPT, solver._READ_SITEKEY_JS, solver._INJECT_TOKEN_JS],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["turnstileDefinedEarly"] is False
    assert out["renderReturn"] == "w1"
    assert out["rendered"] == 2
    assert out["widgets"] == 2
    assert out["sitekey"] == "0x4AAAAAAAFAKEFAKEFAKEFA"
    assert out["fired"] is True
    assert out["calls"] == 1  # two widgets share one function: it runs once
    assert out["got"] == "TOKEN-XYZ"
    assert out["field"] == "TOKEN-XYZ"
