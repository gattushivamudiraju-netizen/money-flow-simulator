"""Live, animated views for the money-flow page. Each function returns one self-contained HTML page
(no outside downloads) for streamlit.components.v1.html.

    sector_race_html   - press play: sectors race through the day as money comes in and goes out
    bubble_pond_html   - every stock is a bubble; buying makes it rise, selling makes it sink
    whale_radar_html   - a radar sweep that blips every big order of the session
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
def sector_race_frames(indicators: dict[str, pd.DataFrame], sector_of) -> dict:
    """Running net money flow (₹ Cr) per sector, bar by bar through the latest session."""
    per_sector: dict[str, pd.Series] = {}
    last_day = None
    for ind in indicators.values():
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


def bubble_rows(summary: pd.DataFrame) -> list[dict]:
    out = []
    for _, r in summary.iterrows():
        out.append({"s": str(r["symbol"]), "sec": str(r.get("sector", "")),
                    "t": round(float(r.get("turnover_cr", 0) or 0), 2),
                    "f": round(float(r.get("net_flow_cr", 0) or 0), 2),
                    "sc": round(float(r.get("score", 0) or 0), 1),
                    "c": round(float(r.get("change_pct", 0) or 0), 2),
                    "p": round(float(r.get("price", 0) or 0), 2)})
    return out


def radar_rows(feed: pd.DataFrame) -> list[dict]:
    out = []
    for _, r in feed.iterrows():
        t = r["time"]
        out.append({"s": str(r["symbol"]), "side": str(r["side"]),
                    "m": t.hour * 60 + t.minute, "hm": t.strftime("%H:%M"),
                    "v": round(float(r["value_cr"]), 2), "rv": round(float(r["rvol"]), 1),
                    "p": round(float(r["price"]), 2)})
    return out


# ---------------------------------------------------------------- shared look
_BASE_CSS = """
html,body{margin:0;background:transparent;color:#e8eaed;font-family:"Source Sans Pro",system-ui,sans-serif;
  overflow:hidden}
.tip{position:absolute;pointer-events:none;background:rgba(18,20,24,.96);border:1px solid rgba(255,255,255,.15);
  padding:7px 10px;border-radius:8px;font-size:12px;line-height:1.45;display:none;white-space:nowrap;z-index:5}
.btn{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.18);color:#e8eaed;border-radius:8px;
  padding:5px 12px;font-size:13px;cursor:pointer}
