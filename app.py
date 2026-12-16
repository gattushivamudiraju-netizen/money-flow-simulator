"""Money Flow Simulator - Streamlit dashboard.

Run:  streamlit run app.py
"""
from __future__ import annotations

import html as htmllib
import os
from datetime import datetime
from datetime import time as dtime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
from plotly.subplots import make_subplots

from mfs import config
from mfs.order_blocks import blocks_to_frame, detect_order_blocks
from mfs.providers import clamp_period, get_provider
from mfs.signals import CRORE, add_indicators, big_prints_feed, last_session, summarize
from mfs.simulation import BacktestConfig, backtest_order_blocks, equity_curve, summarize_trades
from mfs.trade_plan import STATUS_ICON, add_plans
from mfs.trade_signals import SignalConfig, generate_signals, latest_signal
from mfs.universe import ALERT_SYMBOLS, SECTORS, sector_of
from mfs.livefeed import LiveFeed, fetch_bucket, live_bars
from mfs.safety import ERRORS as SAFETY_ERRORS, guard
from mfs.river import money_river_html, river_frames, river_items, river_payload
from mfs.steady import CandleStore, signature, steady_page
from mfs.visuals import sector_race_frames, sector_race_html, ticker_html, ticker_items, ticker_payload
from mfs.calls import (ENTRY_STATES, can_reach, compare_targets, day_range, entry_state, READY_MAX_AGE_MIN, READY_MAX_MOVE_R, READY_MIN_MOVE_R, backtest_by_day,
                       backtest_calls, backtest_stats, build_calls, scorecard)
from mfs.news import NewsFeed, age_text
from mfs.theme import APP_CSS, GREEN_DEEP, RED_DEEP, fit_figure, is_mobile, register_plotly, rgba

config.load_env()
st.set_page_config(page_title="Money Flow Simulator", page_icon="📈", layout="wide",
                   initial_sidebar_state="auto")
# Apple-style look. It also keeps the screen still while it refreshes: no dimming, no "running" badge.
st.markdown(APP_CSS, unsafe_allow_html=True)
register_plotly()
MOBILE = is_mobile()

# On Streamlit Community Cloud the token lives in the app's Secrets, not in .env.
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float)) and not os.environ.get(_k):
            os.environ[_k] = str(_v)
except Exception:  # no secrets file when running locally
    pass

GREEN, RED, GOLD, GREY = "#30d158", "#ff453a", "#ffd60a", "#9e9e9e"
IST = "Asia/Kolkata"
OHLCV = ["open", "high", "low", "close", "volume"]


# ---------------------------------------------------------------- helpers
def show_fig(fig, key: str | None = None) -> None:
    fig = fit_figure(fig, MOBILE)
    # a zoom or pan stays put while live prices redraw the chart; a new stock or interval starts fresh
    title = getattr(getattr(fig.layout, "title", None), "text", None) or ""
    fig.update_layout(uirevision=f"{key}|{title}")
    cfg = {"displaylogo": False, "displayModeBar": not MOBILE, "scrollZoom": False, "responsive": True,
           "modeBarButtonsToRemove": ["select2d", "lasso2d", "autoScale2d", "toggleSpikelines"]}
    try:
        st.plotly_chart(fig, width="stretch", key=key, config=cfg)
    except Exception:
        st.plotly_chart(fig, use_container_width=True, key=key, config=cfg)


def show_html(page: str, height: int) -> None:
    """Embed one of our own animated HTML pages (st.iframe on new Streamlit, components.html on old)."""
    if hasattr(st, "iframe"):
        try:
            st.iframe(page, height=height)
            return
        except TypeError:
            pass
    components.html(page, height=height)


def show_table(df: pd.DataFrame, **kwargs) -> None:
    try:
        st.dataframe(df, width="stretch", hide_index=True, **kwargs)
    except Exception:
        st.dataframe(df, use_container_width=True, hide_index=True, **kwargs)


def naive(ts: pd.Timestamp) -> pd.Timestamp:
    ts = pd.Timestamp(ts)
    return ts.tz_convert(IST).tz_localize(None) if ts.tzinfo else ts


def fmt_cr(x: float) -> str:
    return f"₹{x:,.2f} Cr"


provider_name = config.get("DATA_PROVIDER", "auto")
provider = get_provider(provider_name)


INTERVAL_MIN = {"1m": 1, "5m": 5, "15m": 15}


@st.cache_resource(show_spinner=False)
def candle_store() -> CandleStore:
    return CandleStore(max_keys=40)


def _first_load(loader):
    with st.spinner("Fetching market data…"):
        return loader()


def load(symbols, interval, period) -> dict[str, pd.DataFrame]:
    """Candles for the symbols. Only the very first load waits (with a spinner); after that a new candle is
    fetched in the background and the page keeps showing the last data meanwhile, so it never blinks."""
    try:
        mins = INTERVAL_MIN.get(interval, 5)
        syms = tuple(symbols)
        data = candle_store().get((syms, interval, period, provider_name), fetch_bucket(mins),
                                  lambda: provider.get_bars(list(syms), interval, period), first_load=_first_load)
        data = {s_: df_.copy() for s_, df_ in (data or {}).items()}   # each page gets its own copy
        lf = globals().get("live_feed")
        if lf is not None and globals().get("LIVE_EVERY"):
            now_ = pd.Timestamp.now(tz=IST)            # newest candle of every stock kept up to date by live ticks
            data = {s_: live_bars(df_, lf.tick_history(s_), mins, now_) for s_, df_ in data.items()}
        note = getattr(provider, "last_note", "")
        if note:
            hint = (" **Your Upstox token may have expired:** make a new Analytics Token on Upstox and put it "
                    "in `.env` (PC) and in the online app's secrets." if "token" in note.lower() else "")
            st.warning(f"{note}.{hint}")
        return data
    except Exception as exc:  # network down, bad key, etc.
        st.caption(f"⚠️ Couldn't load data from {provider.name} just now ({exc}). This page tries again by itself.")
        return {}


# ---------------------------------------------------------------- chart
def _tag(fig, y: float, text: str, color: str, row: int, solid: bool = False) -> None:
    """A small price tag on the price axis, like trading apps: filled for the latest price, outlined for
    entry, stop and targets. Tags sit beside the chart, so they never hide the newest candles."""
    fig.add_annotation(
        xref="x domain" if row == 1 else f"x{row} domain", yref="y" if row == 1 else f"y{row}",
        x=1.0, y=y, text=text, showarrow=False, xanchor="left", yanchor="middle", xshift=3,
        align="left", borderpad=2, borderwidth=1,
        font=dict(color="#000000" if solid else color, size=10),
        bgcolor=color if solid else "rgba(13,13,15,.92)", bordercolor=color,
    )


def price_chart(ind: pd.DataFrame, blocks, title: str, clip_start=None, height: int = 720,
                signals: pd.DataFrame | None = None) -> go.Figure:
    x = ind.index.tz_convert(IST).tz_localize(None)
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.045, row_heights=[0.62, 0.16, 0.22])
    fig.add_trace(go.Candlestick(
        x=x, open=ind["open"], high=ind["high"], low=ind["low"], close=ind["close"], name="Price",
        increasing=dict(line=dict(color=GREEN, width=1), fillcolor=GREEN),
        decreasing=dict(line=dict(color=RED, width=1), fillcolor=RED),
        whiskerwidth=0, yhoverformat=",.2f", showlegend=False), 1, 1)
    fig.add_trace(go.Scatter(x=x, y=ind["vwap"], name="VWAP", line=dict(color=GOLD, width=1.6),
                             hovertemplate="₹%{y:,.2f}"), 1, 1)

    bp = ind[ind["big_print"]]
    if len(bp):
        buy = bp["money_flow"] > 0
        for mask, color, label in [(buy, GREEN, "Big buy print"), (~buy, RED, "Big sell print")]:
            sub = bp[mask]
            if sub.empty:
                continue
            fig.add_trace(go.Scatter(
                x=sub.index.tz_convert(IST).tz_localize(None), y=sub["close"], mode="markers", name=label,
                marker=dict(symbol="diamond", color=color, size=np.clip(sub["rvol"] * 1.5, 7, 14),
                            line=dict(width=1.2, color=GOLD)),
                customdata=np.c_[sub["rvol"], sub["turnover"] / CRORE],
                hovertemplate="RVOL %{customdata[0]:.1f}x · ₹%{customdata[1]:.2f} Cr",
            ), 1, 1)

    if signals is not None and not signals.empty:
        sig = signals[signals["time"].isin(ind.index)]
        pad = (ind["high"].max() - ind["low"].min()) * 0.03 or 0.5
        for side, color, symbol, pos in [("BUY", GREEN, "triangle-up", "bottom center"),
                                         ("SELL", RED, "triangle-down", "top center")]:
            s = sig[sig["side"] == side]
            if s.empty:
                continue
            rows = ind.loc[s["time"]]
            y = (rows["low"] - pad) if side == "BUY" else (rows["high"] + pad)
            strong = (s["strength"] == "Strong").to_numpy()
            fig.add_trace(go.Scatter(
                x=pd.DatetimeIndex(s["time"]).tz_convert(IST).tz_localize(None), y=y.to_numpy(),
                mode="markers+text", name=f"{side} signal",
                text=[f"<b>{side}{'+' if st_ else ''}</b>" for st_ in strong], textposition=pos,
                textfont=dict(color=color, size=11),
                marker=dict(symbol=symbol, color=color, size=np.where(strong, 18, 14),
                            line=dict(width=1.5, color="#000000")),
                customdata=np.c_[s["price"].to_numpy(), s["reasons"].to_numpy(), s["strength"].to_numpy()],
                hovertemplate="₹%{customdata[0]:,.2f} · %{customdata[2]}<br>%{customdata[1]}",
            ), 1, 1)

    x_first, x_last = x[0], x[-1]
    plan = None
    if signals is not None and not signals.empty and "entry" in signals.columns:
        shown_sig = signals[signals["time"].isin(ind.index)]
        if not shown_sig.empty:
            plan = shown_sig.iloc[-1]
    if plan is not None:
        x0 = naive(plan["time"])
        for level, label, color, dash in [(plan["target2"], "T2", GREEN, "dot"),
                                          (plan["target1"], "T1", "#7ee89a", "dot"),
                                          (plan["entry"], "Entry", "#f5f5f7", "dash"),
                                          (plan["stop"], "SL", RED, "dash")]:
            fig.add_shape(type="line", x0=x0, x1=x_last, y0=level, y1=level, row=1, col=1,
                          line=dict(color=color, width=1.2, dash=dash))
            _tag(fig, level, f"{label} {level:,.2f}", color, 1)
    clip = naive(clip_start) if clip_start is not None else x_first
    for b in blocks:
        x0 = max(naive(b.start), clip)
        x1 = naive(b.invalidated_at) if b.invalidated_at is not None else x_last
        if x1 < x_first:
            continue
        base = (48, 209, 88) if b.kind == "bullish" else (255, 69, 58)
        alpha = 0.07 if b.status == "invalidated" else (0.13 if b.status == "mitigated" else 0.20)
        fig.add_shape(type="rect", x0=x0, x1=x1, y0=b.bottom, y1=b.top, layer="below",
                      fillcolor=f"rgba({base[0]},{base[1]},{base[2]},{alpha})",
                      line=dict(width=1, color=f"rgba({base[0]},{base[1]},{base[2]},0.55)",
                                dash="dot" if b.status != "fresh" else "solid"),
                      row=1, col=1)

    # latest price: a thin line across the chart and a filled tag on the price axis
    last_close, last_open = float(ind["close"].iloc[-1]), float(ind["open"].iloc[-1])
    prev_close = float(ind["close"].iloc[-2]) if len(ind) > 1 else last_open
    last_col = GREEN if last_close >= prev_close else RED
    fig.add_hline(y=last_close, line=dict(color=rgba(last_col, 0.55), width=1, dash="dot"), row=1, col=1)
    _tag(fig, last_close, f"{last_close:,.2f}", last_col, 1, solid=True)

    up = (ind["close"] >= ind["open"]).to_numpy()
    vol_colors = np.where(ind["big_print"], GOLD, np.where(up, rgba(GREEN, 0.55), rgba(RED, 0.55)))
    fig.add_trace(go.Bar(x=x, y=ind["volume"], marker=dict(color=vol_colors, line=dict(width=0)), name="Volume",
                         showlegend=False, hovertemplate="%{y:,.0f}"), 2, 1)
    flow = ind["cum_flow"] / CRORE
    flow_col = GREEN if flow.iloc[-1] >= 0 else RED
    fig.add_trace(go.Scatter(x=x, y=flow, name="Money flow", fill="tozeroy", fillcolor=rgba(flow_col, 0.16),
                             line=dict(color=flow_col, width=1.8), showlegend=False,
                             hovertemplate="₹%{y:,.2f} Cr"), 3, 1)
    fig.add_hline(y=0, line=dict(color="rgba(235,235,245,.25)", width=1), row=3, col=1)

    lo, hi = float(ind["low"].min()), float(ind["high"].max())
    if plan is not None:
        lo, hi = min(lo, plan["stop"], plan["target2"]), max(hi, plan["stop"], plan["target2"])
    span_pad = (hi - lo) * 0.08 or hi * 0.01
    fig.update_yaxes(range=[lo - span_pad, hi + span_pad], row=1, col=1)

    # small grey captions at the top-left of each panel
    for row, text in [(2, "Volume · gold = big print"), (3, "Money flow today, ₹ Cr")]:
        fig.add_annotation(xref=f"x{row} domain", yref=f"y{row} domain", x=0, y=1, xanchor="left",
                           yanchor="bottom", yshift=1, showarrow=False, text=text,
                           font=dict(size=11, color="rgba(235,235,245,.6)"))
    fig.update_layout(
        height=height, margin=dict(l=8, r=86, t=64, b=8), hovermode="x unified",
        title=dict(text=f"<b>{htmllib.escape(title)}</b>", y=0.985, yanchor="top", font=dict(size=15)),
        legend=dict(orientation="h", yanchor="bottom", y=1.005, x=0, xanchor="left"),
    )
    fig.update_yaxes(side="right", tickformat=",.2f", row=1, col=1)
    fig.update_yaxes(side="right", tickformat="~s", nticks=3, row=2, col=1)
    fig.update_yaxes(side="right", tickformat=",.0f", nticks=4, row=3, col=1)
    fig.update_xaxes(rangeslider_visible=False, hoverformat="%a %d %b · %H:%M",
                     tickformatstops=[dict(dtickrange=[None, 86_400_000], value="%H:%M"),
                                      dict(dtickrange=[86_400_000, None], value="%d %b")],
                     rangebreaks=[dict(bounds=["sat", "mon"]), dict(bounds=[15.5, 9.25], pattern="hour")])
    return fig


