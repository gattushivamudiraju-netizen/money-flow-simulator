"""Watchlist of large-cap NSE stocks grouped by sector.

This is a sample list of liquid large caps. Index members change over time,
so edit it freely: add or remove NSE symbols (without the .NS suffix).
"""

SECTORS: dict[str, list[str]] = {
    "Banks": ["HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK", "INDUSINDBK"],
    "Financials": ["BAJFINANCE", "BAJAJFINSV", "SBILIFE", "HDFCLIFE"],
    "IT": ["TCS", "INFY", "HCLTECH", "WIPRO", "TECHM"],
    "Energy": ["RELIANCE", "ONGC", "NTPC", "POWERGRID", "COALINDIA"],
    "Auto": ["MARUTI", "M&M", "EICHERMOT", "HEROMOTOCO"],
    "FMCG": ["HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA"],
    "Metals": ["TATASTEEL", "JSWSTEEL", "HINDALCO"],
    "Pharma & Health": ["SUNPHARMA", "DRREDDY", "CIPLA", "APOLLOHOSP"],
    "Infra & Industrials": ["LT", "ADANIPORTS", "ADANIENT", "BEL", "ULTRACEMCO", "GRASIM"],
    "Consumer": ["TITAN", "ASIANPAINT", "TRENT"],
    "Telecom": ["BHARTIARTL"],
}

ALL_SYMBOLS: list[str] = [s for syms in SECTORS.values() for s in syms]

# Extra liquid NSE stocks that often trade under ₹1,000, scanned by the Telegram
# alerts (alerts.py) in addition to ALL_SYMBOLS. Symbols Yahoo doesn't know are skipped.
EXTRA_ALERT_SECTORS: dict[str, list[str]] = {
    "PSU Banks": ["PNB", "BANKBARODA", "CANBK", "UNIONBANK", "BANKINDIA"],
    "Private Banks": ["IDFCFIRSTB", "FEDERALBNK"],
    "Power & Energy": ["TATAPOWER", "NHPC", "IOC", "BPCL", "GAIL", "PFC", "RECLTD"],
    "Metals & Mining": ["SAIL", "NMDC", "VEDL", "NATIONALUM"],
    "Industrials": ["BHEL", "ASHOKLEY", "IRFC"],
    "Others": ["JIOFIN", "DLF", "AMBUJACEM", "MOTHERSON"],
}
EXTRA_ALERT_SYMBOLS: list[str] = [s for syms in EXTRA_ALERT_SECTORS.values() for s in syms]
ALERT_SYMBOLS: list[str] = ALL_SYMBOLS + [s for s in EXTRA_ALERT_SYMBOLS if s not in ALL_SYMBOLS]

_SECTOR_OF = {s: sec for sec, syms in {**EXTRA_ALERT_SECTORS, **SECTORS}.items() for s in syms}


def sector_of(symbol: str) -> str:
    return _SECTOR_OF.get(symbol, "Other")


def to_yahoo(symbol: str) -> str:
    """NSE symbol -> Yahoo Finance ticker (RELIANCE -> RELIANCE.NS)."""
    if symbol.startswith("^") or "." in symbol:
        return symbol
    return f"{symbol}.NS"
