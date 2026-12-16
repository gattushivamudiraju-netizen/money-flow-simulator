"""Live, animated views for the money-flow page. Each function returns one self-contained HTML page
(no outside downloads) for streamlit.components.v1.html.

    sector_race_html   - press play: sectors race through the day as money comes in and goes out
    ticker_html        - a scrolling exchange-style strip of the latest signals and big orders
"""
from __future__ import annotations

import json

import pandas as pd

CRORE = 1e7


def _payload(obj) -> str:
    """JSON for embedding inside <script> (cannot close the tag)."""
    return json.dumps(obj, default=str).replace("</", "<\\/")


# ---------------------------------------------------------------- data helpers
def sector_race_frames(indicators: dict[str, pd.DataFrame], sector_of, day=None) -> dict:
    """Running net money flow (₹ Cr) per sector, bar by bar through one session (default: the latest)."""
    per_sector: dict[str, pd.Series] = {}
    last_day = day
    for ind in ([] if day is not None else indicators.values()):
        if ind is not None and len(ind):
            d = ind.index[-1].date()
            last_day = d if last_day is None or d > last_day else last_day
    if last_day is None:
        return {"times": [], "series": {}}
    for sym, ind in indicators.items():
        if ind is None or not len(ind) or "money_flow" not in ind:
            continue
        sess = ind[[t.date() == last_day for t in ind.index]]
        if sess.empty:
            continue
        flow = sess["money_flow"] / CRORE
        sec = sector_of(sym)
        per_sector[sec] = flow if sec not in per_sector else per_sector[sec].add(flow, fill_value=0.0)
    if not per_sector:
        return {"times": [], "series": {}}
    frame = pd.DataFrame(per_sector).sort_index().fillna(0.0).cumsum()
    return {"times": [t.strftime("%H:%M") for t in frame.index],
            "series": {c: [round(float(v), 2) for v in frame[c]] for c in frame.columns}}


# ---------------------------------------------------------------- shared look
_BASE_CSS = """
html,body{margin:0;background:transparent;color:#f5f5f7;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",Inter,"Segoe UI",Roboto,sans-serif;
  overflow:hidden}
.tip{position:absolute;pointer-events:none;background:rgba(28,28,30,.96);border:1px solid rgba(255,255,255,.15);
  padding:7px 10px;border-radius:8px;font-size:12px;line-height:1.45;display:none;white-space:nowrap;z-index:5}
.btn{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.18);color:#f5f5f7;border-radius:8px;
  padding:5px 12px;font-size:13px;cursor:pointer}
.btn:hover{background:rgba(255,255,255,.16)}
"""


# ---------------------------------------------------------------- 🏁 sector race
_RACE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>__CSS__
#top{display:flex;align-items:center;gap:10px;padding:8px 10px;margin-bottom:8px;background:#1c1c1e;
  border:1px solid rgba(84,84,88,.35);border-radius:14px;flex-wrap:wrap}
#clock{font-size:24px;font-weight:700;letter-spacing:-.02em;min-width:72px;font-variant-numeric:tabular-nums}
#net{font-size:13px;color:rgba(235,235,245,.75);font-variant-numeric:tabular-nums}
#slider{flex:1;min-width:120px;accent-color:#0a84ff}
#stage{position:relative;height:__H__px}
.row{position:absolute;left:0;right:0;height:30px;transition:transform .45s ease}
.name{position:absolute;top:7px;font-size:13px;font-weight:600;white-space:nowrap;color:rgba(235,235,245,.85);
  overflow:hidden;text-overflow:ellipsis}
.bar{position:absolute;top:5px;height:20px;border-radius:6px;transition:width .35s linear,left .35s linear;
  box-shadow:0 1px 6px rgba(0,0,0,.35)}
.val{position:absolute;top:7px;font-size:12px;font-weight:700;white-space:nowrap;transition:left .35s linear;
  font-variant-numeric:tabular-nums}