# ---------------------------------------------------------------- sidebar
st.sidebar.title("📈 Money Flow Simulator")
# Page switcher at the top of the screen (iOS-style segmented control), so phones don't need the side menu.
PAGES = {"🌊 Live flow": "Live money flow", "📋 Trade calls": "📋 Trade calls",
         "🔍 Deep dive": "Stock deep dive", "🎬 Replay": "Replay & backtest"}
_NAV0 = next(iter(PAGES))


def _keep_page() -> None:
    """Tapping the page you're already on would unselect it; keep it selected instead."""
    if st.session_state.get("mode_nav") not in PAGES:
        st.session_state["mode_nav"] = st.session_state.get("_mode_last", _NAV0)


if st.session_state.get("mode_nav") not in PAGES:
    st.session_state["mode_nav"] = st.session_state.get("_mode_last", _NAV0)
if hasattr(st, "segmented_control"):
    _nav = st.segmented_control("Page", list(PAGES), key="mode_nav", on_change=_keep_page,
                                label_visibility="collapsed")
else:                                    # older Streamlit: a row of radio buttons does the same job
    _nav = st.radio("Page", list(PAGES), key="mode_nav", horizontal=True, label_visibility="collapsed")
_nav = _nav if _nav in PAGES else st.session_state.get("_mode_last", _NAV0)
st.session_state["_mode_last"] = _nav
mode = PAGES[_nav]
interval = st.sidebar.selectbox("Bar interval", ["1m", "5m", "15m"], index=1)
period_raw = st.sidebar.selectbox("History to load", ["1d", "5d", "1mo"], index=1)
period = clamp_period(interval, period_raw)
if period_raw == "1mo":
    st.sidebar.caption("⏳ A month of history takes 1–2 minutes to load the first time.")
if period != period_raw:
    st.sidebar.caption(f"Yahoo allows {period} of {interval} bars, so history is limited to that.")

sectors = st.sidebar.multiselect("Sectors", list(SECTORS), default=list(SECTORS))
symbols = [s for sec in sectors for s in SECTORS[sec]]
spike = st.sidebar.slider("Big print = volume above (x normal)", 2.0, 10.0, 3.0, 0.5)
import mfs.trade_plan as _tp  # noqa: E402
_tp.MIN_TARGET_RS = float(st.sidebar.number_input(
    "🎯 Minimum target T1 (₹)", min_value=0.0, max_value=200.0, value=float(_tp._env_min_target()), step=0.5,
    help="T1 is at least this many rupees from the entry (T2 = twice that). The stop-loss stays the same, so "
         "bigger targets win more per trade but are reached less often. Check the Backtest tab. 0 = plain 1R/2R."))

with st.sidebar.expander("Order block settings"):
    ob_lookback = st.slider("Structure lookback (bars)", 3, 30, 10)
    ob_disp = st.slider("Min displacement (ATR)", 0.3, 3.0, 1.0, 0.1)
    ob_wait = st.slider("Bars allowed for displacement", 1, 6, 3)

with st.sidebar.expander("Buy / sell signal settings", expanded=False):
    show_signals = st.checkbox("Show BUY / SELL signals on charts", value=True)
    sig_ob = st.checkbox("Order block retest", value=True)
    sig_vwap = st.checkbox("VWAP cross + money flow", value=True)
    sig_big = st.checkbox("Big buyer / seller print", value=True)
    sig_rvol = st.slider("Volume needed for VWAP signal (x normal)", 1.0, 5.0, 1.5, 0.25)
    sig_cool = st.slider("Bars between same-side signals", 1, 20, 5)
sig_cfg = SignalConfig(min_rvol=sig_rvol, cooldown=sig_cool, use_order_blocks=sig_ob,
                       use_vwap=sig_vwap, use_big_prints=sig_big)

refresh = st.sidebar.selectbox("Auto refresh (live pages)", [0, 30, 60, 120, 300], index=2,
                               format_func=lambda s: "Off" if s == 0 else f"Every {s}s")
_now = pd.Timestamp.now(tz=IST)
_market_hours = _now.weekday() < 5 and dtime(9, 10) <= _now.time() <= dtime(15, 35)
if refresh and not _market_hours:
    refresh = 0                      # nothing new to fetch while the market is closed: don't restart the page
    st.sidebar.caption("⏸ Auto refresh is paused while the market is closed. It restarts by itself at 9:15.")


@st.cache_resource(show_spinner=False)
def get_feed() -> LiveFeed | None:
    """One shared live-price connection for the whole dashboard (Upstox allows 2 per user)."""
    token = config.get("UPSTOX_ANALYTICS_TOKEN")
    if not token:
        return None
    try:
        from mfs.providers.upstox import UpstoxProvider
        smap = UpstoxProvider(token).symbol_map()
    except Exception:
        return None
    universe = sorted(set(ALERT_SYMBOLS) | {s_ for sec_ in SECTORS.values() for s_ in sec_})
    return LiveFeed(token, {s_: smap[s_] for s_ in universe if s_ in smap}).start()


live_feed = get_feed()
LIVE_EVERY = 1 if (live_feed is not None and live_feed.is_live) else None      # seconds between live price updates


def live_prices() -> dict[str, dict]:
    return live_feed.prices() if live_feed is not None else {}


def flash_of(sym: str, prices: dict | None = None) -> str:
    """'up' / 'down' if this stock's price just changed (for the green/red flash), else ''."""
    p = (prices if prices is not None else live_prices()).get(sym)
    if not p or not p.get("prev") or p["ltp"] == p["prev"] or p.get("age_s", 99) > 3:
        return ""
    return "up" if p["ltp"] > p["prev"] else "down"


