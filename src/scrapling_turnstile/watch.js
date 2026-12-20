// Init script for Scrapling's init_script= option (scrapling-turnstile).
// Wraps turnstile.render so the sitekey and the success callback of a widget
// drawn from JavaScript stay readable on the page. Those widgets carry no
// data-sitekey and no data-callback attribute.
(() => {
  if (window.top !== window || window.__stWatching) return;
  window.__stWatching = true;
  window.__stWidgets = [];
  const wrap = (ts) => {
    try {
      if (!ts || ts.__stWrapped || typeof ts.render !== 'function') return ts;
      const render = ts.render;
      ts.render = function (container, params) {
        try {
          const p = params || {};
          window.__stWidgets.push({ sitekey: p.sitekey, callback: p.callback });
        } catch (e) {}
        return render.apply(this, arguments);
      };
      ts.__stWrapped = true;
    } catch (e) {}
    return ts;
  };
  // api.js refuses to start when "turnstile" is already a property of window,
  // so no setter trap. A script's load event fires before api.js runs the
  // site's onload callback, which is early enough to wrap render.
  const check = () => { try { wrap(window.turnstile); } catch (e) {} };
  document.addEventListener('load', check, true);
  document.addEventListener('readystatechange', check, true);
})();
