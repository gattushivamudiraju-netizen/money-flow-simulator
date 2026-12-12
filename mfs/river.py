"""Animated 'money river': money leaves the sold sectors/stocks (left), passes through the market
(centre) and flows into the bought ones (right).

Stream width = rupees moved today. While the market is live, drops flow along each stream at a speed
set by the last 30 minutes: a stream still receiving money flows fast, one that has stopped trickles.
When the market is closed the river is a still picture of the last session.
Self-contained HTML + SVG + JavaScript, no outside libraries."""
from __future__ import annotations

import json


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


def money_river_html(outs: list, ins: list, net_cr: float, height: int = 460, live: bool = True,
                     paused_note: str = "") -> str:
    data = json.dumps({"outs": outs, "ins": ins, "net": round(float(net_cr), 2), "live": bool(live),
                       "note": paused_note}).replace("</", "<\\/")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;background:transparent;font-family:"Source Sans Pro",system-ui,sans-serif;color:#e8eaed}}
svg{{width:100%;height:{height}px;display:block;overflow:visible}}
.lbl{{font-size:13px;fill:#e8eaed}} .amt{{font-size:12px;font-weight:700}}
.cl{{font-size:14px;font-weight:800;fill:#fff}} .cs{{font-size:12px;fill:#cfd3d8}}
.hd{{font-size:12px;font-weight:700;letter-spacing:.6px}}
.tip{{position:absolute;pointer-events:none;background:rgba(20,22,26,.95);border:1px solid rgba(255,255,255,.15);
  padding:6px 9px;border-radius:8px;font-size:12px;display:none;white-space:nowrap}}
</style></head><body><div id="wrap" style="position:relative">
<svg id="r" viewBox="0 0 1000 {height}">
<defs>
 <linearGradient id="gOut" x1="0" x2="1"><stop offset="0" stop-color="#ef5350" stop-opacity=".55"/>
   <stop offset="1" stop-color="#ef5350" stop-opacity=".18"/></linearGradient>
 <linearGradient id="gIn" x1="0" x2="1"><stop offset="0" stop-color="#26a69a" stop-opacity=".18"/>
   <stop offset="1" stop-color="#26a69a" stop-opacity=".6"/></linearGradient>
 <filter id="glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="1.6" result="b"/>
   <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
 <radialGradient id="gCore"><stop offset="0" stop-color="#42a5f5" stop-opacity=".55"/>
   <stop offset="1" stop-color="#42a5f5" stop-opacity="0"/></radialGradient>
</defs>
<g id="streams"></g><g id="drops" filter="url(#glow)"></g><g id="nodes"></g>
</svg><div class="tip" id="tip"></div></div>
<script>
const D = {data};
const W = Math.max(320, Math.round(document.body.clientWidth || 1000)), H = {height}, PAD = 34, GAP = 8;
const XL = Math.round(Math.min(210, Math.max(96, W * 0.2))), XR = W - XL, XC = W / 2, NODE = 10, MINSLOT = 28;
document.getElementById("r").setAttribute("viewBox", `0 0 ${{W}} ${{H}}`);
const NS = "http://www.w3.org/2000/svg";
const el = (t, a, p) => {{ const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]);
  (p || svg).appendChild(e); return e; }};
const svg = document.getElementById("r"), gS = document.getElementById("streams"),
      gD = document.getElementById("drops"), gN = document.getElementById("nodes"), tip = document.getElementById("tip");
const fmt = v => "₹" + v.toLocaleString("en-IN", {{maximumFractionDigits: 1}}) + " Cr";
const sum = a => a.reduce((s, x) => s + x[1], 0);
const sO = sum(D.outs), sI = sum(D.ins), avail = H - 2 * PAD;
// scale so every stream (with room for its label) fits the height
const fits = (items, kk) => items.reduce((t, x) => t + Math.max(x[1] * kk, MINSLOT), 0) + GAP * Math.max(0, items.length - 1) <= avail;
let k = Math.min(D.outs.length ? (avail - GAP * (D.outs.length - 1)) / (sO || 1) : 1e9,
                 D.ins.length ? (avail - GAP * (D.ins.length - 1)) / (sI || 1) : 1e9);
for (let i = 0; i < 60 && !(fits(D.outs, k) && fits(D.ins, k)); i++) k *= 0.93;
const maxV = Math.max(1, ...D.outs.map(x => x[1]), ...D.ins.map(x => x[1]));
const streams = [];

function side(items, left) {{
  const total = items.reduce((s, x) => s + Math.max(x[1] * k, MINSLOT), 0) + GAP * Math.max(0, items.length - 1);
  let y = (H - total) / 2;
  const cTot = items.reduce((s, x) => s + x[1] * k, 0);
  let cy = (H - cTot) / 2;
  items.forEach(([name, v, rec]) => {{
    const h = Math.max(2, v * k), slot = Math.max(h, MINSLOT), ym = y + slot / 2, cym = cy + h / 2;
    const xn = left ? XL : XR, x1 = left ? XL + NODE : XC + 14, x2 = left ? XC - 14 : XR;
    const y1 = left ? ym : cym, y2 = left ? cym : ym;
    const d = `M${{x1}},${{y1}} C${{(x1 + x2) / 2}},${{y1}} ${{(x1 + x2) / 2}},${{y2}} ${{x2}},${{y2}}`;
    const p = el("path", {{d, fill: "none", stroke: left ? "url(#gOut)" : "url(#gIn)", "stroke-width": h,
      "stroke-linecap": "butt"}}, gS);
    p.addEventListener("mousemove", ev => {{ tip.style.display = "block";
      const nm = String(name).replace(/[&<>]/g, c => ({{"&": "&amp;", "<": "&lt;", ">": "&gt;"}}[c]));
      tip.innerHTML = (left ? "⬇ Out of <b>" : "⬆ Into <b>") + nm + "</b> today: " + fmt(v) +
        (D.live ? "<br>last 30 min: " + (rec >= 0 ? "still " + (left ? "leaving " : "arriving ") + fmt(rec)
                                                 : "turned around " + fmt(Math.abs(rec))) : "");
      const r = svg.getBoundingClientRect(); tip.style.left = (ev.clientX - r.left + 12) + "px";
      tip.style.top = (ev.clientY - r.top + 12) + "px"; }});
    p.addEventListener("mouseleave", () => tip.style.display = "none");
    el("rect", {{x: xn, y: ym - h / 2, width: NODE, height: h, rx: 2, fill: left ? "#ef5350" : "#26a69a"}}, gN);
    const tx = left ? XL - 10 : XR + NODE + 10, anchor = left ? "end" : "start";
    const t = el("text", {{x: tx, y: ym - 1, "text-anchor": anchor, class: "lbl"}}, gN); t.textContent = name;
    const a = el("text", {{x: tx, y: ym + 14, "text-anchor": anchor, class: "amt",
      fill: left ? "#ff8a87" : "#4dd0c4"}}, gN); a.textContent = (left ? "−" : "+") + fmt(v);
    streams.push({{p, len: p.getTotalLength(), h, v, left, r: rec}});
    y += slot + GAP; cy += h;
  }});
}}
side(D.outs, true); side(D.ins, false);

// centre: the market
const coreH = Math.max(sO, sI) * k + 30;
el("ellipse", {{cx: XC, cy: H / 2, rx: 70, ry: Math.max(60, coreH / 2 + 10), fill: "url(#gCore)"}}, gN);
el("rect", {{x: XC - 14, y: H / 2 - coreH / 2, width: 28, height: coreH, rx: 14, fill: "#1e2a38",
  stroke: "#42a5f5", "stroke-width": 1.5}}, gN);
const c1 = el("text", {{x: XC, y: 18, "text-anchor": "middle", class: "cl"}}, gN); c1.textContent = "MARKET";
const c2 = el("text", {{x: XC, y: H - 8, "text-anchor": "middle", class: "cs"}}, gN);
c2.textContent = "Net " + (D.net >= 0 ? "+" : "−") + fmt(Math.abs(D.net)) + (D.net >= 0 ? " flowing in" : " flowing out");
const h1 = el("text", {{x: 6, y: 18, class: "hd", fill: "#ff8a87"}}, gN); h1.textContent = W < 560 ? "⬇ LEAVING" : "⬇ MONEY LEAVING";
const h2 = el("text", {{x: W - 6, y: 18, "text-anchor": "end", class: "hd", fill: "#4dd0c4"}}, gN);
h2.textContent = W < 560 ? "ARRIVING ⬆" : "MONEY ARRIVING ⬆";
if (!D.outs.length && !D.ins.length) {{
  const t = el("text", {{x: XC, y: H / 2, "text-anchor": "middle", class: "cs"}}, gN); t.textContent = "No money flow yet";
}}

// drops: more and faster for bigger streams
const drops = [];
const maxR = Math.max(0.01, ...streams.map(s => Math.max(0, s.r || 0)));
streams.forEach(s => {{
  const n = Math.max(3, Math.min(26, Math.round(s.h / 3.2)));
  // live: speed = how fast money moved along this stream in the last 30 minutes
  const now = Math.max(0, s.r || 0) / maxR;
  const speed = 0.0004 + 0.0058 * Math.sqrt(now);
  for (let i = 0; i < n; i++) {{
    const r = 1.4 + Math.random() * Math.min(2.6, s.h / 10);
    const c = el("circle", {{r, fill: s.left ? "#ffb3b1" : "#a7f3ea", opacity: .9}}, gD);
    drops.push({{s, c, t: Math.random(), off: (Math.random() - .5) * s.h * .8, speed: speed * (.75 + Math.random() * .5)}});
  }}
}});
let last = performance.now();
function place(d) {{
  const pt = d.s.p.getPointAtLength(d.t * d.s.len);
  d.c.setAttribute("cx", pt.x); d.c.setAttribute("cy", pt.y + d.off * (0.35 + 0.65 * Math.sin(Math.PI * d.t)));
}}
if (!D.live) {{                      // market closed: a still picture of the last session
  drops.forEach(d => {{ d.t = 0.06 + Math.random() * 0.88; place(d); d.c.setAttribute("opacity", "0.55"); }});
  const pn = el("text", {{x: XC, y: 36, "text-anchor": "middle", class: "cs"}}, gN);
  pn.textContent = D.note || "⏸ Market closed · flows live 9:15–15:30";
}}
function tick(now) {{
  const dt = Math.min(50, now - last) / 16.67; last = now;
  for (const d of drops) {{
    d.t += d.speed * dt; if (d.t > 1) {{ d.t -= 1; d.off = (Math.random() - .5) * d.s.h * .8; }}
    const pt = d.s.p.getPointAtLength(d.t * d.s.len);
    const fade = Math.min(1, d.t * 6, (1 - d.t) * 6);
    d.c.setAttribute("cx", pt.x); d.c.setAttribute("cy", pt.y + d.off * (0.35 + 0.65 * Math.sin(Math.PI * d.t)));
    d.c.setAttribute("opacity", (0.25 + 0.7 * fade).toFixed(2));
  }}
  requestAnimationFrame(tick);
}}
if (D.live) requestAnimationFrame(tick);
let w0 = W; window.addEventListener("resize", () => {{ if (Math.abs(document.body.clientWidth - w0) > 60) location.reload(); }});
</script></body></html>"""