@st.cache_resource(show_spinner=False)
def start_dashboard_bot() -> dict | None:
    """Run the Telegram bot inside this dashboard (for the online app, so it works with the PC off).

    Switched on by BOT_IN_DASHBOARD = "1" in the app's secrets, together with TELEGRAM_BOT_TOKEN and
    TELEGRAM_CHAT_ID. Only one copy of the bot can answer at a time, so don't also run it on the PC.
    """
    if str(config.get("BOT_IN_DASHBOARD") or "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    token, owner = config.get("TELEGRAM_BOT_TOKEN"), config.get("TELEGRAM_CHAT_ID")
    status: dict = {"state": "starting", "error": ""}
    if not token or not owner:
        status.update(state="missing", error="TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are not set")
        return status
    import threading
    from mfs.alerting import TelegramBot
    from mfs.telegram_bot import Scanner, poll_forever
    bot = TelegramBot(token, owner)
    scanner = Scanner(max_price=float(config.get("ALERT_MAX_PRICE") or 1000),
                      live=globals().get("live_feed"))          # same live prices as the dashboard
    threading.Thread(target=poll_forever, args=(bot, scanner, owner), kwargs={"status": status, "log": lambda m: None},
                     daemon=True, name="telegram-bot").start()
    return status


bot_status = start_dashboard_bot()
if bot_status is not None:
    import time as _time
    if bot_status.get("state") == "running":
        ago = _time.time() - bot_status.get("last_poll", _time.time())
        st.sidebar.caption(f"🤖 **Telegram bot** running in this dashboard · checked {ago:.0f}s ago")
    elif bot_status.get("state") == "other-copy":
        st.sidebar.caption("🤖 Telegram bot: another copy is running (on your PC?). Stop that one.")
    elif bot_status.get("state") == "missing":
        st.sidebar.caption("🤖 Telegram bot: add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to the app's secrets.")
    else:
        st.sidebar.caption("🤖 Telegram bot starting…" + (f" ({bot_status['error']})" if bot_status.get("error") else ""))

if live_feed is None:
    st.sidebar.caption("⚪ Live prices off (needs the Upstox token).")
else:
    fs_ = live_feed.status()
    if fs_["state"] == "connected" and LIVE_EVERY:
        age_ = fs_["last_tick_age"]
        st.sidebar.caption(f"🟢 **Live prices** · {fs_['stocks']} stocks streaming"
                           + (f" · last tick {age_:.0f}s ago" if age_ is not None else ""))
    elif fs_["state"] in ("closed-market", "connected"):
        st.sidebar.caption(f"🌙 Live prices start at 9:15 · showing last traded prices ({fs_['stocks']} stocks).")
    else:
        st.sidebar.caption("🟡 Connecting to live prices…" + (f" ({fs_['error']})" if fs_["error"] else ""))
if SAFETY_ERRORS:
    with st.sidebar.expander(f"⚠️ {len(SAFETY_ERRORS)} recent problem(s), handled"):
        for e_ in SAFETY_ERRORS[-5:][::-1]:
            st.caption(f"{datetime.fromtimestamp(e_['at']):%d %b %H:%M} · {e_['where']}: {e_['error']}")
st.sidebar.caption(f"Data: {provider.name}. Candles are fetched after each candle closes; in between, the live "
                   "price stream keeps every stock's newest candle up to date. For learning and research only, "
                   "not investment advice.")

if not symbols:
    st.info("Pick at least one sector in the sidebar.")
    st.stop()


def obs_for(df: pd.DataFrame):
    return detect_order_blocks(df[OHLCV], lookback=ob_lookback, max_wait=ob_wait, displacement=ob_disp)


def data_caption(data: dict[str, pd.DataFrame]) -> None:
    last_ts = max(df.index[-1] for df in data.values())
    today = pd.Timestamp.now(tz=IST).date()
    note = "" if last_ts.date() == today else "  ·  market closed, showing the last session"
    st.caption(f"Data as of {last_ts:%a %d %b %Y, %H:%M} IST · {provider.name}{note}"
               f" · refreshed {pd.Timestamp.now(tz=IST):%H:%M:%S} IST")


def heatmap(tbl: pd.DataFrame) -> go.Figure:
    """Treemap: tile size = turnover, colour = money-flow score, label shows score and latest signal."""
    tm = tbl[tbl["turnover_cr"] > 0].copy()
    ids, labels, parents, values, colors, texts, hovers = [], [], [], [], [], [], []

    def add(id_, label, parent, value, score, text, hover):
        ids.append(id_); labels.append(label); parents.append(parent); values.append(float(value))
        colors.append(float(score)); texts.append(text); hovers.append(hover)

    total = tm["turnover_cr"].sum()
    root_score = (tm["score"] * tm["turnover_cr"]).sum() / total if total else 0.0
    add("NSE", "NSE", "", total, root_score, f"{root_score:+.0f}",
        f"Turnover ₹{total:,.0f} Cr<br>Net flow ₹{tm['net_flow_cr'].sum():,.1f} Cr")
    for sec, g in tm.groupby("sector"):
        t = g["turnover_cr"].sum()
        sc = (g["score"] * g["turnover_cr"]).sum() / t if t else 0.0
        add(f"s:{sec}", sec, "NSE", t, sc, f"{sc:+.0f}",
            f"Turnover ₹{t:,.0f} Cr<br>Net flow ₹{g['net_flow_cr'].sum():,.1f} Cr")
    for _, r in tm.iterrows():
        side = r.get("signal_side", "")
        tag = " ▲BUY" if side == "BUY" else (" ▼SELL" if side == "SELL" else "")
        add(f"x:{r['symbol']}", r["symbol"], f"s:{r['sector']}", r["turnover_cr"], r["score"],
            f"{r['score']:+.0f}{tag}<br>{r['change_pct']:+.2f}%",
            f"Score {r['score']:+.0f} ({r['bias']})<br>Net flow ₹{r['net_flow_cr']:,.2f} Cr"
            f"<br>Change {r['change_pct']:+.2f}%<br>Signal: {r.get('signal', '—')}")

    fig = go.Figure(go.Treemap(
        ids=ids, labels=labels, parents=parents, values=values, branchvalues="total",
        text=texts, customdata=hovers, maxdepth=3,
        texttemplate="<b>%{label}</b><br>%{text}", textposition="middle center",
        textfont=dict(color="#ffffff", size=13), insidetextfont=dict(color="#ffffff"),
        outsidetextfont=dict(color="rgba(235,235,245,.85)", size=12),
        hovertemplate="<b>%{label}</b><br>%{customdata}<extra></extra>",
        tiling=dict(pad=2, packing="squarify"),
        pathbar=dict(visible=True, thickness=22, textfont=dict(size=12)),
        marker=dict(colors=colors, cmin=-100, cmax=100, cmid=0, pad=dict(t=22, l=3, r=3, b=3),
                    line=dict(color="#000000", width=1.5), cornerradius=6,
                    # deep ends so white letters stay readable, a calm grey in the middle
                    colorscale=[[0, RED_DEEP], [0.3, "#8e1f1a"], [0.5, "#3a3a3c"], [0.7, "#1d6b33"],
                                [1, GREEN_DEEP]],
                    showscale=not MOBILE,
                    colorbar=dict(title=dict(text="Score", side="top", font=dict(size=11)), thickness=8, len=0.7,
                                  outlinewidth=0, tickvals=[-100, -50, 0, 50, 100],
                                  ticktext=["−100 sold", "−50", "0", "+50", "+100 bought"],
                                  tickfont=dict(size=10, color="rgba(235,235,245,.6)"), x=1.0, xpad=6)),
    ))
    fig.update_layout(height=560, margin=dict(l=0, r=0, t=4, b=0), uniformtext=dict(minsize=9, mode="hide"))
    return fig


FLOW_CSS = """
<style>
.fl-mood{border-radius:16px;padding:16px 18px;margin:6px 0 12px;border:1px solid rgba(255,255,255,.1)}
.fl-mood.in{background:linear-gradient(135deg,rgba(48,209,88,.22),rgba(48,209,88,.05))}
.fl-mood.out{background:linear-gradient(135deg,rgba(255,69,58,.22),rgba(255,69,58,.05))}
.fl-mood-top{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap}
.fl-mood-k{font-weight:700;font-size:.95rem;opacity:.9}
.fl-mood-v{font-size:2.1rem;font-weight:800;line-height:1.15}
.fl-mood-side{text-align:right;font-size:.9rem;opacity:.85;line-height:1.5}
.fl-split{height:10px;border-radius:6px;background:rgba(255,69,58,.65);overflow:hidden;margin-top:12px}
.fl-split div{height:100%;background:#30d158}
.fl-mood-foot{font-size:.82rem;opacity:.75;margin-top:6px}
.fl-head{font-weight:800;padding:8px 12px;border-radius:10px;margin-bottom:6px}
.fl-head.in{background:rgba(48,209,88,.15);color:#4be07a}.fl-head.out{background:rgba(255,69,58,.14);color:#ff6961}
.fl-row{padding:9px 12px;border-radius:10px;border:1px solid rgba(255,255,255,.06);
  background:rgba(255,255,255,.025);margin-bottom:6px}
.fl-top{display:flex;align-items:baseline;gap:8px}
.fl-sym{font-weight:800}.fl-sec{font-size:.72rem;opacity:.6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fl-top .fl-val{margin-left:auto}
.fl-track{height:7px;border-radius:5px;background:rgba(255,255,255,.06);overflow:hidden;margin-top:6px}
.fl-fill{height:100%;border-radius:5px}.fl-fill.in{background:#30d158}.fl-fill.out{background:#ff453a}
.fl-meta{font-size:.74rem;opacity:.8;margin-top:4px;line-height:1.35}
.fl-sig{margin-left:4px;padding:1px 6px;border-radius:6px;background:rgba(255,255,255,.07)}
.fl-val{font-weight:800;white-space:nowrap;flex:none}
.fl-empty{opacity:.6;font-size:.85rem;padding:8px}
.fl-ok{font-size:.72rem;color:#7ee89a}
.fl-plan{border-color:rgba(255,255,255,.14);background:rgba(255,255,255,.04)}
.mf-stat small{font-size:.75rem;opacity:.85;font-weight:600}
</style>
"""


def live_page() -> None:
    data = load(symbols, interval, period)
    if not data:
        st.warning("No data returned. Check your internet connection and try again.")
        return
    inds, rows, sig_rows = {}, [], []
    now_ts = pd.Timestamp.now(tz=IST)
    for sym, df in data.items():
        ind = add_indicators(df, spike_mult=spike)
        inds[sym] = ind
        row = summarize(sym, ind, sector_of(sym))
        if not row:
            continue
        session = ind.index[-1].date()
        blocks_ = obs_for(ind)
        sigs = add_plans(ind, generate_signals(ind, blocks_, sig_cfg), blocks_)
        last = latest_signal(sigs, session_date=session)
        if last:
            row["signal"] = f"{'🟢' if last['side'] == 'BUY' else '🔴'} {last['side']}" \
                            f"{' (Strong)' if last['strength'] == 'Strong' else ''} · {last['time']:%H:%M}"
            row["signal_side"] = last["side"]
            if last.get("entry") is not None and not pd.isna(last.get("entry")):
                state_, move_ = entry_state(last["status"], last["side"], last["entry"], last["stop"],
                                            float(ind["close"].iloc[-1]), last["time"], now_ts)
                row.update(plan_entry=float(last["entry"]), plan_stop=float(last["stop"]),
                           plan_t1=float(last["target1"]), plan_t2=float(last["target2"]),
                           plan_risk=float(last["risk_pct"]), plan_status=str(last["status"]),
                           plan_state=state_, plan_move=move_, plan_time=last["time"])
        else:
            row["signal"], row["signal_side"] = "—", ""
        rows.append(row)
        today = sigs[[t.date() == session for t in sigs["time"]]] if not sigs.empty else sigs
        for _, s in today.iterrows():
            sig_rows.append({"time": s["time"], "symbol": sym, "side": s["side"], "entry": s["entry"],
                             "stop": s["stop"], "target1": s["target1"], "target2": s["target2"],
                             "status": f"{STATUS_ICON.get(s['status'], '')} {s['status']}",
                             "strength": s["strength"], "why": s["reasons"]})
    tbl = pd.DataFrame(rows)
    if tbl.empty:
        st.warning("Not enough data yet.")
        return
    sig_feed = pd.DataFrame(sig_rows, columns=["time", "symbol", "side", "entry", "stop", "target1", "target2",
                                               "status", "strength", "why"])

    st.title("Where is the money flowing?")
    data_caption(data)
    st.markdown(CARD_CSS + FLOW_CSS, unsafe_allow_html=True)
    all_prints = big_prints_feed(inds, limit=60)
    t_items = ticker_items(sig_feed, all_prints, limit=30)
    steady_page(ticker_html(t_items), ticker_payload(t_items), height=44, ver="ticker", key="ticker_tape",
                fallback=show_html)
    e = htmllib.escape

    # ---- market mood banner
    net = float(tbl["net_flow_cr"].sum())
    inflow = float(tbl.loc[tbl["net_flow_cr"] > 0, "net_flow_cr"].sum())
    outflow = float(-tbl.loc[tbl["net_flow_cr"] < 0, "net_flow_cr"].sum())
    acc = int((tbl["bias"] == "Accumulation").sum())
    dist = int((tbl["bias"] == "Distribution").sum())
    in_share = 50.0 if inflow + outflow == 0 else inflow / (inflow + outflow) * 100
    mood_in = net >= 0
    nb = int((sig_feed["side"] == "BUY").sum())
    ns = int((sig_feed["side"] == "SELL").sum())
    st.markdown(f"""
<div class="fl-mood {'in' if mood_in else 'out'}">
  <div class="fl-mood-top">
    <div><div class="fl-mood-k">{'🟢 Money flowing IN' if mood_in else '🔴 Money flowing OUT'}</div>
      <div class="fl-mood-v">{fmt_cr(net)}</div></div>
    <div class="fl-mood-side">⬆ In {fmt_cr(inflow)}<br>⬇ Out {fmt_cr(outflow)}</div>
  </div>
  <div class="fl-split"><div style="width:{in_share:.1f}%"></div></div>
  <div class="fl-mood-foot">{in_share:.0f}% of the money is buying · {acc} stocks accumulating · {dist} distributing</div>
</div>""", unsafe_allow_html=True)

    # ---- the money river: money leaving (left) -> market -> money arriving (right)
    rc1, rc2 = st.columns([3, 2])
    rc1.markdown("#### 🌊 Money river")
    river_of = rc2.radio("River of", ["Sectors", "Top stocks"], horizontal=True, key="river_of",
                         label_visibility="collapsed")
    # live = market open now and the data is today's; drop speed then follows the last 30 minutes
    now_ist = pd.Timestamp.now(tz=IST)
    last_ts = max(i_.index[-1] for i_ in inds.values())
    live = (now_ist.weekday() < 5 and dtime(9, 15) <= now_ist.time() <= dtime(15, 30)
            and last_ts.date() == now_ist.date())
    recent_sym = {}
    for s_, i_ in inds.items():
        sess_ = i_[[t.date() == i_.index[-1].date() for t in i_.index]]
        win = sess_[sess_.index > sess_.index[-1] - pd.Timedelta(minutes=30)]
        recent_sym[s_] = float(win["money_flow"].sum()) / 1e7 if len(win) else 0.0
    if river_of == "Sectors":
        sec = tbl.groupby("sector", as_index=False)["net_flow_cr"].sum()
        recent_sec: dict[str, float] = {}
        for s_, v_ in recent_sym.items():
            recent_sec[sector_of(s_)] = recent_sec.get(sector_of(s_), 0.0) + v_
        outs, ins = river_items(sec, "sector", top=10, recent=recent_sec)
    else:
        outs, ins = river_items(tbl, "symbol", top=8, recent=recent_sym)
    note = f"⏸ Market closed · showing {last_ts:%a %d %b} · press ▶ Replay the day above"
    frames = [] if live else river_frames(inds, sector_of if river_of == "Sectors" else None,
                                          top=10 if river_of == "Sectors" else 8)
    r_payload = river_payload(outs, ins, net)
    # live: the open river gets new numbers and redraws in place; closed: rebuilt only if the picture changed
    r_ver = f"river-{river_of}-" + ("live" if live else signature([r_payload, note, frames]))
    steady_page(money_river_html(outs, ins, net, height=440, live=live, paused_note=note, frames=frames),
                r_payload, height=450 if live or len(frames) < 2 else 495, ver=r_ver, key="money_river",
                fallback=show_html)
    st.caption("Stream width = money moved today. " +
               ("Drop speed = how fast money moved in the last 30 minutes: fast drops mean the flow is still "
                "going, a trickle means it has stopped. Hover a stream for details." if live else
                "The river flows live during market hours (9:15–15:30). The market is closed now: press "
                "▶ Replay the day to watch the last session play from the open to the close, with streams "
                "growing as the money moved and drop speed showing each moment's last 30 minutes."))

    # ---- heatmap
    st.subheader("🗺️ Money-flow heatmap")
    show_fig(heatmap(tbl), "treemap")
    st.caption("Tile size = turnover, colour = money-flow score (green = being bought, red = being sold), "
               "▲▼ = latest signal. Hover a tile for details.")

    def watch_section() -> None:
        """Redraws every second while live prices stream (the river and heatmap above stay put)."""
        now_w = pd.Timestamp.now(tz=IST)
        tbl_ = apply_live(tbl, live_prices(), now_w)
        live_lbl = '<span class="live-dot"></span>LIVE' if LIVE_EVERY else "Now"
        # ---- only the stocks worth watching: clear accumulation or distribution
        def watch_list(part: pd.DataFrame, buying: bool) -> str:
            if part.empty:
                return '<div class="fl-empty">None right now</div>'
            rows_html = []
            for _, r in part.iterrows():
                w = min(100.0, abs(float(r["score"])))
                chg_cls = "mf-pos" if r["change_pct"] >= 0 else "mf-neg"
                flow_cls = "mf-pos" if r["net_flow_cr"] >= 0 else "mf-neg"
                sig_side = str(r.get("signal_side") or "")
                sig = str(r.get("signal") or "—")
                agrees = (sig_side == "BUY" and buying) or (sig_side == "SELL" and not buying)
                sig_html = "" if sig == "—" else (
                    f'<span class="fl-sig">{e(sig)}</span>' + (' <span class="fl-ok">✅ signal agrees</span>' if agrees else ""))
                plan_html = ""
                if agrees and pd.notna(r.get("plan_entry")):
                    state = str(r.get("plan_state") or "")
                    mv = r.get("plan_move")
                    mv_txt = "" if mv is None or pd.isna(mv) else f" · {mv:+.1f}R {'in favour' if mv >= 0 else 'against'}"
                    if state == "ready":
                        banner = (f'<div class="mf-ready">🟢 READY TO ENTER · {"buy" if buying else "sell"} near '
                                  f'₹{r["plan_entry"]:,.2f}</div>')
                    elif state in ENTRY_STATES and ENTRY_STATES[state]:
                        banner = f'<div class="mf-state">{e(ENTRY_STATES[state])}</div>'
                    else:
                        res = str(r.get("plan_status") or "")
                        banner = f'<div class="mf-state">{e(STATUS_ICON.get(res, ""))} trade {e(res)}</div>'
                    plan_html = f"""{banner}
      <div class="mf-price"><span class="lbl">{live_lbl}</span><span class="ltp{" live" if LIVE_EVERY else ""}{" tick-" + r["flash"] if r.get("flash") else ""}">₹{r['price']:,.2f}</span>
        <span class="{'mf-pos' if (mv is not None and not pd.isna(mv) and mv >= 0) else 'mf-neg'}">{r['price'] - r['plan_entry']:+,.2f} vs entry{mv_txt}</span></div>
      <div class="mf-levels">
        <div class="mf-lv sl"><div class="k">🛑 SL (exit)</div><div class="v">₹{r['plan_stop']:,.2f}</div></div>
        <div class="mf-lv en"><div class="k">Entry</div><div class="v">₹{r['plan_entry']:,.2f}</div></div>
        <div class="mf-lv t"><div class="k">🎯 T1</div><div class="v">₹{r['plan_t1']:,.2f}</div></div>
        <div class="mf-lv t"><div class="k">🎯 T2</div><div class="v">₹{r['plan_t2']:,.2f}</div></div>
      </div>
      <div class="fl-meta">Risk {r['plan_risk']:.2f}% · exit at SL, at T2 or 15:20 · after T1 move SL to entry</div>"""
                rows_html.append(f"""
    <div class="fl-row{' fl-plan' if plan_html else ''}">
      <div class="fl-top"><span class="fl-sym">{e(r['symbol'])}</span><span class="fl-sec">{e(r['sector'])}</span>
        <span class="fl-val {'mf-pos' if buying else 'mf-neg'}">score {r['score']:+.0f}</span></div>
      <div class="fl-track"><div class="fl-fill {'in' if buying else 'out'}" style="width:{w:.0f}%"></div></div>
      <div class="fl-meta"><span class="ltp-sm{" live" if LIVE_EVERY else ""}{" tick-" + r["flash"] if r.get("flash") else ""}">₹{r['price']:,.2f}</span> · <span class="{chg_cls}">{r['change_pct']:+.2f}%</span> ·
        flow <span class="{flow_cls}">{fmt_cr(r['net_flow_cr'])}</span> · vol {r['rvol']:.1f}x ·
        moves ~₹{r['day_rng']:,.1f}/day {sig_html}</div>{plan_html}
    </div>""")
            return "".join(rows_html)

        def rank(part: pd.DataFrame, side: str) -> pd.DataFrame:
            if part.empty:
                return part
            st_col = part["plan_state"] if "plan_state" in part else pd.Series("", index=part.index)
            agree = part["signal_side"] == side
            return part.assign(_r=(agree & (st_col == "ready")).astype(int), _a=agree.astype(int),
                               _s=part["score"].abs()).sort_values(["_r", "_a", "_s"], ascending=False)

        able = tbl_["symbol"].map(lambda s_: can_reach(inds[s_]))
        tbl_ = tbl_.assign(day_rng=tbl_["symbol"].map(lambda s_: day_range(inds[s_])))
        acc_all = tbl_[tbl_["bias"] == "Accumulation"]
        dist_all = tbl_[tbl_["bias"] == "Distribution"]
        acc_df = rank(acc_all[able.loc[acc_all.index]], "BUY")
        dist_df = rank(dist_all[able.loc[dist_all.index]], "SELL")
        small = len(acc_all) + len(dist_all) - len(acc_df) - len(dist_df)
        hidden = len(tbl_) - len(acc_all) - len(dist_all)
        st.subheader("👀 Best 5 stocks worth watching")
        st.caption(f"Only stocks with a clear money-flow score: above +30 = accumulation (big money buying), below −30 "
                   f"= distribution (big money selling). {hidden} neutral stock{'s' if hidden != 1 else ''} hidden"
                   + (f", and {small} that usually move less than ₹{2 * _tp.MIN_TARGET_RS:,.0f} a day (too small for "
                      f"a ₹{_tp.MIN_TARGET_RS:,.0f} target)" if small and _tp.MIN_TARGET_RS > 0 else "") + ". "
                   "✅ = the latest BUY/SELL signal points the same way; those show the trade plan (entry, stop-loss, "
                   "targets, current price) and whether you can still enter. Ready-to-enter stocks are listed first.")
        a, b = st.columns(2)
        top_n = 5
        with a:
            st.markdown(f'<div class="fl-head in">🟢 Accumulation · best {min(top_n, len(acc_df))} of {len(acc_df)}</div>' +
                        watch_list(acc_df.head(top_n), True), unsafe_allow_html=True)
        with b:
            st.markdown(f'<div class="fl-head out">🔴 Distribution · best {min(top_n, len(dist_df))} of {len(dist_df)}</div>' +
                        watch_list(dist_df.head(top_n), False), unsafe_allow_html=True)

    st.fragment(run_every=LIVE_EVERY)(guard("Stocks worth watching")(watch_section))()

    # ---- today's signals
    st.subheader(f"🔔 Signals today ({nb + ns})")
    st.caption("For entry, stop-loss and targets as cards, and calls you can still enter, open "
               "**📋 Trade calls** at the top.")
    b_col, s_col = st.columns(2)
    for col, side, icon in [(b_col, "BUY", "🟢"), (s_col, "SELL", "🔴")]:
        with col:
            part = sig_feed[sig_feed["side"] == side].sort_values("time", ascending=False).head(15).copy()
            st.markdown(f"**{icon} {side} signals: {int((sig_feed['side'] == side).sum())}**")
            if part.empty:
                st.caption(f"No {side} signals in the latest session.")
            else:
                part["time"] = part["time"].dt.strftime("%H:%M")
                part["strength"] = part["strength"].map({"Strong": "⭐", "Normal": ""})
                show_table(part[["time", "symbol", "strength", "entry", "stop", "target1", "target2",
                                 "status"]], column_config={
                    "time": "Time", "symbol": "Stock", "strength": " ",
                    "entry": st.column_config.NumberColumn("Entry", format="₹%.2f"),
                    "stop": st.column_config.NumberColumn("SL", format="₹%.2f"),
                    "target1": st.column_config.NumberColumn("T1", format="₹%.2f"),
                    "target2": st.column_config.NumberColumn("T2", format="₹%.2f"),
                    "status": "Result"})

    with st.expander("How to read this"):
        st.markdown(
            "- **Net money flow**: rupee turnover weighted by where each bar closed in its range. "
            "Closing near the high counts as buying, near the low as selling.\n"
            "- **Score** (−100 to +100) blends net flow (50%), price vs VWAP (25%) and the direction of big "
            "prints (25%). Above +30 = accumulation, below −30 = distribution.\n"
            "- **Big print**: a bar whose volume is several times the recent normal, which is a footprint of "
            "large orders. Yahoo data cannot show *who* traded.\n"
            "- **Rel. volume**: today's volume vs the average of previous sessions up to the same time."
        )


def apply_live(tbl: pd.DataFrame, prices: dict, now: pd.Timestamp) -> pd.DataFrame:
    """Put live prices into the stock table and re-check each trade plan's entry status."""
    t = tbl.copy()
    flash = []
    for i_, r_ in t.iterrows():
        p_ = prices.get(r_["symbol"])
        if not p_:
            flash.append("")
            continue
        t.at[i_, "price"] = p_["ltp"]
        if p_.get("chg_pct") is not None:
            t.at[i_, "change_pct"] = p_["chg_pct"]
        if pd.notna(r_.get("plan_entry")) and r_.get("plan_time") is not None and not pd.isna(r_.get("plan_time")):
            st_, mv_ = entry_state(r_["plan_status"], r_["signal_side"], r_["plan_entry"], r_["plan_stop"],
                                   p_["ltp"], r_["plan_time"], now)
            t.at[i_, "plan_state"], t.at[i_, "plan_move"] = st_, mv_
        flash.append(flash_of(r_["symbol"], prices))
    return t.assign(flash=flash)


def signal_banner(last: dict | None, now_idx: int | None = None) -> None:
    """Coloured box with the latest signal. If now_idx is given, say NOW when it fired on that bar."""
    if not last:
        st.info("No BUY / SELL signal yet in this session.")
        return
    strong = " ⭐ Strong" if last["strength"] == "Strong" else ""
    when = "NOW" if now_idx is not None and last["idx"] == now_idx else f"at {last['time']:%H:%M}"
    text = f"**{last['side']}{strong}** {when} · ₹{last['price']:,.2f} · {last['reasons']}"
    if "entry" in last and last.get("entry") is not None:
        icon = STATUS_ICON.get(last["status"], "")
        text += (f"  \n**Entry ₹{last['entry']:,.2f}** · SL ₹{last['stop']:,.2f} · "
                 f"T1 ₹{last['target1']:,.2f} · T2 ₹{last['target2']:,.2f} "
                 f"(risk {last['risk_pct']:.1f}%) · {icon} {last['status']}")
    (st.success if last["side"] == "BUY" else st.error)(("🟢 " if last["side"] == "BUY" else "🔴 ") + text)


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def nse_key_map() -> dict[str, str]:
    """{symbol: Upstox instrument key} for every NSE cash-market stock; empty without an Upstox token."""
    token = config.get("UPSTOX_ANALYTICS_TOKEN")
    if not token:
        return {}
    try:
        from mfs.providers.upstox import UpstoxProvider
        return dict(UpstoxProvider(token).symbol_map())
    except Exception:
        return {}


def all_nse_symbols() -> list[str]:
    return sorted(nse_key_map())


def deep_dive_page() -> None:
    c1, c2 = st.columns([2, 1])
    extra = [x for x in all_nse_symbols() if x not in set(symbols)]
    options = list(symbols) + extra
    label = (f"Stock · type to search all {len(options):,} NSE stocks" if extra
             else "Stock · pick one or type any NSE symbol")
    try:
        sym = c1.selectbox(label, options, key="dd_sym", accept_new_options=True,
                           placeholder="Type a symbol, e.g. SUZLON")
    except TypeError:                       # older Streamlit without typing support
        sym = c1.selectbox(label, options, key="dd_sym")
    sym = (sym or (options[0] if options else "")).strip().upper().replace(".NS", "")
    if not sym:
        st.info("Type a stock symbol to begin.")
        return
    span = c2.radio("Show", ["Latest session", "All loaded history"], horizontal=True, key="dd_span")
    if live_feed is not None and sym in nse_key_map():
        live_feed.ensure({sym: nse_key_map()[sym]})          # stream this stock too, even outside the watchlist

    def _live_body() -> None:
        """Price, chart and signals: redrawn every second while live prices stream."""
        data = load([sym], interval, period)
        df = data.get(sym)
        if df is not None and not df.empty and live_feed is not None and LIVE_EVERY:
            st.caption("🟢 **Live chart**: the last candle moves with every trade, and a new candle starts "
                       "by itself each interval.")
        if df is None or df.empty:
            st.warning(f"No data for {sym}.")
            return
        ind = add_indicators(df, spike_mult=spike)
        blocks = obs_for(ind)
        s = summarize(sym, ind, sector_of(sym))
        data_caption(data)
        lp_ = live_prices().get(sym) if LIVE_EVERY else None
        if lp_ and lp_.get("ltp"):                       # big glowing live price while the market is open
            chg_ = lp_.get("chg_pct")
            chg_html = "" if chg_ is None else (
                f'<span class="{"mf-pos" if chg_ >= 0 else "mf-neg"}">{chg_:+.2f}%</span>')
            fl_ = flash_of(sym)
            st.markdown(f'<div class="ap-hero"><span class="lbl"><span class="live-dot"></span>LIVE</span>'
                        f'<span class="ltp live{" tick-" + fl_ if fl_ else ""}">₹{lp_["ltp"]:,.2f}</span>'
                        f'{chg_html}</div>', unsafe_allow_html=True)

        m = st.columns(3) + st.columns(3)
        m[0].metric("Price", f"₹{s['price']:,.2f}", f"{s['change_pct']:+.2f}%")
        m[1].metric("Bias", s["bias"], f"score {s['score']:+.0f}")
        m[2].metric("Net flow today", fmt_cr(s["net_flow_cr"]))
        m[3].metric("vs VWAP", f"{s['vwap_pos_pct']:+.2f}%")
        m[4].metric("Relative volume", f"{s['rvol']:.2f}x")
        m[5].metric("Fresh order blocks", sum(b.status == "fresh" for b in blocks))

        sigs = add_plans(ind, generate_signals(ind, blocks, sig_cfg), blocks)
        signal_banner(latest_signal(sigs, session_date=ind.index[-1].date()))

        if span == "Latest session":
            sess = last_session(ind)
            visible, start = sess, sess.index[0]
            shown = [b for b in blocks if b.invalidated_at is None or b.invalidated_at >= start]
        else:
            visible, start, shown = ind, None, blocks
        show_fig(price_chart(visible, shown, f"{sym} · {interval} bars", clip_start=start,
                             signals=sigs if show_signals else None), "dd_chart")

        st.subheader("BUY / SELL signals")
        vis_sigs = sigs[sigs["time"].isin(visible.index)].iloc[::-1].copy() if not sigs.empty else sigs
        if vis_sigs.empty:
            st.caption("No signals in this range with the current settings.")
        else:
            vis_sigs["time"] = vis_sigs["time"].dt.strftime("%d %b %H:%M")
            vis_sigs["side"] = vis_sigs["side"].map({"BUY": "🟢 BUY", "SELL": "🔴 SELL"})
            vis_sigs["status"] = [f"{STATUS_ICON.get(x, '')} {x}" for x in vis_sigs["status"]]
            vis_sigs["result_r"] = [None if pd.isna(r) else f"{r:+.1f}R" for r in vis_sigs["result_r"]]
            cols = ["time", "side", "strength", "entry", "stop", "target1", "target2", "risk_pct", "status",
                    "result_r", "reasons"]
            show_table(vis_sigs[cols], column_config={
                "entry": st.column_config.NumberColumn("Entry", format="₹%.2f"),
                "stop": st.column_config.NumberColumn("Stop-loss", format="₹%.2f"),
                "target1": st.column_config.NumberColumn("T1", format="₹%.2f"),
                "target2": st.column_config.NumberColumn("T2", format="₹%.2f"),
                "risk_pct": st.column_config.NumberColumn("Risk %", format="%.2f%%"),
                "status": "Result", "result_r": "R",
                "reasons": st.column_config.TextColumn("Why", width="large"),
            })
            done = sigs.dropna(subset=["result_r"])
            if not done.empty:
                wins = (done["result_r"] > 0).mean() * 100
                st.caption(f"Signals with a finished result: {len(done)} · winners {wins:.0f}% · "
                           f"average {done['result_r'].mean():+.2f}R · total {done['result_r'].sum():+.1f}R "
                           "(1R = the amount risked). Simulation only.")

        t1, t2 = st.columns(2)
        with t1:
            st.subheader("Order blocks")
            obf = blocks_to_frame(blocks).iloc[::-1].head(25)
            for col in ["start", "confirmed", "mitigated_at", "invalidated_at"]:
                obf[col] = pd.to_datetime(obf[col]).dt.strftime("%d %b %H:%M")
            show_table(obf, column_config={
                "top": st.column_config.NumberColumn(format="%.2f"),
                "bottom": st.column_config.NumberColumn(format="%.2f"),
                "strength": st.column_config.NumberColumn("Strength (ATR)", format="%.1f"),
                "vol_ratio": st.column_config.NumberColumn("Volume x", format="%.1f"),
            })
        with t2:
            st.subheader("Big prints")
            feed = big_prints_feed({sym: ind}, limit=25)
            if feed.empty:
                st.caption("None in the latest session.")
            else:
                feed["time"] = feed["time"].dt.strftime("%H:%M")
                show_table(feed.drop(columns=["symbol"]))


    # --- replay controls (callbacks run before the rerun)

    st.fragment(run_every=LIVE_EVERY)(guard("Stock deep dive")(_live_body))()


def _set_idx(i: int) -> None:
    st.session_state.rp_idx = i
    st.session_state.playing = False


def _step(d: int, n: int) -> None:
    st.session_state.rp_idx = int(min(max(st.session_state.get("rp_idx", 0) + d, 0), n - 1))
    st.session_state.playing = False


def _toggle() -> None:
    st.session_state.playing = not st.session_state.get("playing", False)


def replay_page() -> None:
    st.title("Replay & backtest")
    t_stock, t_race = st.tabs(["🎬 Stock replay", "🏁 Sector race"])
    with t_race:
        sector_race_tab()
    with t_stock:
        stock_replay()


@guard("Sector race")
def sector_race_tab() -> None:
    data = load(symbols, interval, period)
    if not data:
        st.warning("No data returned. Check your internet connection and try again.")
        return
    inds = {s_: add_indicators(d_, spike_mult=spike) for s_, d_ in data.items()}
    days = sorted({t.date() for i_ in inds.values() for t in i_.index})
    day = st.selectbox("Session", days[::-1], format_func=lambda d: d.strftime("%a %d %b %Y"), key="race_day")
    frames = sector_race_frames(inds, sector_of, day=day)
    show_html(sector_race_html(frames), height=60 + max(1, len(frames["series"])) * 33 + 20)
    st.caption("Replays the session bar by bar: each sector's running net money flow. Use it to study when "
               "the money came in or went out. Drag the slider to jump to any time.")


@guard("Stock replay")
def stock_replay() -> None:
    st.caption("Step through a past session bar by bar. Order blocks are detected only from bars seen so far, "
               "so there is no look-ahead.")
    c1, c2 = st.columns(2)
    sym = c1.selectbox("Stock", symbols, key="rp_sym")
    data = load([sym], interval, period)
    df = data.get(sym)
    if df is None or df.empty:
        st.warning(f"No data for {sym}.")
        return
    ind = add_indicators(df, spike_mult=spike)
    days = sorted(set(ind.index.date))
    day = c2.selectbox("Session", days[::-1], format_func=lambda d: d.strftime("%a %d %b %Y"), key="rp_day")
    day_pos = np.nonzero(np.asarray(ind.index.date) == day)[0]
    n = len(day_pos)
    if n < 2:
        st.info("Not enough bars in that session.")
        return

    ss = st.session_state
    ss.setdefault("playing", False)
    if ss.get("rp_key") != (sym, day, interval):
        ss.rp_key = (sym, day, interval)
        ss.rp_idx = 0
        ss.playing = False
    ss.rp_idx = int(min(ss.get("rp_idx", 0), n - 1))

    b = st.columns([1, 1, 1, 1, 1, 2])
    b[0].button("⏮ Start", on_click=_set_idx, args=(0,))
    b[1].button("◀ Step", on_click=_step, args=(-1, n))
    b[2].button("⏸ Pause" if ss.playing else "▶ Play", on_click=_toggle)
    b[3].button("Step ▶", on_click=_step, args=(1, n))
    b[4].button("End ⏭", on_click=_set_idx, args=(n - 1,))
    speed = b[5].select_slider("Speed (seconds per bar)", [2.0, 1.0, 0.5, 0.3], value=1.0, key="rp_speed")

    @st.fragment(run_every=speed if ss.playing else None)
    @guard("Replay")
    def viewer() -> None:
        if ss.playing:
            if ss.rp_idx >= n - 1:
                ss.playing = False
                st.rerun()
            ss.rp_idx += 1
        idx = st.slider("Bar", min_value=0, max_value=n - 1, key="rp_idx")
        cut = int(day_pos[idx])
        hist = ind.iloc[:cut + 1]
        day_start = ind.index[day_pos[0]]
        visible = hist[hist.index >= day_start]
        blocks = obs_for(hist)
        shown = [x for x in blocks if x.invalidated_at is None or x.invalidated_at >= day_start]
        s = summarize(sym, hist, sector_of(sym))
        m = st.columns(5)
        m[0].metric("Time", f"{visible.index[-1]:%H:%M}")
        m[1].metric("Price", f"₹{s['price']:,.2f}", f"{s['change_pct']:+.2f}%")
        m[2].metric("Net flow so far", fmt_cr(s["net_flow_cr"]))
        m[3].metric("Bias", s["bias"], f"score {s['score']:+.0f}")
        m[4].metric("Active order blocks", sum(x.invalidated_at is None for x in blocks))
        sigs = add_plans(hist, generate_signals(hist, blocks, sig_cfg), blocks)
        signal_banner(latest_signal(sigs, session_date=day), now_idx=cut)
        show_fig(price_chart(visible, shown, f"{sym} replay · {day:%d %b %Y}", clip_start=day_start, height=640,
                             signals=sigs if show_signals else None), "rp_chart")

    viewer()

    st.divider()
    st.subheader("Order block retest backtest")
    st.caption("Enter when price returns to a confirmed order block, stop beyond the zone, target at a reward:risk "
               "multiple. Results are in R (1R = the amount risked). Educational simulation only.")
    p = st.columns(5)
    rr = p[0].number_input("Reward : risk", 0.5, 10.0, 2.0, 0.5)
    buf = p[1].number_input("Stop buffer (ATR)", 0.0, 2.0, 0.1, 0.05)
    min_str = p[2].number_input("Min OB strength (ATR)", 0.0, 5.0, 0.0, 0.25)
    intraday = p[3].checkbox("Exit by session close", value=True)
    scope = p[4].radio("Run on", ["This stock", "All selected"], key="bt_scope")
    cfg = BacktestConfig(rr=rr, stop_buffer_atr=buf, min_strength=min_str, intraday=intraday)

    if st.button("Run backtest", type="primary"):
        universe = [sym] if scope == "This stock" else symbols
        all_data = data if scope == "This stock" else load(universe, interval, period)
        parts = []
        with st.spinner(f"Simulating {len(all_data)} stock(s)…"):
            for s_, d_ in all_data.items():
                parts.append(backtest_order_blocks(d_, obs_for(d_), cfg, symbol=s_))
        parts = [x for x in parts if not x.empty]
        ss.bt = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()

    trades = ss.get("bt")
    if trades is not None:
        stats = summarize_trades(trades)
        k = st.columns(6)
        k[0].metric("Trades", stats["trades"])
        k[1].metric("Win rate", f"{stats['win_rate']:.1f}%")
        k[2].metric("Avg R", f"{stats['avg_r']:+.2f}")
        k[3].metric("Total R", f"{stats['total_r']:+.1f}")
        pf = stats["profit_factor"]
        k[4].metric("Profit factor", "∞" if pf == float("inf") else f"{pf:.2f}")
        k[5].metric("Max drawdown", f"{stats['max_drawdown_r']:.1f} R")
        if not trades.empty:
            eq = equity_curve(trades)
            eq_col = GREEN if eq.iloc[-1] >= 0 else RED
            fig = go.Figure(go.Scatter(
                x=eq.index.tz_convert(IST).tz_localize(None), y=eq.values, mode="lines+markers", name="Total R",
                line=dict(color=eq_col, width=2.4, shape="hv"), marker=dict(size=5, color=eq_col),
                fill="tozeroy", fillcolor=rgba(eq_col, 0.14), hovertemplate="%{x|%d %b %H:%M}<br><b>%{y:+.1f} R</b>"
                                                                            "<extra></extra>"))
            fig.add_hline(y=0, line=dict(color="rgba(235,235,245,.3)", width=1, dash="dot"))
            fig.update_layout(height=320, margin=dict(l=8, r=8, t=44, b=8), hovermode="x",
                              title="<b>Running total</b>, in R")
            fig.update_yaxes(ticksuffix=" R", tickformat="+.0f")
            show_fig(fig, "equity")
            tv = trades.sort_values("entry_time", ascending=False).copy()
            for col in ["ob_time", "entry_time", "exit_time"]:
                tv[col] = tv[col].dt.strftime("%d %b %H:%M")
            show_table(tv, column_config={c: st.column_config.NumberColumn(format="%.2f")
                                          for c in ["entry", "stop", "target", "exit", "r"]})


@st.cache_data(ttl=600, show_spinner=False)
def fetch_news(symbols: tuple[str, ...], source_key: str) -> tuple[dict, str]:
    feed = NewsFeed()
    try:
        return feed.get(list(symbols)), feed.last_error
    except Exception as e:  # never break the calls page because of news
        return {}, f"news unavailable ({type(e).__name__})"


def calls_page() -> None:
    st.title("📋 Trade calls")
    st.caption("Your own trade ideas from the signals: entry, stop-loss, targets, exit rule, live result and the "
               "latest news. Scans the full alert list (about 70 stocks). Personal simulation only, not "
               "investment advice. Sharing calls with others needs SEBI registration.")
    c = st.columns(4)
    max_px = c[0].number_input("Max price (₹)", min_value=10, max_value=100000, step=50,
                               value=int(float(config.get("ALERT_MAX_PRICE") or 1000)), key="calls_px")
    strong_only = c[1].toggle("Strong signals only", value=True, key="calls_strong")
    side = c[2].selectbox("Side", ["All", "BUY", "SELL"], key="calls_side")
    show_news = c[3].toggle("Show news", value=True, key="calls_news")

    data = load(ALERT_SYMBOLS, interval, period)
    if not data:
        st.warning("No data returned. Check your internet connection and try again.")
        return
    analysed = {}
    for sym_, df_ in data.items():
        ind_ = add_indicators(df_, spike_mult=spike)
        blocks_ = obs_for(ind_)
        raw_ = generate_signals(ind_, blocks_, sig_cfg)
        analysed[sym_] = {"ind": ind_, "blocks": blocks_, "raw": raw_, "signals": add_plans(ind_, raw_, blocks_)}
    news, news_err = {}, ""
    if show_news:
        with_sigs = tuple(sorted(s_ for s_, d_ in analysed.items() if not d_["signals"].empty))
        if with_sigs:
            news, news_err = fetch_news(with_sigs, "upstox" if config.get("UPSTOX_ANALYTICS_TOKEN") else "yahoo")
    def current_calls():
        """Calls priced with the live feed when it is streaming (cheap: no data is fetched)."""
        now_ = pd.Timestamp.now(tz=IST)
        c_ = build_calls(analysed, max_price=max_px, strong_only=strong_only, news=news, now=now_,
                         live_prices=live_feed.ltp() if live_feed is not None else None)
        return (c_ if side == "All" else c_[c_["side"] == side]), now_

    calls, now = current_calls()
    n_ready = int((calls["entry_state"] == "ready").sum()) if not calls.empty else 0
    tab_ready, tab_today, tab_bt = st.tabs([f"🟢 Ready to enter ({n_ready})", "📋 Today's calls", "📊 Backtest"])
    def _ready_live() -> None:
        c_, now_ = current_calls()
        ready_tab(analysed, data, c_, news, now_)

    def _today_live() -> None:
        c_, now_ = current_calls()
        calls_today(analysed, data, c_, news, news_err, show_news, now_)

    # these two parts redraw every second while live prices stream; the rest of the page stays put
    with tab_ready:
        st.fragment(run_every=LIVE_EVERY)(guard("Ready to enter")(_ready_live))()
    with tab_today:
        st.fragment(run_every=LIVE_EVERY)(guard("Today's calls")(_today_live))()
    with tab_bt:
        backtest_tab(analysed, data, max_px, strong_only, side)


CARD_CSS = """
<style>
.mf-strip{display:flex;flex-wrap:wrap;gap:10px;margin:6px 0 14px}
.mf-stat{flex:1 1 120px;background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.08);
  border-radius:12px;padding:10px 14px}
.mf-stat .k{font-size:.78rem;opacity:.7}.mf-stat .v{font-size:1.45rem;font-weight:700;margin-top:2px}
.mf-pos{color:#30d158}.mf-neg{color:#ff453a}
.mf-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.mf-side{font-weight:800;font-size:.8rem;padding:3px 10px;border-radius:999px;letter-spacing:.5px}
.mf-buy{background:rgba(48,209,88,.18);color:#4be07a;border:1px solid rgba(48,209,88,.5)}
.mf-sell{background:rgba(255,69,58,.16);color:#ff6961;border:1px solid rgba(255,69,58,.5)}
.mf-sym{font-size:1.35rem;font-weight:800}
.mf-time{opacity:.65;font-size:.85rem}
.mf-badge{margin-left:auto;font-size:.8rem;font-weight:700;padding:3px 10px;border-radius:8px;
  background:rgba(255,255,255,.07)}
.mf-b-win{background:rgba(48,209,88,.2);color:#4be07a}.mf-b-loss{background:rgba(255,69,58,.2);color:#ff6961}
.mf-b-open{background:rgba(10,132,255,.18);color:#64d2ff}
.mf-bar{position:relative;height:8px;border-radius:6px;margin:16px 4px 6px;
  background:linear-gradient(90deg,rgba(255,69,58,.55) 0%,rgba(255,69,58,.25) 33.3%,
  rgba(48,209,88,.25) 33.3%,rgba(48,209,88,.6) 100%)}
.mf-tick{position:absolute;top:-4px;width:2px;height:16px;background:rgba(255,255,255,.55)}
.mf-now{position:absolute;top:-6px;width:20px;height:20px;margin-left:-10px;border-radius:50%;
  background:#fff;border:3px solid #0a84ff;box-shadow:0 0 0 3px rgba(10,132,255,.25)}
.mf-levels{display:grid;grid-template-columns:repeat(auto-fit,minmax(78px,1fr));gap:6px;margin-top:10px}
.mf-lv{border-radius:10px;padding:6px 4px;background:rgba(255,255,255,.04);text-align:center;min-width:0}
.mf-lv .k{font-size:.72rem;opacity:.75;white-space:nowrap}.mf-lv .v{font-weight:700;font-size:.92rem;white-space:nowrap}
.mf-lv.sl{border:1px solid rgba(255,69,58,.45)}.mf-lv.en{border:1px solid rgba(255,255,255,.35)}
.mf-lv.t{border:1px solid rgba(48,209,88,.45)}
.mf-meta{font-size:.82rem;opacity:.8;margin-top:8px}
.mf-why{font-size:.82rem;opacity:.75;margin-top:4px}
.mf-news{font-size:.84rem;margin-top:8px;padding:8px 10px;border-radius:10px;background:rgba(255,255,255,.035)}
.mf-news a{text-decoration:none}
.mf-price{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin-top:10px}
.mf-price .lbl{font-size:.75rem;opacity:.65;text-transform:uppercase;letter-spacing:.6px}
.mf-price .ltp{font-size:1.35rem;font-weight:800;border-radius:6px;padding:0 4px;margin-left:-4px}
.tick-up{animation:tkUp 1.6s ease-out}.tick-down{animation:tkDn 1.6s ease-out}
@keyframes tkUp{0%{background:rgba(48,209,88,.6);color:#fff}100%{background:transparent}}
@keyframes tkDn{0%{background:rgba(255,69,58,.6);color:#fff}100%{background:transparent}}
.live-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#30d158;margin-right:5px;
  vertical-align:middle;box-shadow:0 0 0 0 rgba(48,209,88,.7);animation:lvPulse 1.6s infinite}
@keyframes lvPulse{0%{box-shadow:0 0 0 0 rgba(48,209,88,.6)}70%{box-shadow:0 0 0 7px rgba(48,209,88,0)}100%{box-shadow:0 0 0 0 rgba(48,209,88,0)}}
.mf-price span:last-child{font-size:.85rem;font-weight:600}
.mf-ready{margin-top:10px;padding:8px 12px;border-radius:10px;font-weight:800;font-size:.9rem;
  background:rgba(48,209,88,.22);border:1px solid rgba(48,209,88,.7);color:#7ee89a;
  animation:mfpulse 2s ease-in-out infinite}
@keyframes mfpulse{0%,100%{box-shadow:0 0 0 0 rgba(48,209,88,.0)}50%{box-shadow:0 0 0 4px rgba(48,209,88,.25)}}
.mf-state{margin-top:10px;padding:6px 12px;border-radius:10px;font-size:.85rem;font-weight:600;
  background:rgba(255,159,10,.12);border:1px solid rgba(255,159,10,.4);color:#ffb340}
</style>
"""


def _stat(k, v, cls=""):
    return f'<div class="mf-stat"><div class="k">{k}</div><div class="v {cls}">{v}</div></div>'


def call_card_html(c, last_price, now, flash: str = "") -> str:
    """HTML for one call: side, stock, result badge, stop-loss→target bar, levels, news."""
    e = htmllib.escape
    buy = c["side"] == "BUY"
    status = str(c["status"])
    res = c["result_r"]
    done = pd.notna(res)
    if status.startswith("T") or (done and res > 0):
        bcls = "mf-b-win"
    elif status == "stop hit" or (done and res < 0):
        bcls = "mf-b-loss"
    elif status in ("open", "T1 hit"):
        bcls = "mf-b-open"
    else:
        bcls = ""
    badge = f"{STATUS_ICON.get(status, '')} {e(status)}" + (f" · {res:+.1f}R" if done else "")
    # position on the bar: SL = 0%, entry = 33%, T1 = 67%, T2 = 100% (same for BUY and SELL)
    price = float(c["exit_price"]) if done and pd.notna(c["exit_price"]) else float(last_price)
    span = float(c["target2"] - c["stop"])
    pos = 0.5 if span == 0 else (price - float(c["stop"])) / span
    pos = min(max(pos, 0.0), 1.0) * 100
    star = " · ⭐ Strong" if c["strength"] == "Strong" else ""
    news_html = ""
    if c["headline"]:
        link = f' · <a href="{e(c["headline_link"])}" target="_blank">read ↗</a>' if c["headline_link"] else ""
        news_html = (f'<div class="mf-news">📰 {e(c["headline"])} '
                     f'<span style="opacity:.6">({e(age_text(c["headline_time"], now))})</span>{link}</div>')
    now_label = "exit" if done else "now"
    ltp = float(last_price)
    diff = ltp - float(c["entry"])
    mv = c.get("move_r")
    mv_txt = "" if mv is None or pd.isna(mv) else f" · {mv:+.1f}R {'in favour' if mv >= 0 else 'against'}"
    good = (mv is not None and not pd.isna(mv) and mv >= 0)
    live_lbl = '<span class="live-dot"></span>LIVE' if LIVE_EVERY else "Now"
    price_row = (f'<div class="mf-price"><span class="lbl">{live_lbl}</span><span class="ltp{" live" if LIVE_EVERY else ""}{" tick-" + flash if flash else ""}">₹{ltp:,.2f}</span>'
                 f'<span class="{"mf-pos" if good else "mf-neg"}">{diff:+,.2f} vs entry{mv_txt}</span></div>')
    state = c.get("entry_state") or ""
    banner = ""
    if state == "ready":
        banner = (f'<div class="mf-ready">🟢 READY TO ENTER · {"buy" if buy else "sell"} near '
                  f'₹{c["entry"]:,.2f} · SL ₹{c["stop"]:,.2f}</div>')
    elif state in ("moved", "near_stop", "stale", "running"):
        banner = f'<div class="mf-state">{e(ENTRY_STATES[state])}</div>'
    return f"""
<div class="mf-head">
  <span class="mf-side {'mf-buy' if buy else 'mf-sell'}">{'▲ BUY' if buy else '▼ SELL'}</span>
  <span class="mf-sym">{e(c['symbol'])}</span>
  <span class="mf-time">{c['time']:%H:%M}{star}</span>
  <span class="mf-badge {bcls}">{badge}</span>
</div>
{banner}{price_row}
<div class="mf-bar" title="Stop-loss → Entry → Target 1 → Target 2">
  <div class="mf-tick" style="left:33.3%"></div><div class="mf-tick" style="left:66.6%"></div>
  <div class="mf-now" style="left:{pos:.1f}%" title="{now_label} ₹{price:,.2f}"></div>
</div>
<div class="mf-levels">
  <div class="mf-lv sl"><div class="k">🛑 SL</div><div class="v">₹{c['stop']:,.2f}</div></div>
  <div class="mf-lv en"><div class="k">Entry</div><div class="v">₹{c['entry']:,.2f}</div></div>
  <div class="mf-lv t"><div class="k">🎯 T1</div><div class="v">₹{c['target1']:,.2f}</div></div>
  <div class="mf-lv t"><div class="k">🎯 T2</div><div class="v">₹{c['target2']:,.2f}</div></div>
</div>
<div class="mf-meta">Risk {c['risk_pct']:.2f}%{f" · usually moves ~₹{c['day_range']:,.1f}/day" if pd.notna(c.get('day_range')) else ""}{f" · closed at ₹{price:,.2f}" if done else ""}</div>
<div class="mf-why">Why: {e(str(c['reasons']))}</div>
{news_html}
"""


def card_grid(calls, analysed, news, now, key: str) -> None:
    """Calls as cards, two per row, each with news and chart buttons."""
    prices_ = live_prices()
    cols = st.columns(2)
    for n, (i, c_) in enumerate(calls.iterrows()):
        d_ = analysed[c_["symbol"]]
        with cols[n % 2].container(border=True):
            lp_ = c_["last_price"] if pd.notna(c_.get("last_price")) else d_["ind"]["close"].iloc[-1]
            st.markdown(call_card_html(c_, lp_, now, flash_of(c_["symbol"], prices_)), unsafe_allow_html=True)
            b1, b2 = st.columns(2)
            items = news.get(c_["symbol"], [])[:5]
            with b1.popover(f"📰 News ({len(items)})"):
                if not items:
                    st.caption("No recent news found.")
                for n_ in items:
                    link = f" · [read]({n_['link']})" if n_.get("link") else ""
                    st.markdown(f"**{n_['heading']}**  \n<small>{age_text(n_['time'], now)}{link}</small>",
                                unsafe_allow_html=True)
            if b2.toggle("📈 Chart", key=f"{key}_chart_{i}"):
                sess = last_session(d_["ind"])
                one = d_["signals"][d_["signals"]["time"] == c_["time"]]
                show_fig(price_chart(sess, [x for x in d_["blocks"] if x.invalidated_at is None
                                            or x.invalidated_at >= sess.index[0]],
                                     f"{c_['symbol']} · {interval}", clip_start=sess.index[0], height=420,
                                     signals=one), f"{key}_fig_{i}")


def ready_tab(analysed, data, calls, news, now) -> None:
    st.markdown(CARD_CSS, unsafe_allow_html=True)
    ready = calls[calls["entry_state"] == "ready"] if not calls.empty else calls
    live = now.weekday() < 5 and dtime(9, 15) <= now.time() <= dtime(15, 20)
    if not live:
        nxt = now + pd.Timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += pd.Timedelta(days=1)
        when = "today" if now.weekday() < 5 and now.time() < dtime(9, 15) else f"{nxt:%a %d %b}"
        st.info(f"🌙 Market closed. Calls that are ready to enter show here between 9:15 and 15:20 IST "
                f"(next session: {when}), and the page refreshes by itself. See **📋 Today's calls** for the "
                "last session.")
    st.caption(f"🟢 **Ready to enter** = a Strong call from the last {READY_MAX_AGE_MIN} minutes, still open, with "
               f"the price within {READY_MAX_MOVE_R:.1f}R above the entry (or up to {abs(READY_MIN_MOVE_R):.1f}R "
               "below it, which is a better price) and before 15:20. If the price has run further, don't chase it.")
    if ready.empty:
        if live:
            st.success("Nothing ready to enter right now. This page checks again every couple of minutes.")
    else:
        st.markdown(f"### 🟢 {len(ready)} call{'s' if len(ready) != 1 else ''} ready to enter")
        card_grid(ready, analysed, news, now, key="ready")

    others = calls[calls["entry_state"].isin(["moved", "near_stop", "stale", "running"])] if not calls.empty \
        else calls
    if not others.empty:
        st.markdown("#### Other open calls (don't enter now)")
        v = others.copy()
        v["time"] = v["time"].dt.strftime("%H:%M")
        v["call"] = [("🟢 " if s_ == "BUY" else "🔴 ") + s_ for s_ in v["side"]]
        v["state"] = [ENTRY_STATES.get(x, x) for x in v["entry_state"]]
        show_table(v[["time", "symbol", "call", "last_price", "entry", "stop", "target1", "target2", "move_r",
                      "state"]], column_config={
            "time": "Time", "symbol": "Stock", "call": "Call",
            "last_price": st.column_config.NumberColumn("Now", format="₹%.2f"),
            "entry": st.column_config.NumberColumn("Entry", format="₹%.2f"),
            "stop": st.column_config.NumberColumn("Stop-loss", format="₹%.2f"),
            "target1": st.column_config.NumberColumn("T1", format="₹%.2f"),
            "target2": st.column_config.NumberColumn("T2", format="₹%.2f"),
            "move_r": st.column_config.NumberColumn("Moved", format="%+.1fR"),
            "state": "Status"})


def calls_today(analysed, data, calls, news, news_err, show_news, now) -> None:
    data_caption(data)
    if show_news:
        got = sum(1 for v in news.values() if v)
        st.caption(f"📰 News found for {got} stock(s)" + (f" · {news_err}, Yahoo used as backup" if news_err else ""))

    st.markdown(CARD_CSS, unsafe_allow_html=True)
    sc = scorecard(calls)
    wr = "—" if sc["win_rate"] is None else f"{sc['win_rate']:.0f}%"
    tot_cls = "mf-pos" if sc["total_r"] > 0 else "mf-neg" if sc["total_r"] < 0 else ""
    st.markdown('<div class="mf-strip">' + "".join([
        _stat("Calls", sc["calls"]), _stat("⏳ Open", sc["open"]),
        _stat("🎯 Target hit", sc["targets"], "mf-pos"), _stat("🛑 Stop hit", sc["stops"], "mf-neg"),
        _stat("Win rate", wr), _stat("Total", f"{sc['total_r']:+.1f}R", tot_cls)]) + "</div>",
        unsafe_allow_html=True)

    if calls.empty:
        st.info("No calls in this session with the current filters.")
        return

    c1, c2 = st.columns([2, 1])
    order = c1.radio("Sort", ["Newest", "Open first", "Best result", "Worst result"], horizontal=True,
                     key="calls_sort", label_visibility="collapsed")
    layout = c2.radio("View", ["🃏 Cards", "📋 Table"], horizontal=True, key="calls_view",
                      label_visibility="collapsed")
    if order == "Open first":
        calls = calls.assign(_o=~calls["status"].isin(["open", "T1 hit"])).sort_values(
            ["_o", "time"], ascending=[True, False]).drop(columns="_o")
    elif order == "Best result":
        calls = calls.sort_values("result_r", ascending=False, na_position="last")
    elif order == "Worst result":
        calls = calls.sort_values("result_r", ascending=True, na_position="last")

    if layout == "📋 Table":
        view = calls.copy()
        view["call"] = [("🟢 " if s_ == "BUY" else "🔴 ") + s_ for s_ in view["side"]]
        view["time"] = view["time"].dt.strftime("%H:%M")
        view["status"] = [f"{STATUS_ICON.get(x, '')} {x}" for x in view["status"]]
        show_table(view[["time", "symbol", "call", "entry", "stop", "target1", "target2", "risk_pct", "status",
                         "result_r", "headline", "headline_link"]],
                   column_config={
                       "time": "Time", "symbol": "Stock", "call": "Call",
                       "entry": st.column_config.NumberColumn("Entry", format="₹%.2f"),
                       "stop": st.column_config.NumberColumn("Stop-loss", format="₹%.2f"),
                       "target1": st.column_config.NumberColumn("Target 1", format="₹%.2f"),
                       "target2": st.column_config.NumberColumn("Target 2", format="₹%.2f"),
                       "risk_pct": st.column_config.NumberColumn("Risk %", format="%.2f%%"),
                       "status": "Result", "result_r": st.column_config.NumberColumn("R", format="%+.1f"),
                       "headline": st.column_config.TextColumn("Latest news", width="large"),
                       "headline_link": st.column_config.LinkColumn("Article", display_text="open"),
                   })
    else:
        shown = calls.head(24)
        card_grid(shown, analysed, news, now, key="today")
        if len(calls) > len(shown):
            st.caption(f"Showing {len(shown)} of {len(calls)} calls. Switch to 📋 Table to see all.")
    st.caption("The bar runs from the 🛑 stop-loss (left) through the entry and Target 1 to Target 2 (right); the "
               "dot is the latest price, or the exit price once the trade is closed. Exit rule: at the stop-loss, "
               "at Target 2, or at 15:20 IST; after Target 1, move the stop-loss to the entry price. "
               "1R = the amount risked. Personal simulation only, not investment advice.")


@guard("Target comparison")
def target_comparison(analysed, max_px, strong_only, side) -> None:
    """Same signals, different minimum targets: which one worked best?"""
    cur = float(_tp.MIN_TARGET_RS)
    targets = sorted({0.0, 3.0, 5.0, 10.0, cur})
    # 4 extra backtests: reuse the last result until a new candle arrives or a setting changes
    newest = max((d["ind"].index[-1] for d in analysed.values() if len(d["ind"])), default=None)
    ck = (tuple(targets), max_px, strong_only, side, interval, period, spike, len(analysed), str(newest),
          tuple(sorted(vars(sig_cfg).items())) if hasattr(sig_cfg, "__dict__") else str(sig_cfg))
    hit = st.session_state.get("_cmp_cache")
    if hit and hit[0] == ck:
        cmp_ = hit[1]
    else:
        with st.spinner("Comparing targets…"):
            cmp_ = compare_targets(analysed, targets, max_price=max_px, strong_only=strong_only,
                                   side=None if side == "All" else side)
        st.session_state["_cmp_cache"] = (ck, cmp_)
    if cmp_.empty:
        return
    e = htmllib.escape
    # (label, column, format, which is better: "high" / "low" / None)
    spec = [("Calls", "calls", lambda v: f"{v:.0f}", None),
            ("Win rate", "win_rate", lambda v: "—" if pd.isna(v) else f"{v:.0f}%", "high"),
            ("Total", "total_r", lambda v: f"{v:+.1f}R", "high"),
            ("Average per call", "avg_r", lambda v: "—" if pd.isna(v) else f"{v:+.2f}R", "high"),
            ("₹ per share (all calls)", "rupees", lambda v: f"{'+' if v >= 0 else '−'}₹{abs(v):,.0f}", "high"),
            ("Biggest drop", "max_dd_r", lambda v: f"{v:.1f}R", "low"),
            ("Worst day", "worst_day", lambda v: "—" if pd.isna(v) else f"{v:+.1f}R", "high")]
    valid = cmp_[cmp_["calls"] > 0]
    head = "".join(
        f'<th class="{"cur" if t == cur else ""}">{"Plain 1R/2R<br><small>all stocks</small>" if t == 0 else f"₹{t:g} min<br><small>moves ≥ ₹{2 * t:g}/day</small>"}'
        f'{"<br><span class=tag>your setting</span>" if t == cur else ""}</th>' for t in cmp_["target"])
    body = ""
    for label, col, fmt, better in spec:
        best = None
        if better and len(valid) > 1 and valid[col].notna().any():
            best = valid[col].max() if better == "high" else valid[col].min()
        cells = ""
        for _, r in cmp_.iterrows():
            v = r[col]
            cls = ["cur"] if r["target"] == cur else []
            if best is not None and r["calls"] > 0 and pd.notna(v) and v == best:
                cls.append("best")
            cells += f'<td class="{" ".join(cls)}">{e(fmt(v))}</td>'
        body += f"<tr><th>{e(label)}</th>{cells}</tr>"
    st.markdown("""<style>
.cmp{width:100%;border-collapse:separate;border-spacing:0;margin:6px 0 4px;font-size:.92rem}
.cmp th,.cmp td{padding:9px 10px;text-align:center;border-bottom:1px solid rgba(255,255,255,.07)}
.cmp tr th:first-child{text-align:left;font-weight:600;opacity:.85}
.cmp thead th{font-weight:800;vertical-align:bottom}
.cmp small{opacity:.6;font-weight:500}
.cmp .cur{background:rgba(10,132,255,.09)}
.cmp td.best{color:#4be07a;font-weight:800}
.cmp .tag{display:inline-block;margin-top:4px;font-size:.68rem;padding:1px 7px;border-radius:6px;
  background:rgba(10,132,255,.25);color:#64d2ff}
.cmpwrap{overflow-x:auto;border:1px solid rgba(255,255,255,.08);border-radius:12px;padding:4px 6px}
</style>""" + f'<div class="cmpwrap"><table class="cmp"><thead><tr><th></th>{head}</tr></thead>'
                f"<tbody>{body}</tbody></table></div>", unsafe_allow_html=True)
    if len(valid):
        pick = valid.sort_values(["avg_r", "win_rate"], ascending=False).iloc[0]
        tip = (f"Best average per call here: **₹{pick['target']:g} minimum target**"
               if pick["target"] > 0 else "Best average per call here: **plain 1R/2R**")
        same = " (that's your current setting)" if pick["target"] == cur else \
            " · change **🎯 Minimum target T1 (₹)** in the sidebar to use it"
        st.caption(f"🎯 {tip}{same}. Green = best in each row. ₹ per share = total profit if you traded 1 share "
                   "on every call. Brokerage, taxes and slippage are not included, and a few sessions are a "
                   "small test: check with **1mo** history before trusting a setting.")


@guard("Backtest")
def backtest_tab(analysed, data, max_px, strong_only, side) -> None:
    sessions = len({t.date() for d in analysed.values() for t in d["ind"].index})
    st.markdown(f"#### How these calls did over the last **{sessions} sessions**")
    st.caption("Same rules as today's calls, run on every loaded day. For a longer test, set "
               "**History to load → 1mo** in the sidebar. Brokerage, taxes and slippage are not included; "
               "past results don't promise future ones.")
    bt = backtest_calls(analysed, max_price=max_px, strong_only=strong_only)
    if side != "All":
        bt = bt[bt["side"] == side]
    if bt.empty:
        st.info("No calls in the loaded history with these filters.")
        return
    stats = backtest_stats(bt)
    days = backtest_by_day(bt)
    target_comparison(analysed, max_px, strong_only, side)
    m = st.columns(3) + st.columns(3)
    m[0].metric("Total", f"{stats['total_r']:+.1f} R")
    m[1].metric("Win rate", "—" if stats["win_rate"] is None else f"{stats['win_rate']:.0f}%")
    m[2].metric("Avg per call", "—" if stats["avg_r"] is None else f"{stats['avg_r']:+.2f} R")
    m[3].metric("Calls", stats["calls"])
    m[4].metric("Sessions", stats["sessions"])
    m[5].metric("Biggest drop", f"{stats['max_dd_r']:.1f} R",
                help="Largest fall of the running total from its high point")

    done = bt.dropna(subset=["result_r"]).sort_values("time")
    fig = go.Figure()
    day_x = [f"{d:%d %b}" for d in days["date"]]
    fig.add_bar(x=day_x, y=days["total_r"], name="R per day",
                marker=dict(color=[rgba(GREEN if v >= 0 else RED, 0.7) for v in days["total_r"]],
                            line=dict(width=0), cornerradius=4),
                hovertemplate="%{y:+.1f} R")
    fig.add_scatter(x=day_x, y=days["cum_r"], name="Running total", mode="lines+markers",
                    line=dict(width=2.6, color="#0a84ff", shape="spline", smoothing=0.4),
                    marker=dict(size=6, color="#0a84ff", line=dict(width=1.5, color="#000000")),
                    hovertemplate="%{y:+.1f} R")
    fig.add_hline(y=0, line=dict(color="rgba(235,235,245,.3)", width=1))
    fig.update_layout(height=360, margin=dict(l=8, r=8, t=64, b=8), hovermode="x unified",
                      title="<b>Result per day</b> (bars) and running total (line), in R",
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0, xanchor="left"))
    fig.update_yaxes(ticksuffix=" R", tickformat="+.0f")
    show_fig(fig, "bt_equity")

    a, b = st.columns([3, 2])
    with a:
        st.markdown("**Day by day**")
        dv = days.copy()
        dv["date"] = [f"{d:%a %d %b}" for d in dv["date"]]
        dv["win_rate"] = [None if pd.isna(w) else f"{w:.0f}%" for w in dv["win_rate"]]
        show_table(dv.iloc[::-1], column_config={
            "date": "Day", "calls": "Calls", "targets": "🎯 Target", "stops": "🛑 Stop", "other": "Other",
            "total_r": st.column_config.NumberColumn("R", format="%+.1f"), "win_rate": "Win rate",
            "cum_r": st.column_config.NumberColumn("Running R", format="%+.1f")})
    with b:
        st.markdown("**BUY vs SELL**")
        rows = [{"Side": ("🟢 " if k == "BUY" else "🔴 ") + k, "Calls": v["calls"], "R": f"{v['total_r']:+.1f}",
                 "Win rate": "—" if v["win_rate"] is None else f"{v['win_rate']:.0f}%"}
                for k, v in stats["by_side"].items()]
        show_table(pd.DataFrame(rows))
        if stats["best_day"]:
            st.caption(f"Best day {stats['best_day'][0]:%a %d %b} ({stats['best_day'][1]:+.1f}R) · worst "
                       f"{stats['worst_day'][0]:%a %d %b} ({stats['worst_day'][1]:+.1f}R)")
        outcomes = bt["status"].astype(str).value_counts()
        st.markdown("**How calls ended**")
        show_table(pd.DataFrame({"Result": [f"{STATUS_ICON.get(k, '')} {k}" for k in outcomes.index],
                                 "Calls": outcomes.values}))

    with st.expander(f"All {len(bt)} backtest calls"):
        v = bt.sort_values("time", ascending=False).copy()
        v["time"] = v["time"].dt.strftime("%d %b %H:%M")
        v["status"] = [f"{STATUS_ICON.get(x, '')} {x}" for x in v["status"]]
        show_table(v[["time", "symbol", "side", "entry", "stop", "target1", "target2", "status", "result_r",
                      "reasons"]], column_config={
            "time": "Time", "symbol": "Stock", "side": "Side",
            "entry": st.column_config.NumberColumn("Entry", format="₹%.2f"),
            "stop": st.column_config.NumberColumn("Stop-loss", format="₹%.2f"),
            "target1": st.column_config.NumberColumn("T1", format="₹%.2f"),
            "target2": st.column_config.NumberColumn("T2", format="₹%.2f"),
            "status": "Result", "result_r": st.column_config.NumberColumn("R", format="%+.1f"),
            "reasons": "Why"})


