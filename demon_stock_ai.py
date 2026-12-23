"""DEMON STOCK AI v0.2 — multi-factor research and risk scanner.
Research support only. No order execution or investment recommendations.
"""
import logging
import math
from datetime import datetime, timezone

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

# Phase 1 universe: liquid, widely followed NSE names; not the full exchange.
WATCHLIST = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "AXISBANK.NS",
    "BEL.NS", "CIPLA.NS", "TATAMOTORS.NS", "TATASTEEL.NS", "SUNPHARMA.NS",
    "HINDALCO.NS", "NTPC.NS", "POWERGRID.NS", "ONGC.NS", "UNIONBANK.NS",
]
BENCHMARK = "^NSEI"
MIN_HISTORY = 80
MAX_DATA_AGE_DAYS = 5
MIN_AVG_TURNOVER_CRORE = 5.0


def _flat_frame(df):
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df


def _rsi(close, period=14):
    delta = close.diff()
    gains = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    losses = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gains / losses.replace(0, float("nan"))
    return 100 - (100 / (1 + rs))


def _finite(value, fallback=0.0):
    try:
        value = float(value)
        return value if math.isfinite(value) else fallback
    except (TypeError, ValueError):
        return fallback


def _market_context():
    """Nifty trend context; if unavailable, explicitly mark it unknown."""
    try:
        idx = _flat_frame(yf.download(
            BENCHMARK, period="9mo", interval="1d", auto_adjust=True,
            progress=False, threads=False,
        ))
        close = idx.get("Close", pd.Series(dtype=float)).dropna()
        if len(close) < 50:
            return {"state": "UNKNOWN", "above_ema20": None, "above_sma50": None, "bench_ret_1m": None}
        ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
        sma50 = close.rolling(50).mean().iloc[-1]
        price = close.iloc[-1]
        if price > ema20 and ema20 > sma50:
            state = "RISK-ON"
        elif price < ema20 and ema20 < sma50:
            state = "RISK-OFF"
        else:
            state = "MIXED"
        bench_ret_1m = _finite(price / close.iloc[-21] - 1) if len(close) >= 21 else None
        return {
            "state": state,
            "above_ema20": bool(price > ema20),
            "above_sma50": bool(ema20 > sma50),
            "bench_ret_1m": bench_ret_1m,
        }
    except Exception:
        log.exception("Nifty market context unavailable")
        return {"state": "UNKNOWN", "above_ema20": None, "above_sma50": None, "bench_ret_1m": None}


def _score_symbol(symbol, market):
    df = _flat_frame(yf.download(
        symbol, period="9mo", interval="1d", auto_adjust=True,
        progress=False, threads=False,
    ))
    required = {"Close", "High", "Low", "Volume"}
    if df.empty or not required.issubset(set(df.columns)):
        return None, "missing OHLCV data"

    close = df["Close"].dropna()
    if len(close) < MIN_HISTORY:
        return None, "insufficient price history"

    last_date = pd.Timestamp(close.index[-1])
    now = pd.Timestamp.now(tz=last_date.tz) if last_date.tz is not None else pd.Timestamp.now()
    age_days = max(0, (now.normalize() - last_date.normalize()).days)
    if age_days > MAX_DATA_AGE_DAYS:
        return None, f"stale data ({age_days} days old)"

    volume = df["Volume"].reindex(close.index).fillna(0)
    high = df["High"].reindex(close.index)
    low = df["Low"].reindex(close.index)
    prev_close = close.shift(1)

    price = _finite(close.iloc[-1])
    ema20_series = close.ewm(span=20, adjust=False).mean()
    sma50_series = close.rolling(50).mean()
    rsi_series = _rsi(close)
    avg_vol = volume.rolling(20).mean()
    turnover = (close * volume).rolling(20).mean() / 1e7  # INR crore
    vol_ratio = _finite(volume.iloc[-1] / avg_vol.iloc[-1]) if _finite(avg_vol.iloc[-1]) > 0 else 0
    avg_turnover = _finite(turnover.iloc[-1])
    ema20 = _finite(ema20_series.iloc[-1])
    sma50 = _finite(sma50_series.iloc[-1])
    rsi = _finite(rsi_series.iloc[-1], 50)
    ret_1m = _finite(price / close.iloc[-21] - 1) if len(close) >= 21 else 0
    ret_3m = _finite(price / close.iloc[-63] - 1) if len(close) >= 63 else 0

    bench_ret_1m = market.get("bench_ret_1m")
    relative_1m = (ret_1m - bench_ret_1m) if bench_ret_1m is not None else None
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = _finite(tr.rolling(14).mean().iloc[-1])
    if atr <= 0:
        return None, "ATR unavailable"
    atr_pct = atr / price if price > 0 else 1
    high_52w = _finite(close.tail(252).max())
    drawdown_from_high = (price / high_52w - 1) if high_52w > 0 else 0

    score = 0
    checks = []
    risks = []

    # Trend quality: 25 points
    if price > ema20:
        score += 12
        checks.append("price above EMA20")
    if ema20 > sma50:
        score += 13
        checks.append("EMA20 above SMA50")

    # Momentum quality: 20 points
    if 52 <= rsi <= 68:
        score += 12
        checks.append("RSI constructive")
    elif 48 <= rsi < 52:
        score += 6
        checks.append("RSI neutral/recovering")
    if ret_1m > 0 and ret_3m > 0:
        score += 8
        checks.append("positive 1M and 3M momentum")
    elif ret_1m > 0:
        score += 4
        checks.append("positive 1M momentum")

    # Relative strength: 15 points
    if relative_1m is not None and relative_1m > 0.03:
        score += 15
        checks.append("outperforming Nifty by >3% (1M)")
    elif relative_1m is not None and relative_1m > 0:
        score += 8
        checks.append("outperforming Nifty (1M)")
    elif relative_1m is None:
        risks.append("Nifty benchmark unavailable; relative strength unscored")

    # Volume confirmation: 10 points
    if vol_ratio >= 1.5:
        score += 10
        checks.append("volume expansion")
    elif vol_ratio >= 1.0:
        score += 5
        checks.append("volume at/above 20D average")
    else:
        risks.append("below-average volume")

    # Liquidity: 15 points
    if avg_turnover >= 50:
        score += 15
    elif avg_turnover >= 20:
        score += 12
    elif avg_turnover >= MIN_AVG_TURNOVER_CRORE:
        score += 7
    else:
        risks.append("low average traded value; liquidity risk")

    # Volatility and drawdown discipline: 10 points
    if atr_pct <= 0.025:
        score += 10
    elif atr_pct <= 0.04:
        score += 6
    elif atr_pct > 0.07:
        risks.append("very high ATR volatility")
    else:
        score += 3
    if drawdown_from_high <= -0.20:
        risks.append("more than 20% below 52-week high")

    # Market regime overlay: up to 5 points; never turns an unknown into a pass.
    if market["state"] == "RISK-ON":
        score += 5
    elif market["state"] == "MIXED":
        score += 2
    elif market["state"] == "RISK-OFF":
        risks.append("Nifty market regime is risk-off")

    # Hard research gates: do not promote stale/illiquid or weak-trend names.
    gated = []
    if avg_turnover < MIN_AVG_TURNOVER_CRORE:
        gated.append("liquidity gate")
    if market["state"] == "RISK-OFF":
        gated.append("market regime gate")
    if price <= sma50:
        gated.append("below SMA50 gate")

    # ATR levels are illustrative reference levels, not trade instructions.
    return {
        "symbol": symbol.replace(".NS", ""),
        "price": price,
        "score": min(100, score),
        "rsi": rsi,
        "vol_ratio": vol_ratio,
        "turnover_cr": avg_turnover,
        "ret_1m_pct": ret_1m * 100,
        "relative_1m_pct": relative_1m * 100 if relative_1m is not None else None,
        "atr_pct": atr_pct * 100,
        "stop_ref": max(0.01, price - 1.5 * atr),
        "target_ref": price + 2 * atr,
        "data_date": last_date.strftime("%d-%b-%Y"),
        "market": market["state"],
        "checks": checks,
        "risks": risks,
        "gated": gated,
        "status": "RESEARCH CANDIDATE" if score >= 65 and not gated else "WATCH / GATED",
    }, None