.btn:hover{background:rgba(255,255,255,.16)}
"""


# ---------------------------------------------------------------- 🏁 sector race
_RACE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>__CSS__
#top{display:flex;align-items:center;gap:10px;padding:4px 2px 8px}
#clock{font-size:26px;font-weight:800;min-width:78px}
#net{font-size:13px;opacity:.85}
#slider{flex:1;accent-color:#26a69a}
#stage{position:relative;height:__H__px}
.row{position:absolute;left:0;right:0;height:30px;transition:transform .45s ease}
.name{position:absolute;top:6px;font-size:13px;font-weight:700;white-space:nowrap}
.bar{position:absolute;top:4px;height:22px;border-radius:5px;transition:width .35s linear,left .35s linear}
.val{position:absolute;top:6px;font-size:12px;font-weight:700;white-space:nowrap;transition:left .35s linear}
#zero{position:absolute;top:0;bottom:0;width:1px;background:rgba(255,255,255,.35)}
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
    bar.style.background = v >= 0 ? "linear-gradient(90deg,#1f8f84,#2bc2b2)" : "linear-gradient(270deg,#c8423f,#ff6b67)";
    val.textContent = fmt(v); val.style.color = v >= 0 ? "#4dd0c4" : "#ff8a87";
    val.style.left = (v >= 0 ? mid + w + 6 : Math.max(LABEL, mid - w - 6 - val.offsetWidth)) + "px";
    nm.style.left = "0px"; nm.style.width = (LABEL - 8) + "px"; nm.style.textAlign = "right";
  });
  stage.style.height = (order.length * 33 + 4) + "px";
  clock.textContent = D.times[i]; slider.value = i;
  netEl.innerHTML = "Market net <b style='color:" + (net >= 0 ? "#4dd0c4" : "#ff8a87") + "'>" + fmt(net) + "</b>";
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


# ---------------------------------------------------------------- 🫧 bubble pond
_POND = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>__CSS__
#wrap{position:relative}
canvas{display:block;width:100%;height:__H__px;border-radius:14px;
  background:linear-gradient(180deg,rgba(38,166,154,.16) 0%,rgba(30,40,52,.35) 50%,rgba(239,83,80,.16) 100%)}
.edge{position:absolute;left:12px;font-size:12px;font-weight:700;letter-spacing:.5px;pointer-events:none}
</style></head><body><div id="wrap"><canvas id="c"></canvas>
<div class="edge" style="top:8px;color:#4dd0c4">⬆ BEING BOUGHT (money coming in)</div>
<div class="edge" style="bottom:8px;color:#ff8a87">⬇ BEING SOLD (money going out)</div>
<div class="tip" id="tip"></div></div>
<script>
const D = __DATA__, H = __H__;
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const cv = document.getElementById("c"), ctx = cv.getContext("2d"), tip = document.getElementById("tip");
let W = 800; const dpr = window.devicePixelRatio || 1;
function size() { W = cv.clientWidth || 800; cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0); }
size();
const maxT = Math.max(1, ...D.map(d => d.t));
const color = (sc, a) => {
  const x = Math.max(-1, Math.min(1, sc / 100));
  const g = [38, 166, 154], r = [239, 83, 80], n = [120, 132, 145];
  const m = x >= 0 ? g : r, f = Math.abs(x);
  const c = n.map((v, i) => Math.round(v + (m[i] - v) * f));
  return `rgba(${c[0]},${c[1]},${c[2]},${a})`;
};
const B = D.map((d, i) => {
  const rad = 9 + 34 * Math.sqrt(d.t / maxT);
  return {d, r: rad, x: 40 + Math.random() * (W - 80), y: H / 2 + (Math.random() - .5) * 40, vx: 0, vy: 0,
          ph: Math.random() * 6.28};
});
const targetY = b => { const x = Math.max(-1, Math.min(1, b.d.sc / 100)); return H / 2 - x * (H / 2 - b.r - 26); };
let hover = null, t0 = performance.now();
function tick(now) {
  const t = (now - t0) / 1000;
  for (const b of B) {   // float to the depth that matches the score, with a gentle bob
    const ty = targetY(b) + Math.sin(t * 1.3 + b.ph) * 4;
    b.vy += (ty - b.y) * 0.012; b.vx += Math.sin(t * 0.4 + b.ph) * 0.02;
    b.vx *= 0.92; b.vy *= 0.9;
  }
  for (let i = 0; i < B.length; i++) for (let j = i + 1; j < B.length; j++) {   // bubbles push apart
    const a = B[i], c = B[j], dx = c.x - a.x, dy = c.y - a.y, dist = Math.hypot(dx, dy) || 0.01, min = a.r + c.r + 2;
    if (dist < min) { const push = (min - dist) / dist * 0.25; a.vx -= dx * push; a.vy -= dy * push; c.vx += dx * push; c.vy += dy * push; }
  }
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "rgba(255,255,255,.12)"; ctx.setLineDash([4, 6]); ctx.beginPath();
  ctx.moveTo(0, H / 2); ctx.lineTo(W, H / 2); ctx.stroke(); ctx.setLineDash([]);
  for (const b of B) {
    b.x = Math.max(b.r + 2, Math.min(W - b.r - 2, b.x + b.vx)); b.y = Math.max(b.r + 2, Math.min(H - b.r - 2, b.y + b.vy));
    const g = ctx.createRadialGradient(b.x - b.r * .35, b.y - b.r * .4, b.r * .1, b.x, b.y, b.r);
    g.addColorStop(0, "rgba(255,255,255,.55)"); g.addColorStop(.25, color(b.d.sc, .85)); g.addColorStop(1, color(b.d.sc, .35));
    ctx.beginPath(); ctx.arc(b.x, b.y, b.r, 0, 6.283); ctx.fillStyle = g; ctx.fill();
    ctx.lineWidth = b === hover ? 2.5 : 1; ctx.strokeStyle = b === hover ? "#fff" : color(b.d.sc, .9); ctx.stroke();
    if (b.r > 15) {
      ctx.fillStyle = "#fff"; ctx.textAlign = "center"; ctx.font = `700 ${Math.min(13, b.r / 2.6)}px sans-serif`;
      ctx.fillText(b.d.s, b.x, b.y + 4);
    }
  }
  requestAnimationFrame(tick);
}
requestAnimationFrame(tick);
const fmt = v => (v >= 0 ? "+" : "−") + "₹" + Math.abs(v).toLocaleString("en-IN", {maximumFractionDigits: 1}) + " Cr";
cv.addEventListener("mousemove", ev => {
  const r = cv.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
  hover = B.find(b => Math.hypot(b.x - x, b.y - y) < b.r) || null;
  if (!hover) { tip.style.display = "none"; return; }
  const d = hover.d; tip.style.display = "block";
  tip.innerHTML = `<b>${esc(d.s)}</b> · ${esc(d.sec)}<br>Net flow <b style="color:${d.f >= 0 ? "#4dd0c4" : "#ff8a87"}">${fmt(d.f)}</b>` +
    `<br>₹${d.p.toLocaleString("en-IN")} · ${d.c >= 0 ? "+" : ""}${d.c}% · score ${d.sc >= 0 ? "+" : ""}${d.sc}<br>Turnover ₹${d.t} Cr`;
  tip.style.left = Math.min(x + 14, W - 190) + "px"; tip.style.top = (y + 14) + "px";
});
cv.addEventListener("mouseleave", () => { hover = null; tip.style.display = "none"; });
window.addEventListener("resize", size);
</script></body></html>"""


