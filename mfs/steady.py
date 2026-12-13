"""Keep the screen still while data refreshes.

CandleStore   new candles are fetched in the background; the page keeps showing the last good data
              meanwhile, so a refresh never shows a "loading" spinner (only the very first load does).
steady_page   shows one of our animated HTML pages (money river, ticker) and, on later refreshes,
              hands it the new numbers instead of reloading it, so it never blinks or restarts.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any, Callable


class CandleStore:
    """Last good data per key, refreshed in a background thread when its bucket label changes."""

    def __init__(self, max_keys: int = 40):
        self.max_keys = max_keys
        self._lock = threading.Lock()
        self._items: dict[Any, tuple[str, Any, float]] = {}
        self._busy: set = set()
        self.last_error = ""

    def get(self, key, bucket: str, loader: Callable[[], Any], first_load: Callable | None = None):
        """Data for key. First time: load now (wrapped by first_load, e.g. a spinner). Later, when bucket
        changed: return the old data at once and refresh in the background."""
        with self._lock:
            have = self._items.get(key)
            if have is not None:
                self._items[key] = (have[0], have[1], time.time())      # recently used
        if have is None:
            data = first_load(loader) if first_load else loader()
            if data:
                self._put(key, bucket, data)
            return data
        if have[0] != bucket:
            self._refresh(key, bucket, loader)
        return have[1]

    def _put(self, key, bucket, data) -> None:
        with self._lock:
            self._items[key] = (bucket, data, time.time())
            while len(self._items) > self.max_keys:                  # forget the least recently used
                oldest = min(self._items, key=lambda k: self._items[k][2])
                del self._items[oldest]

    def _refresh(self, key, bucket, loader) -> None:
        with self._lock:
            if key in self._busy:
                return
            self._busy.add(key)

        def work():
            try:
                data = loader()
                if data:                       # an empty answer (network hiccup) keeps the old data
                    self._put(key, bucket, data)
                    self.last_error = ""
            except Exception as exc:           # keep showing the old data
                self.last_error = f"{type(exc).__name__}: {exc}"
            finally:
                with self._lock:
                    self._busy.discard(key)

        threading.Thread(target=work, name="candle-refresh", daemon=True).start()

    def wait_idle(self, timeout: float = 5.0) -> None:
        """For tests: wait until no background refresh is running."""
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                if not self._busy:
                    return
            time.sleep(0.01)


# ---- steady HTML pages -------------------------------------------------------------------------------
_JS = r"""
export default function (component) {
  const { data, parentElement } = component;
  if (!data) return;
  let f = parentElement.querySelector("iframe");
  if (!f || f.dataset.ver !== data.ver) {            // first time (or a different picture): build it
    if (f) f.remove();
    f = document.createElement("iframe");
    f.dataset.ver = data.ver;
    f.dataset.sig = data.sig;
    f.setAttribute("title", data.ver);
    // color-scheme must match the page inside (light/normal), otherwise Chrome paints the frame white
    f.style.cssText = "width:100%;border:0;display:block;background:transparent;color-scheme:light;height:" +
      data.height + "px";
    f.srcdoc = data.html;
    parentElement.appendChild(f);
    return;
  }
  f.style.height = data.height + "px";
  if (f.dataset.sig !== data.sig) {                  // same picture, new numbers: hand them over, no reload
    f.dataset.sig = data.sig;
    try { f.contentWindow.postMessage({ mfs: data.payload }, "*"); } catch (e) {}
  }
}
"""

_component = None


def _get_component():
    global _component
    if _component is None:
        import streamlit as st
        v2 = getattr(getattr(st, "components", None), "v2", None)
        if v2 is None:
            try:
                import streamlit.components.v2 as v2  # noqa: F811
            except Exception:
                v2 = None
        if v2 is None or not hasattr(v2, "component"):
            _component = False
        else:
            _component = v2.component("mfs_steady_page", html='<div class="mfs-steady"></div>',
                                      css=":host{display:block}.mfs-steady{display:none}", js=_JS)
    return _component


def signature(payload: Any) -> str:
    return hashlib.md5(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def steady_page(html: str, payload: Any, height: int, ver: str, key: str, fallback: Callable | None = None) -> None:
    """Show html once; later calls with the same ver only send payload to the page (window 'message'
    event, data in event.data.mfs). A different ver rebuilds the page."""
    comp = _get_component()
    if not comp:
        if fallback:
            fallback(html, height)
        return
    comp(key=key, data={"ver": ver, "sig": signature(payload), "payload": payload, "html": html,
                        "height": int(height)}, height=int(height))
