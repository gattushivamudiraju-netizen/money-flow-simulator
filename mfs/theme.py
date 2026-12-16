"""Apple-style look for the dashboard: one stylesheet, a Plotly chart template and a phone check.

Colours are Apple's dark-mode system colours (Human Interface Guidelines). The stylesheet only changes how
things look; no number, signal or rule depends on anything here.
"""
from __future__ import annotations

import plotly.graph_objects as go
import plotly.io as pio

GREEN, RED, BLUE, YELLOW, ORANGE = "#30d158", "#ff453a", "#0a84ff", "#ffd60a", "#ff9f0a"
LABEL, LABEL2, LABEL3 = "#f5f5f7", "rgba(235,235,245,.6)", "rgba(235,235,245,.3)"
BG, CARD, CARD2, SEP = "#000000", "#1c1c1e", "#2c2c2e", "rgba(84,84,88,.55)"
FONT = ('-apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", "Helvetica Neue", Inter, '
        '"Segoe UI", Roboto, sans-serif')

APP_CSS = """<style>
:root{--ap-card:#1c1c1e;--ap-card2:#2c2c2e;--ap-sep:rgba(84,84,88,.55);--ap-blue:#0a84ff;
  --ap-green:#30d158;--ap-red:#ff453a;--ap-label2:rgba(235,235,245,.6)}
/* fonts come from the theme in .streamlit/config.toml; never restyle every element here, or the icon font
   (arrows, menu) would turn into words */
html,body{font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",Inter,"Segoe UI",Roboto,sans-serif}
html{-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;-webkit-text-size-adjust:100%}
/* keep the screen still while it refreshes: no dimming, no "running" badge */
[data-stale="true"],[data-stale="true"] *{opacity:1 !important;transition:none !important}
[data-testid="stStatusWidget"],[data-testid="stDecoration"]{display:none !important}
/* frosted header bar, like iOS */
[data-testid="stHeader"]{background:rgba(0,0,0,.62) !important;backdrop-filter:saturate(180%) blur(20px);
  -webkit-backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid rgba(84,84,88,.35)}
.block-container,[data-testid="stMainBlockContainer"]{padding-top:3.4rem;padding-bottom:3rem;max-width:1500px}
h1{font-weight:700 !important;letter-spacing:-.022em !important}
h2,h3{font-weight:650 !important;letter-spacing:-.016em !important}
h4,h5{font-weight:600 !important;letter-spacing:-.01em !important}
[data-testid="stCaptionContainer"],.stCaption{color:rgba(235,235,245,.6) !important}
/* sidebar: translucent panel */
[data-testid="stSidebar"]>div:first-child{background:rgba(18,18,20,.92);backdrop-filter:blur(24px);
  -webkit-backdrop-filter:blur(24px)}
[data-testid="stSidebar"] h1{font-size:1.25rem !important}
/* cards: metrics, expanders, alerts, tables, charts */
[data-testid="stMetric"]{background:#1c1c1e;border-radius:16px;padding:14px 16px;border:1px solid rgba(84,84,88,.35)}
[data-testid="stMetricLabel"]{color:rgba(235,235,245,.6) !important}
[data-testid="stMetricValue"]{font-weight:700;letter-spacing:-.02em}
[data-testid="stExpander"] details{border-radius:14px !important;border:1px solid rgba(84,84,88,.35) !important;
  background:#1c1c1e}
[data-testid="stAlert"]{border-radius:14px !important}
[data-testid="stDataFrame"],[data-testid="stTable"]{border-radius:14px;overflow:hidden}
[data-testid="stPlotlyChart"]{background:#0d0d0f;border-radius:18px;padding:6px 4px;
  border:1px solid rgba(84,84,88,.3)}
[data-testid="stIFrame"],iframe{border-radius:16px}
/* tabs as an iOS segmented control */
[data-baseweb="tab-list"]{gap:2px;background:#1c1c1e;padding:3px;border-radius:12px;width:fit-content;
  max-width:100%;overflow-x:auto;scrollbar-width:none}
[data-baseweb="tab-list"]::-webkit-scrollbar{display:none}
[data-baseweb="tab-list"] button[role="tab"]{border-radius:9px;padding:6px 14px;margin:0;white-space:nowrap}
[data-baseweb="tab-list"] button[aria-selected="true"]{background:#3a3a3c;box-shadow:0 1px 3px rgba(0,0,0,.4)}
[data-baseweb="tab-highlight"],[data-baseweb="tab-border"]{display:none !important}
/* buttons */
.stButton>button,.stDownloadButton>button{border-radius:999px;font-weight:600;transition:transform .12s ease}
.stButton>button:active{transform:scale(.97)}
/* top page switcher */
.st-key-mode_nav{margin:-.4rem 0 .6rem}
.st-key-mode_nav [data-testid="stButtonGroup"]{background:#1c1c1e;border-radius:14px;padding:3px;width:fit-content;
  max-width:100%;overflow-x:auto;scrollbar-width:none;flex-wrap:nowrap}
.st-key-mode_nav button{border:none !important;border-radius:11px !important;white-space:nowrap;font-weight:600}
.st-key-mode_nav button[kind="segmented_controlActive"],.st-key-mode_nav button[aria-checked="true"]{
  background:#3a3a3c !important;color:#fff !important;box-shadow:0 1px 3px rgba(0,0,0,.45)}
/* live prices (market hours only): a soft glow that breathes, and a green / red flash on every change */
.ltp.live,.ltp-sm.live{border-radius:8px;animation:apGlow 2.4s ease-in-out infinite}
.ltp-sm{font-weight:700;padding:0 3px;margin-left:-3px}
.ltp.live.tick-up,.ltp-sm.live.tick-up{animation:apUp 1.4s ease-out,apGlow 2.4s ease-in-out infinite}
.ltp.live.tick-down,.ltp-sm.live.tick-down{animation:apDn 1.4s ease-out,apGlow 2.4s ease-in-out infinite}
@keyframes apGlow{0%,100%{text-shadow:0 0 0 rgba(100,210,255,0)}50%{text-shadow:0 0 14px rgba(100,210,255,.75)}}
@keyframes apUp{0%{background:rgba(48,209,88,.55);color:#fff;box-shadow:0 0 18px rgba(48,209,88,.8)}
  100%{background:transparent;box-shadow:0 0 0 rgba(48,209,88,0)}}
@keyframes apDn{0%{background:rgba(255,69,58,.55);color:#fff;box-shadow:0 0 18px rgba(255,69,58,.8)}
  100%{background:transparent;box-shadow:0 0 0 rgba(255,69,58,0)}}
.live-dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#30d158;margin-right:6px;
  vertical-align:middle;animation:apDot 1.4s infinite}
@keyframes apDot{0%{box-shadow:0 0 0 0 rgba(48,209,88,.7)}70%{box-shadow:0 0 0 8px rgba(48,209,88,0)}
  100%{box-shadow:0 0 0 0 rgba(48,209,88,0)}}
.ap-hero{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin:4px 0 12px;padding:12px 16px;
  background:#1c1c1e;border-radius:18px;border:1px solid rgba(84,84,88,.35)}
.ap-hero .lbl{font-size:.78rem;font-weight:700;letter-spacing:.6px;color:#30d158}
.ap-hero .ltp{font-size:2.1rem;font-weight:700;letter-spacing:-.02em;padding:0 6px}
.ap-hero span:last-child{font-weight:600}
@media (prefers-reduced-motion: reduce){.ltp.live,.ltp-sm.live,.live-dot{animation:none !important}}
/* thin, quiet scrollbars */
*::-webkit-scrollbar{width:8px;height:8px}*::-webkit-scrollbar-thumb{background:#3a3a3c;border-radius:8px}
*::-webkit-scrollbar-track{background:transparent}
/* the app's own cards a touch softer and rounder */
.fl-mood,.fl-row,.mf-card,.mf-stat,.cmpwrap{border-radius:18px !important}
.fl-row{background:#1c1c1e !important;border-color:rgba(84,84,88,.35) !important}
.fl-mood{border-color:rgba(84,84,88,.4) !important}
/* phones and small tablets */
@media (max-width: 768px){
  .block-container,[data-testid="stMainBlockContainer"]{padding-left:.8rem !important;padding-right:.8rem !important;
    padding-top:3.2rem}
  h1{font-size:1.65rem !important}
  h2{font-size:1.35rem !important}
  h3{font-size:1.15rem !important}
  h4{font-size:1.02rem !important}
  .fl-mood-v{font-size:1.6rem !important}
  .fl-mood-side{text-align:left !important}
  .mf-sym{font-size:1.15rem !important}
  .mf-price .ltp{font-size:1.15rem !important}
  .ap-hero .ltp{font-size:1.7rem !important}
  .mf-levels{grid-template-columns:repeat(2,minmax(0,1fr)) !important}
  [data-testid="stHorizontalBlock"]{gap:.6rem !important}
  [data-testid="stMetric"]{padding:10px 12px}
  [data-testid="stPlotlyChart"]{border-radius:14px;padding:2px 0}
  .st-key-mode_nav button{padding:4px 10px !important;font-size:.88rem !important}
}
@media (max-width: 420px){
  h1{font-size:1.45rem !important}
  .fl-mood{padding:12px 14px !important}
  .mf-stat .v{font-size:1.2rem !important}
}
</style>"""