def bubble_pond_html(rows: list[dict], height: int = 460) -> str:
    return (_POND.replace("__CSS__", _BASE_CSS).replace("__H__", str(height))
            .replace("__DATA__", _payload(rows)))


# ---------------------------------------------------------------- 🐋 whale radar
_RADAR = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>__CSS__
#wrap{position:relative;display:flex;gap:14px;align-items:flex-start;flex-wrap:nowrap}
canvas{display:block}
#side{flex:1;min-width:180px;font-size:13px}
#side h4{margin:4px 0 8px;font-size:13px;letter-spacing:.5px;opacity:.85}
.w{display:flex;justify-content:space-between;gap:8px;padding:6px 9px;margin-bottom:5px;border-radius:8px;
  background:rgba(255,255,255,.04);border-left:3px solid #888}
.w b{font-size:13px}.w span{opacity:.75;font-size:12px}
</style></head><body><div id="wrap"><canvas id="c"></canvas><div id="side"></div><div class="tip" id="tip"></div></div>
<script>
const D = __DATA__, S = __SIZE__;
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const cv = document.getElementById("c"), ctx = cv.getContext("2d"), tip = document.getElementById("tip");
const dpr = window.devicePixelRatio || 1, side = document.getElementById("side");
const BW = document.body.clientWidth || 700;
const size = BW >= 420 ? Math.max(220, Math.min(S, BW - 200)) : Math.max(220, Math.min(S, BW - 6));
if (BW < 420) side.style.display = "none";      // small phones: tap the blips instead
window.addEventListener("resize", () => { if (Math.abs((document.body.clientWidth || 0) - BW) > 60) location.reload(); });
cv.style.width = size + "px"; cv.style.height = size + "px"; cv.width = size * dpr; cv.height = size * dpr;
ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
const C = size / 2, R = size / 2 - 26, OPEN = 555, CLOSE = 930;      // 9:15 .. 15:30 in minutes
const ang = m => -Math.PI / 2 + (Math.max(OPEN, Math.min(CLOSE, m)) - OPEN) / (CLOSE - OPEN) * 2 * Math.PI;
const maxV = Math.max(1, ...D.map(d => d.v));
const blips = D.map(d => {
  const a = ang(d.m), rr = R * (0.28 + 0.68 * Math.min(1, Math.log(1 + d.rv) / Math.log(13)));
  return {d, a, x: C + Math.cos(a) * rr, y: C + Math.sin(a) * rr, size: 3 + 11 * Math.sqrt(d.v / maxV),
          col: d.side === "Buy" ? "38,166,154" : d.side === "Sell" ? "239,83,80" : "170,170,170", glow: 0};
});
// side list: the biggest whales
const whales = D.slice().sort((a, b) => b.v - a.v).slice(0, 7);
side.innerHTML = "<h4>🐋 BIGGEST ORDERS THIS SESSION</h4>" + (whales.length ? whales.map(d =>
  `<div class="w" style="border-left-color:${d.side === "Buy" ? "#26a69a" : d.side === "Sell" ? "#ef5350" : "#888"}">` +
  `<div><b>${esc(d.s)}</b> <span>${d.side === "Buy" ? "buy" : d.side === "Sell" ? "sell" : "flat"} · ${d.hm}</span></div>` +
  `<div><b>₹${d.v.toLocaleString("en-IN", {maximumFractionDigits: 1})} Cr</b> <span>${d.rv}x</span></div></div>`).join("")
  : "<div style='opacity:.7'>No big orders yet.</div>");
let sweep = -Math.PI / 2, last = performance.now(), hover = null;
const labels = [[555, "9:15"], [600, "10:00"], [660, "11:00"], [720, "12:00"], [780, "13:00"], [840, "14:00"], [900, "15:00"]];
function frame(now) {
  const dt = Math.min(60, now - last) / 1000; last = now;
  const prev = sweep; sweep += dt * (2 * Math.PI / 5);           // one turn every 5 seconds
  ctx.clearRect(0, 0, size, size);
  const bg = ctx.createRadialGradient(C, C, 0, C, C, R);
  bg.addColorStop(0, "rgba(20,60,55,.55)"); bg.addColorStop(1, "rgba(10,20,25,.75)");
  ctx.fillStyle = bg; ctx.beginPath(); ctx.arc(C, C, R, 0, 6.283); ctx.fill();
  ctx.strokeStyle = "rgba(77,208,196,.22)"; ctx.lineWidth = 1;
  [0.25, 0.5, 0.75, 1].forEach(f => { ctx.beginPath(); ctx.arc(C, C, R * f, 0, 6.283); ctx.stroke(); });
  ctx.beginPath(); ctx.moveTo(C - R, C); ctx.lineTo(C + R, C); ctx.moveTo(C, C - R); ctx.lineTo(C, C + R); ctx.stroke();
  ctx.fillStyle = "rgba(232,234,237,.7)"; ctx.font = "11px sans-serif"; ctx.textAlign = "center";
  labels.forEach(([m, t]) => { const a = ang(m); ctx.fillText(t, C + Math.cos(a) * (R + 14), C + Math.sin(a) * (R + 14) + 4); });
  // sweep beam
  for (let k = 0; k < 24; k++) {
    const a1 = sweep - k * 0.035, a0 = a1 - 0.035;
    ctx.fillStyle = `rgba(77,208,196,${0.22 * (1 - k / 24)})`;
    ctx.beginPath(); ctx.moveTo(C, C); ctx.arc(C, C, R, a0, a1); ctx.closePath(); ctx.fill();
  }
  ctx.strokeStyle = "rgba(167,243,234,.9)"; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(C, C);
  ctx.lineTo(C + Math.cos(sweep) * R, C + Math.sin(sweep) * R); ctx.stroke();
  const norm = a => ((a % 6.283) + 6.283) % 6.283;
  for (const b of blips) {
    const p = norm(prev), s = norm(sweep), a = norm(b.a);
    if ((p <= s && a > p && a <= s) || (p > s && (a > p || a <= s))) b.glow = 1;      // the beam just passed
    b.glow = Math.max(0.18, b.glow - dt * 0.35);
    const g = ctx.createRadialGradient(b.x, b.y, 0, b.x, b.y, b.size * 2.4);
    g.addColorStop(0, `rgba(${b.col},${0.9 * b.glow + 0.1})`); g.addColorStop(1, `rgba(${b.col},0)`);
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(b.x, b.y, b.size * 2.4, 0, 6.283); ctx.fill();
    ctx.fillStyle = `rgba(${b.col},${0.55 + 0.45 * b.glow})`; ctx.beginPath(); ctx.arc(b.x, b.y, b.size * 0.55, 0, 6.283); ctx.fill();
    if (b === hover) { ctx.strokeStyle = "#fff"; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(b.x, b.y, b.size * 0.9, 0, 6.283); ctx.stroke(); }
  }
  ctx.fillStyle = "rgba(232,234,237,.55)"; ctx.font = "10px sans-serif";
  ctx.fillText("centre = normal size · edge = very unusual size", C, size - 4);
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
cv.addEventListener("mousemove", ev => {
  const r = cv.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
  hover = blips.find(b => Math.hypot(b.x - x, b.y - y) < Math.max(7, b.size)) || null;
  if (!hover) { tip.style.display = "none"; return; }
  const d = hover.d; tip.style.display = "block";
  tip.innerHTML = `🐋 <b>${esc(d.s)}</b> · ${d.side} at ${d.hm}<br>₹${d.v.toLocaleString("en-IN")} Cr · ${d.rv}x normal volume<br>Price ₹${d.p.toLocaleString("en-IN")}`;
  tip.style.left = (x + 14) + "px"; tip.style.top = (y + 14) + "px";
});
cv.addEventListener("mouseleave", () => { hover = null; tip.style.display = "none"; });
</script></body></html>"""


def whale_radar_html(rows: list[dict], size: int = 440) -> str:
    return (_RADAR.replace("__CSS__", _BASE_CSS).replace("__SIZE__", str(size))
            .replace("__DATA__", _payload(rows)))


# ---------------------------------------------------------------- 📟 ticker tape
_TICKER = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>__CSS__
.tape{overflow:hidden;white-space:nowrap;border-radius:10px;border:1px solid rgba(255,255,255,.1);
  background:linear-gradient(90deg,rgba(10,14,18,.9),rgba(22,28,34,.9));height:38px;position:relative}
.tape:before,.tape:after{content:"";position:absolute;top:0;bottom:0;width:40px;z-index:2}
.tape:before{left:0;background:linear-gradient(90deg,rgba(14,17,22,1),rgba(14,17,22,0))}
.tape:after{right:0;background:linear-gradient(270deg,rgba(14,17,22,1),rgba(14,17,22,0))}
.move{display:inline-block;padding-left:100%;animation:scroll __SEC__s linear infinite}
.tape:hover .move{animation-play-state:paused}
.it{display:inline-block;margin-right:34px;font-size:14px;line-height:38px}
.b{color:#4dd0c4}.s{color:#ff8a87}.n{color:#cfd3d8}
@keyframes scroll{from{transform:translateX(0)}to{transform:translateX(-100%)}}
</style></head><body><div class="tape"><div class="move" id="m"></div></div>
<script>
const D = __DATA__, m = document.getElementById("m");
const make = () => D.map(x => { const s = document.createElement("span"); s.className = "it " + x.k; s.textContent = x.t; return s; });
if (!D.length) { const s = document.createElement("span"); s.className = "it n"; s.textContent = "Waiting for signals and big orders…"; m.appendChild(s); }
make().forEach(s => m.appendChild(s));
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


def ticker_html(items: list[dict]) -> str:
    seconds = max(25, min(160, 5 * len(items)))       # roughly constant reading speed
    return (_TICKER.replace("__CSS__", _BASE_CSS).replace("__SEC__", str(seconds))
            .replace("__DATA__", _payload(items)))
