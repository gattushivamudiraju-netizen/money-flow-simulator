"""Animated 'money river': money leaves the sold sectors/stocks (left), passes through the market
(centre) and flows into the bought ones (right).

Stream width = rupees moved so far today. Drop speed = how fast money moved along a stream in the last
30 minutes: a stream still receiving money flows fast, one that has stopped trickles.

  live market   the river flows with today's numbers
  market closed a still picture of the last session, with a "Replay the day" button that plays the
                session from the open to the close, moment by moment
Self-contained HTML + SVG + JavaScript, no outside libraries.
"""
from __future__ import annotations

import json

import pandas as pd

CRORE = 1e7


def river_items(df, label_col: str, value_col: str = "net_flow_cr", top: int = 8, recent: dict | None = None):
    """Split a table into (outflows, inflows): lists of [label, crores > 0, recent crores].

    recent maps a label to its net flow over the last ~30 minutes; it is stored signed in the stream's
    own direction (positive = money still moving the same way as today's total).
    """
    recent = recent or {}
    outs = df[df[value_col] < 0].nsmallest(top, value_col)
    ins = df[df[value_col] > 0].nlargest(top, value_col)
    return ([[str(r[label_col]), round(-float(r[value_col]), 2), round(-float(recent.get(r[label_col], 0.0)), 2)]
             for _, r in outs.iterrows()],
            [[str(r[label_col]), round(float(r[value_col]), 2), round(float(recent.get(r[label_col], 0.0)), 2)]
             for _, r in ins.iterrows()])


def river_frames(indicators: dict[str, pd.DataFrame], label_of=None, top: int = 8, day=None,
                 window_min: int = 30) -> list[dict]:
    """The river at every bar of one session (default: the latest), for the replay.

    label_of maps a symbol to its group (e.g. its sector); None keeps one stream per stock.
    Each frame: {"t": "HH:MM", "outs": [...], "ins": [...], "net": crores} like river_items.
    """
    label_of = label_of or (lambda s: s)
    if day is None:
        days = [i.index[-1].date() for i in indicators.values() if i is not None and len(i)]
        if not days:
            return []
        day = max(days)
    flows: dict[str, pd.Series] = {}
    for sym, ind in indicators.items():
        if ind is None or not len(ind) or "money_flow" not in ind:
            continue
        sess = ind[[t.date() == day for t in ind.index]]
        if sess.empty:
            continue
        lab = label_of(sym)
        f = sess["money_flow"] / CRORE
        flows[lab] = f if lab not in flows else flows[lab].add(f, fill_value=0.0)
    if not flows:
        return []
    per_bar = pd.DataFrame(flows).sort_index().fillna(0.0)
    cum = per_bar.cumsum()
    frames = []
    for ts in cum.index:
        recent = per_bar[(per_bar.index > ts - pd.Timedelta(minutes=window_min)) & (per_bar.index <= ts)].sum()
        row = pd.DataFrame({"label": cum.columns, "v": cum.loc[ts].values})
        outs, ins = river_items(row, "label", "v", top=top, recent=recent.to_dict())
        frames.append({"t": ts.strftime("%H:%M"), "outs": outs, "ins": ins, "net": round(float(cum.loc[ts].sum()), 2)})
    return frames


_PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html,body{margin:0;background:transparent;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",Inter,"Segoe UI",Roboto,sans-serif;color:#f5f5f7;overflow:hidden}
svg{width:100%;height:__H__px;display:block;overflow:visible}
.lbl{font-size:13px;fill:#f5f5f7} .amt{font-size:12px;font-weight:700}
.cl{font-size:14px;font-weight:800;fill:#fff} .cs{font-size:12px;fill:#d1d1d6}
.hd{font-size:12px;font-weight:700;letter-spacing:.6px}
.tip{position:absolute;pointer-events:none;background:rgba(28,28,30,.96);border:1px solid rgba(255,255,255,.15);
  padding:6px 9px;border-radius:8px;font-size:12px;display:none;white-space:nowrap}
#bar{display:none;align-items:center;gap:10px;padding:2px 4px 6px}
#bar button,#bar select{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.2);color:#f5f5f7;
  border-radius:8px;padding:5px 12px;font-size:13px;cursor:pointer}
#bar button:hover{background:rgba(255,255,255,.16)}
#clock{font-size:20px;font-weight:800;min-width:56px}
#slider{flex:1;accent-color:#30d158}
</style></head><body>
<div id="bar"><button id="play">▶ Replay the day</button><div id="clock"></div>
<input id="slider" type="range" min="0" value="0">
<select id="speed"><option value="650">1x</option><option value="320" selected>2x</option><option value="140">4x</option></select></div>
<div id="wrap" style="position:relative">
<svg id="r" viewBox="0 0 1000 __H__">
<defs>
 <linearGradient id="gOut" x1="0" x2="1"><stop offset="0" stop-color="#ff453a" stop-opacity=".55"/>
   <stop offset="1" stop-color="#ff453a" stop-opacity=".18"/></linearGradient>
 <linearGradient id="gIn" x1="0" x2="1"><stop offset="0" stop-color="#30d158" stop-opacity=".18"/>
   <stop offset="1" stop-color="#30d158" stop-opacity=".6"/></linearGradient>
 <filter id="glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="1.6" result="b"/>
   <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
 <radialGradient id="gCore"><stop offset="0" stop-color="#0a84ff" stop-opacity=".55"/>
   <stop offset="1" stop-color="#0a84ff" stop-opacity="0"/></radialGradient>
</defs>
<g id="streams"></g><g id="drops" filter="url(#glow)"></g><g id="nodes"></g>
</svg><div class="tip" id="tip"></div></div>
<script>
const D = __DATA__;
const H = __H__, PAD = 34, GAP = 8, NODE = 10, MINSLOT = 28;
let W, XL, XR, XC;
function geom() {                                  // fit the drawing to the current width
  W = Math.max(320, Math.round(document.body.clientWidth || 1000));
  XL = Math.round(Math.min(210, Math.max(96, W * 0.2))); XR = W - XL; XC = W / 2;
}
geom();
const NS = "http://www.w3.org/2000/svg";
const svg = document.getElementById("r"), gS = document.getElementById("streams"),
      gD = document.getElementById("drops"), gN = document.getElementById("nodes"), tip = document.getElementById("tip");
const el = (t, a, p) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]);
  p.appendChild(e); return e; };