# Chart colours. Candles and tiles use the bright dark-mode green / red; text that sits on a coloured tile
# uses the deeper shades so white letters stay readable.
GREEN_DEEP, RED_DEEP = "#248a3d", "#d70015"
GRID = "rgba(84,84,88,.22)"
SPIKE = "rgba(235,235,245,.35)"


def rgba(hex_color: str, alpha: float) -> str:
    """'#30d158', .3 -> 'rgba(48,209,88,0.3)'."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def _template() -> go.layout.Template:
    t = go.layout.Template()
    tick = dict(color=LABEL2, size=11, family=FONT)
    # quiet axes: faint horizontal guide lines only, no box, no vertical grid
    xaxis = dict(showgrid=False, zeroline=False, showline=False, ticks="", tickfont=tick,
                 title_font=dict(color=LABEL2, size=11), automargin=True,
                 showspikes=True, spikemode="across", spikesnap="cursor", spikethickness=1,
                 spikedash="solid", spikecolor=SPIKE)
    yaxis = dict(gridcolor=GRID, gridwidth=1, zeroline=False, showline=False, ticks="", tickfont=tick,
                 title_font=dict(color=LABEL2, size=11), automargin=True, nticks=6)
    t.layout = go.Layout(
        font=dict(family=FONT, color=LABEL, size=12),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        colorway=[BLUE, GREEN, ORANGE, "#bf5af2", "#64d2ff", RED, YELLOW, "#ff375f"],
        xaxis=xaxis, yaxis=yaxis, separators=".,", bargap=0.18, hoverdistance=30, spikedistance=-1,
        hoverlabel=dict(bgcolor="rgba(28,28,30,.97)", bordercolor="rgba(120,120,128,.5)",
                        font=dict(family=FONT, color=LABEL, size=12), align="left"),
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(color="rgba(235,235,245,.8)", size=11),
                    itemsizing="constant"),
        title=dict(font=dict(family=FONT, size=15, color=LABEL), x=0.01, xanchor="left"),
        modebar=dict(bgcolor="rgba(0,0,0,0)", color=LABEL3, activecolor=LABEL),
    )
    return t


def register_plotly() -> None:
    """Every chart uses the dark Plotly look plus Apple fonts, greys and transparent backgrounds."""
    try:
        pio.templates["apple"] = _template()
        pio.templates.default = "plotly_dark+apple"
    except Exception:            # an old Plotly without templates: charts keep their default look
        pass


def is_mobile(headers=None) -> bool:
    """True on a phone, judged from the browser's User-Agent (the server can't see the screen size)."""
    try:
        if headers is None:
            import streamlit as st
            headers = st.context.headers
        ua = str(headers.get("User-Agent") or headers.get("user-agent") or "")
    except Exception:
        return False
    ua_l = ua.lower()
    if "ipad" in ua_l or "tablet" in ua_l:
        return False
    return any(k in ua_l for k in ("iphone", "android", "mobile", "ipod", "windows phone"))


def fit_figure(fig: go.Figure, mobile: bool) -> go.Figure:
    """On a phone: shorter charts, smaller text, and one-finger scrolling moves the page, not the chart."""
    if not mobile:
        return fig
    h = fig.layout.height
    if h:
        fig.update_layout(height=int(max(260, min(h, h * 0.72 if h > 600 else h * 0.85))))
    right = fig.layout.margin.r
    right = 4 if right is None else int(min(right, 74))     # a price axis on the right keeps its room
    fig.update_layout(dragmode=False, font=dict(size=10), margin=dict(l=4, r=right),
                      legend=dict(font=dict(size=9)), hoverlabel=dict(font=dict(size=11)))
    fig.update_xaxes(tickfont=dict(size=9))
    fig.update_yaxes(tickfont=dict(size=9))
    return fig