#zero{position:absolute;top:0;bottom:0;width:0;border-left:1px dashed rgba(235,235,245,.3)}
</style></head><body>
<div id="top"><button class="btn" id="play">⏸ Pause</button><div id="clock">09:15</div>
<input id="slider" type="range" min="0" value="0"><div id="net"></div>
<select class="btn" id="speed"><option value="420">1x</option><option value="200" selected>2x</option>
<option value="90">4x</option></select></div>
<div id="stage"><div id="zero"></div></div>
<script>
const D = __DATA__;
const stage = document.getElementById("stage"), clock = document.getElementById("clock"),
      slider = document.getElementById("slider"), playBtn = document.getElementById("play"),
      netEl = document.getElementById("net"), speedSel = document.getElementById("speed");
const names = Object.keys(D.series), N = D.times.length;
if (!N) { stage.innerHTML = '<div style="padding:30px;opacity:.7">No data for the latest session yet.</div>'; }
slider.max = Math.max(0, N - 1);
let maxAbs = 1; names.forEach(n => D.series[n].forEach(v => { maxAbs = Math.max(maxAbs, Math.abs(v)); }));
const W = () => stage.clientWidth, LABEL = 118, MID = () => LABEL + (W() - LABEL) / 2;
const rows = {};
names.forEach(n => {
  const r = document.createElement("div"); r.className = "row";
  r.innerHTML = '<div class="name"></div><div class="bar"></div><div class="val"></div>';
  r.querySelector(".name").textContent = n; stage.appendChild(r); rows[n] = r;
});
const fmt = v => (v >= 0 ? "+" : "−") + "₹" + Math.abs(v).toLocaleString("en-IN", {maximumFractionDigits: 1}) + " Cr";
function draw(i) {
  const mid = MID(), half = (W() - LABEL) / 2 - 70;
  document.getElementById("zero").style.left = mid + "px";
  const order = names.slice().sort((a, b) => D.series[b][i] - D.series[a][i]);
  let net = 0;
  order.forEach((n, k) => {
    const v = D.series[n][i]; net += v;
    const r = rows[n], w = Math.max(2, Math.abs(v) / maxAbs * half);
    r.style.transform = `translateY(${k * 33}px)`;
    const bar = r.querySelector(".bar"), val = r.querySelector(".val"), nm = r.querySelector(".name");
    bar.style.width = w + "px"; bar.style.left = (v >= 0 ? mid : mid - w) + "px";
    bar.style.background = v >= 0 ? "linear-gradient(90deg,#248a3d,#34c759)" : "linear-gradient(270deg,#d7382f,#ff5f55)";
    val.textContent = fmt(v); val.style.color = v >= 0 ? "#4be07a" : "#ff6961";
    val.style.left = (v >= 0 ? mid + w + 6 : Math.max(LABEL, mid - w - 6 - val.offsetWidth)) + "px";
    nm.style.left = "0px"; nm.style.width = (LABEL - 8) + "px"; nm.style.textAlign = "right";
  });
  stage.style.height = (order.length * 33 + 4) + "px";
  clock.textContent = D.times[i]; slider.value = i;
  netEl.innerHTML = "Market net <b style='color:" + (net >= 0 ? "#4be07a" : "#ff6961") + "'>" + fmt(net) + "</b>";
}
let i = 0, playing = N > 1, timer = null;
function step() { if (!playing) return; if (i < N - 1) { i++; draw(i); timer = setTimeout(step, +speedSel.value); }
  else { playing = false; playBtn.textContent = "↺ Replay"; } }