const esc = s => String(s).replace(/[&<>]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;"}[c]));
const fmt = v => "₹" + v.toLocaleString("en-IN", {maximumFractionDigits: 1}) + " Cr";
const sum = a => a.reduce((s, x) => s + x[1], 0);

let streams = [], drops = [], moving = false, mode = D.live ? "live" : "still", scale = null;
const keep = {};                                   // drop positions kept between replay frames

function place(d) {
  const pt = d.s.p.getPointAtLength(d.t * d.s.len);
  d.c.setAttribute("cx", pt.x); d.c.setAttribute("cy", pt.y + d.off * (0.35 + 0.65 * Math.sin(Math.PI * d.t)));
  d.c.setAttribute("opacity", (0.25 + 0.7 * Math.min(1, d.t * 6, (1 - d.t) * 6)).toFixed(2));
}

let curF = null, curLabel = "";
function draw(F, label) {
  curF = F; curLabel = label;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  gS.innerHTML = ""; gD.innerHTML = ""; gN.innerHTML = ""; streams = []; drops = [];
  const avail = H - 2 * PAD, sO = sum(F.outs), sI = sum(F.ins);
  const fits = (items, kk) => items.reduce((t, x) => t + Math.max(x[1] * kk, MINSLOT), 0)
    + GAP * Math.max(0, items.length - 1) <= avail;
  let k = Math.min(F.outs.length ? (avail - GAP * (F.outs.length - 1)) / (sO || 1) : 1e9,
                   F.ins.length ? (avail - GAP * (F.ins.length - 1)) / (sI || 1) : 1e9);
  if (scale && mode === "replay") k = Math.min(k, scale);     // replay: one scale, so streams really grow
  for (let i = 0; i < 60 && !(fits(F.outs, k) && fits(F.ins, k)); i++) k *= 0.93;
  const side = (items, left) => {
    const total = items.reduce((s, x) => s + Math.max(x[1] * k, MINSLOT), 0) + GAP * Math.max(0, items.length - 1);
    let y = (H - total) / 2, cy = (H - items.reduce((s, x) => s + x[1] * k, 0)) / 2;
    items.forEach(([name, v, rec]) => {
      const h = Math.max(2, v * k), slot = Math.max(h, MINSLOT), ym = y + slot / 2, cym = cy + h / 2;
      const x1 = left ? XL + NODE : XC + 14, x2 = left ? XC - 14 : XR, y1 = left ? ym : cym, y2 = left ? cym : ym;
      const p = el("path", {d: `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`, fill: "none",
        stroke: left ? "url(#gOut)" : "url(#gIn)", "stroke-width": h}, gS);
      p.addEventListener("mousemove", ev => {
        tip.style.display = "block";
        tip.innerHTML = (left ? "⬇ Out of <b>" : "⬆ Into <b>") + esc(name) + "</b> " +
          (mode === "replay" ? "by " + esc(label) : "today") + ": " + fmt(v) +
          (mode !== "still" ? "<br>last 30 min: " + (rec >= 0 ? "still " + (left ? "leaving " : "arriving ") + fmt(rec)
            : "turned around " + fmt(Math.abs(rec))) : "");
        const r = svg.getBoundingClientRect();
        tip.style.left = (ev.clientX - r.left + 12) + "px"; tip.style.top = (ev.clientY - r.top + 40) + "px";
      });
      p.addEventListener("mouseleave", () => tip.style.display = "none");
      el("rect", {x: left ? XL : XR, y: ym - h / 2, width: NODE, height: h, rx: 2, fill: left ? "#ff453a" : "#30d158"}, gN);
      const tx = left ? XL - 10 : XR + NODE + 10, anchor = left ? "end" : "start";
      el("text", {x: tx, y: ym - 1, "text-anchor": anchor, class: "lbl"}, gN).textContent = name;
      el("text", {x: tx, y: ym + 14, "text-anchor": anchor, class: "amt", fill: left ? "#ff6961" : "#4be07a"}, gN)
        .textContent = (left ? "−" : "+") + fmt(v);
      streams.push({p, len: p.getTotalLength(), h, v, left, r: rec, name});
      y += slot + GAP; cy += h;
    });
  };
  side(F.outs, true); side(F.ins, false);
  const coreH = Math.max(sO, sI) * k + 30;
  el("ellipse", {cx: XC, cy: H / 2, rx: 70, ry: Math.max(60, coreH / 2 + 10), fill: "url(#gCore)"}, gN);
  el("rect", {x: XC - 14, y: H / 2 - coreH / 2, width: 28, height: coreH, rx: 14, fill: "#1c1c1e",
    stroke: "#0a84ff", "stroke-width": 1.5}, gN);
  el("text", {x: XC, y: 18, "text-anchor": "middle", class: "cl"}, gN).textContent = "MARKET";
  el("text", {x: XC, y: H - 8, "text-anchor": "middle", class: "cs"}, gN).textContent = "Net " +
    (F.net >= 0 ? "+" : "−") + fmt(Math.abs(F.net)) + (F.net >= 0 ? " flowing in" : " flowing out") +
    (label ? " by " + label : "");
  el("text", {x: 6, y: 18, class: "hd", fill: "#ff6961"}, gN).textContent = W < 560 ? "⬇ LEAVING" : "⬇ MONEY LEAVING";
  el("text", {x: W - 6, y: 18, "text-anchor": "end", class: "hd", fill: "#4be07a"}, gN).textContent =
    W < 560 ? "ARRIVING ⬆" : "MONEY ARRIVING ⬆";
  if (mode === "still") el("text", {x: XC, y: 36, "text-anchor": "middle", class: "cs"}, gN).textContent =
    D.note || "⏸ Market closed · flows live 9:15–15:30";
  if (!F.outs.length && !F.ins.length)
    el("text", {x: XC, y: H / 2, "text-anchor": "middle", class: "cs"}, gN).textContent = "No money flow yet";

  const maxR = Math.max(0.01, ...streams.map(s => Math.max(0, s.r || 0)));
  streams.forEach(s => {
    const n = Math.max(3, Math.min(26, Math.round(s.h / 3.2)));
    const speed = 0.0004 + 0.0058 * Math.sqrt(Math.max(0, s.r || 0) / maxR);   // the last 30 minutes set the pace
    for (let i = 0; i < n; i++) {
      const key = (s.left ? "o:" : "i:") + s.name + ":" + i;
      const c = el("circle", {r: 1.4 + Math.random() * Math.min(2.6, s.h / 10), fill: s.left ? "#ffaaa4" : "#a8f0bb"}, gD);
      const d = {s, c, key, t: keep[key] !== undefined ? keep[key] : 0.06 + Math.random() * 0.88,
                 off: (Math.random() - .5) * s.h * .8, speed: speed * (.75 + Math.random() * .5)};
      drops.push(d); place(d);
      if (mode === "still") c.setAttribute("opacity", "0.55");
    }
  });
}

let last = performance.now();
function tick(now) {
  const dt = Math.min(50, now - last) / 16.67; last = now;
  for (const d of drops) {
    d.t += d.speed * dt; if (d.t > 1) { d.t -= 1; d.off = (Math.random() - .5) * d.s.h * .8; }
    place(d); keep[d.key] = d.t;
  }
  if (moving) requestAnimationFrame(tick);
}
function startMoving() { if (!moving) { moving = true; last = performance.now(); requestAnimationFrame(tick); } }

// ---- replay of the session (market closed only)
const bar = document.getElementById("bar"), playBtn = document.getElementById("play"),
      clock = document.getElementById("clock"), slider = document.getElementById("slider"),
      speedSel = document.getElementById("speed");
const FR = D.frames || [];
let fi = FR.length - 1, timer = null;
if (!D.live && FR.length > 1) {
  bar.style.display = "flex"; slider.max = FR.length - 1; slider.value = FR.length - 1;
  clock.textContent = FR[FR.length - 1].t;
  let big = 1;
  FR.forEach(f => { big = Math.max(big, sum(f.outs), sum(f.ins)); });
  const nmax = Math.max(1, ...FR.map(f => Math.max(f.outs.length, f.ins.length)));
  scale = (H - 2 * PAD - GAP * (nmax - 1)) / big;
}
function showFrame(i) { fi = i; slider.value = i; clock.textContent = FR[i].t; draw(FR[i], FR[i].t); }
function step() {
  if (fi < FR.length - 1) { showFrame(fi + 1); timer = setTimeout(step, +speedSel.value); }
  else { timer = null; playBtn.textContent = "↺ Replay the day"; }
}
playBtn.onclick = () => {
  if (timer) { clearTimeout(timer); timer = null; playBtn.textContent = "▶ Play"; return; }
  mode = "replay"; startMoving();
  if (fi >= FR.length - 1) fi = -1;
  playBtn.textContent = "⏸ Pause"; step();
};
slider.oninput = () => {
  if (timer) { clearTimeout(timer); timer = null; }
  mode = "replay"; startMoving(); playBtn.textContent = "▶ Play"; showFrame(+slider.value);
};

draw({outs: D.outs, ins: D.ins, net: D.net}, "");
if (D.live) startMoving();
window.addEventListener("message", ev => {        // new numbers from the dashboard: redraw in place
  const u = ev.data && ev.data.mfs;
  if (!u || !Array.isArray(u.outs) || !Array.isArray(u.ins)) return;
  D.outs = u.outs; D.ins = u.ins; D.net = u.net;
  if (mode !== "replay") draw({outs: D.outs, ins: D.ins, net: D.net}, "");
});
let rz = null;                                     // resize: redraw in place, never reload the page
window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => {
  const w = Math.max(320, Math.round(document.body.clientWidth || 1000));
  if (Math.abs(w - W) > 40 && curF) { geom(); draw(curF, curLabel); }
}, 200); });
</script></body></html>"""


def river_payload(outs: list, ins: list, net_cr: float) -> dict:
    """The numbers the live river redraws from (sent to an already open river without reloading it)."""
    return {"outs": outs, "ins": ins, "net": round(float(net_cr), 2)}


def money_river_html(outs: list, ins: list, net_cr: float, height: int = 460, live: bool = True,
                     paused_note: str = "", frames: list[dict] | None = None) -> str:
    """frames (from river_frames) add a 'Replay the day' control when the market is closed."""
    data = json.dumps({"outs": outs, "ins": ins, "net": round(float(net_cr), 2), "live": bool(live),
                       "note": paused_note, "frames": [] if live else (frames or [])}).replace("</", "<\\/")
    return _PAGE.replace("__H__", str(height)).replace("__DATA__", data)