# ---------------------------------------------------------------- router
live_page = guard("Live money flow")(live_page)
calls_page = guard("Trade calls")(calls_page)
deep_dive_page = guard("Stock deep dive")(deep_dive_page)
replay_page = guard("Replay & backtest")(replay_page)

if mode == "Live money flow":
    if refresh:
        st.fragment(run_every=refresh)(live_page)()
    else:
        live_page()
elif mode == "📋 Trade calls":
    if refresh:
        st.fragment(run_every=refresh)(calls_page)()
    else:
        calls_page()
elif mode == "Stock deep dive":
    if refresh:
        st.fragment(run_every=refresh)(deep_dive_page)()
    else:
        deep_dive_page()
else:
    replay_page()


def _wake_up() -> None:
    """Restart the page by itself when the market opens or closes, or when live prices start streaming.

    Auto refresh and the every-second live updates are switched on or off only when the whole page runs. A tab
    opened before 9:10 (or left open overnight) would otherwise keep showing the last session until someone
    tapped something. This small check draws nothing; it only restarts the page when needed."""
    now_ = pd.Timestamp.now(tz=IST)
    hours_now = now_.weekday() < 5 and dtime(9, 10) <= now_.time() <= dtime(15, 35)
    feed_live_now = live_feed is not None and live_feed.is_live
    if hours_now != _market_hours or (feed_live_now and not LIVE_EVERY):
        st.rerun(scope="app")


if mode != "Replay & backtest":
    st.fragment(run_every=30)(_wake_up)()