playBtn.onclick = () => {
  if (playing) { playing = false; clearTimeout(timer); playBtn.textContent = "▶ Play"; return; }
  if (i >= N - 1) i = 0; playing = true; playBtn.textContent = "⏸ Pause"; draw(i); timer = setTimeout(step, +speedSel.value);
};
slider.oninput = () => { playing = false; clearTimeout(timer); playBtn.textContent = "▶ Play"; i = +slider.value; draw(i); };
if (N) { draw(0); if (playing) timer = setTimeout(step, 600); else playBtn.textContent = "▶ Play"; }
window.addEventListener("resize", () => N && draw(i));
</script></body></html>"""


def sector_race_html(frames: dict, height: int = 380) -> str:
    return (_RACE.replace("__CSS__", _BASE_CSS).replace("__H__", str(height))
            .replace("__DATA__", _payload(frames)))


# ---------------------------------------------------------------- 📟 ticker tape
_TICKER = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>__CSS__
.tape{overflow:hidden;white-space:nowrap;border-radius:10px;border:1px solid rgba(255,255,255,.1);
  background:linear-gradient(90deg,rgba(0,0,0,.85),rgba(28,28,30,.92));height:38px;position:relative}
.tape:before,.tape:after{content:"";position:absolute;top:0;bottom:0;width:40px;z-index:2}
.tape:before{left:0;background:linear-gradient(90deg,rgba(0,0,0,1),rgba(0,0,0,0))}
.tape:after{right:0;background:linear-gradient(270deg,rgba(0,0,0,1),rgba(0,0,0,0))}
.move{display:inline-block;padding-left:100%;animation:scroll __SEC__s linear infinite}
.tape:hover .move{animation-play-state:paused}
.it{display:inline-block;margin-right:34px;font-size:14px;line-height:38px}
.b{color:#4be07a}.s{color:#ff6961}.n{color:#d1d1d6}
@keyframes scroll{from{transform:translateX(0)}to{transform:translateX(-100%)}}
</style></head><body><div class="tape"><div class="move" id="m"></div></div>
<script>
const D = __DATA__, m = document.getElementById("m");
const make = () => D.map(x => { const s = document.createElement("span"); s.className = "it " + x.k; s.textContent = x.t; return s; });
if (!D.length) { const s = document.createElement("span"); s.className = "it n"; s.textContent = "Waiting for signals and big orders…"; m.appendChild(s); }
make().forEach(s => m.appendChild(s));
let next = null;                                   // new items wait for the tape to finish its lap: no jump
window.addEventListener("message", ev => {
  const u = ev.data && ev.data.mfs;
  if (u && Array.isArray(u.items)) next = u;
});
m.addEventListener("animationiteration", () => {
  if (!next) return;
  D.length = 0; next.items.forEach(x => D.push(x));
  m.replaceChildren(...make());
  if (!D.length) { const s = document.createElement("span"); s.className = "it n"; s.textContent = "Waiting for signals and big orders…"; m.appendChild(s); }
  m.style.animationDuration = next.sec + "s"; next = null;
});
</script></body></html>"""


def ticker_items(signals: pd.DataFrame, feed: pd.DataFrame, limit: int = 30) -> list[dict]:
    """Newest first: signals as ▲/▼ with entry, big orders as 🐋 with ₹ Cr."""
    items = []
    if signals is not None and not signals.empty:
        for _, r in signals.iterrows():
            buy = r["side"] == "BUY"
            star = "⭐ " if r.get("strength") == "Strong" else ""
            items.append((r["time"], {"k": "b" if buy else "s",
                                      "t": f"{star}{'▲ BUY' if buy else '▼ SELL'} {r['symbol']} @ ₹{r['entry']:,.2f} "
                                           f"· SL ₹{r['stop']:,.2f} · {r['time']:%H:%M}"}))
    if feed is not None and not feed.empty:
        for _, r in feed.iterrows():
            k = "b" if r["side"] == "Buy" else "s" if r["side"] == "Sell" else "n"
            items.append((r["time"], {"k": k, "t": f"🐋 {r['symbol']} {str(r['side']).lower()} "
                                                   f"₹{r['value_cr']:,.1f} Cr · {r['rvol']:.1f}x · {r['time']:%H:%M}"}))
    items.sort(key=lambda x: x[0], reverse=True)
    return [x[1] for x in items[:limit]]


def ticker_seconds(items: list[dict]) -> int:
    return max(25, min(160, 5 * len(items)))          # roughly constant reading speed


def ticker_payload(items: list[dict]) -> dict:
    """What an open ticker swaps in at the end of its current lap."""
    return {"items": items, "sec": ticker_seconds(items)}


def ticker_html(items: list[dict]) -> str:
    seconds = ticker_seconds(items)
    return (_TICKER.replace("__CSS__", _BASE_CSS).replace("__SEC__", str(seconds))
            .replace("__DATA__", _payload(items)))