def scan_watchlist():
    market = _market_context()
    rows, errors = [], []
    for symbol in WATCHLIST:
        try:
            row, error = _score_symbol(symbol, market)
            if row:
                rows.append(row)
            else:
                errors.append(f"{symbol.replace('.NS', '')}: {error}")
        except Exception as exc:
            log.exception("Scan failed for %s", symbol)
            errors.append(f"{symbol.replace('.NS', '')}: scan error ({type(exc).__name__})")
    rows.sort(key=lambda x: (x["status"] == "RESEARCH CANDIDATE", x["score"], x["relative_1m_pct"] if x["relative_1m_pct"] is not None else -999), reverse=True)
    return market, rows, errors


def build_report(include_data=False):
    market, rows, errors = scan_watchlist()
    candidates = [x for x in rows if x["status"] == "RESEARCH CANDIDATE"]
    lines = [
        "👹 DEMON STOCK AI — Research & Risk Scan v0.2",
        f"Updated: {datetime.now().strftime('%d-%b-%Y %H:%M')} (server time)",
        f"Data coverage: {len(rows)}/{len(WATCHLIST)} | Market regime: {market['state']}",
        "",
        "Score is a rule-based research-priority score, NOT a probability of profit.",
        "Research only — not a BUY/SELL recommendation. No trades are executed.",
        "Source: Yahoo Finance; data may be delayed, incomplete or unavailable.",
        "Universe: 20 sample NSE symbols; not full NSE/BSE coverage.",
        "Gates: liquidity below ₹5cr average daily turnover, risk-off Nifty, or price below SMA50.",
        "",
        f"Research candidates passing gates: {len(candidates)}",
        "",
    ]
    if not candidates:
        lines.append("No symbol passed all research gates. No trade is also a decision.")
    for x in rows[:8]:
        lines.extend([
            f"{x['symbol']} | {x['status']} | Score {x['score']}/100",
            f"Price ₹{x['price']:.2f} | RSI {x['rsi']:.1f} | Volume {x['vol_ratio']:.2f}x",
            (f"Avg traded value ₹{x['turnover_cr']:.1f}cr/day | 1M relative strength {x['relative_1m_pct']:+.1f}%" if x["relative_1m_pct"] is not None else f"Avg traded value ₹{x['turnover_cr']:.1f}cr/day | Relative strength unavailable"),
            f"ATR {x['atr_pct']:.1f}% | Data date {x['data_date']} | Market {x['market']}",
            f"Illustrative ATR references: stop ₹{x['stop_ref']:.2f} | target ₹{x['target_ref']:.2f}",
            "Checks: " + (", ".join(x["checks"]) if x["checks"] else "none"),
            "Risk flags: " + (", ".join(x["risks"]) if x["risks"] else "none"),
            "Gates: " + (", ".join(x["gated"]) if x["gated"] else "none"),
            "",
        ])
    if errors:
        lines.extend(["Data gaps:", *errors[:8], ""])
    lines.append("Paper-trade first. Verify current price, liquidity, corporate news, results and charges independently.")
    report = "\n".join(lines)
    if include_data:
        return report, market, rows
    return report
