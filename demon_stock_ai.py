"""DEMON STOCK AI: educational watchlist scanner, not investment advice."""
import logging, math
from datetime import datetime
import pandas as pd
import yfinance as yf
log = logging.getLogger(__name__)
WATCHLIST = ["RELIANCE.NS","TCS.NS","HDFCBANK.NS","ICICIBANK.NS","INFY.NS","SBIN.NS","BHARTIARTL.NS","ITC.NS","LT.NS","AXISBANK.NS","BEL.NS","CIPLA.NS","TATAMOTORS.NS","TATASTEEL.NS","SUNPHARMA.NS","HINDALCO.NS","NTPC.NS","POWERGRID.NS","ONGC.NS","UNIONBANK.NS"]
def _rsi(close, period=14):
    d=close.diff(); g=d.clip(lower=0).ewm(alpha=1/period,adjust=False).mean(); l=(-d.clip(upper=0)).ewm(alpha=1/period,adjust=False).mean()
    return 100-(100/(1+(g/l.replace(0,float("nan")))))
def scan_watchlist():
    out=[]
    for symbol in WATCHLIST:
        try:
            df=yf.download(symbol,period="9mo",interval="1d",auto_adjust=True,progress=False,threads=False)
            if df is None or df.empty or len(df)<60: continue
            if isinstance(df.columns,pd.MultiIndex): df.columns=df.columns.get_level_values(0)
            c=df["Close"].dropna()
            if len(c)<60: continue
            v=df["Volume"].reindex(c.index).fillna(0); e=c.ewm(span=20,adjust=False).mean(); s=c.rolling(50).mean(); r=_rsi(c); av=v.rolling(20).mean()
            p=float(c.iloc[-1]); e20=float(e.iloc[-1]); s50=float(s.iloc[-1]); rv=float(r.iloc[-1]) if pd.notna(r.iloc[-1]) else 50.0
            va=float(av.iloc[-1]) if pd.notna(av.iloc[-1]) else 0.0; vr=float(v.iloc[-1])/va if va>0 else 0.0
            score=0; why=[]
            if p>e20: score+=20; why.append("price > EMA20")
            if e20>s50: score+=20; why.append("EMA20 > SMA50")
            if 50<=rv<=68: score+=20; why.append("RSI momentum zone")
            elif 45<=rv<50: score+=10; why.append("RSI recovering")
            if vr>=1.5: score+=20; why.append("volume expansion")
            elif vr>=1: score+=10; why.append("volume near/above average")
            if p>float(c.iloc[-21]): score+=20; why.append("positive 1-month momentum")
            h,lo,pc=df["High"].reindex(c.index),df["Low"].reindex(c.index),c.shift(1)
            tr=pd.concat([(h-lo),(h-pc).abs(),(lo-pc).abs()],axis=1).max(axis=1)
            atr=float(tr.rolling(14).mean().iloc[-1])
            if not math.isfinite(atr) or atr<=0: atr=p*.02
            out.append({"symbol":symbol.replace(".NS",""),"price":p,"score":score,"rsi":rv,"vol":vr,"stop":max(.01,p-1.5*atr),"target":p+2*atr,"why":why})
        except Exception: log.exception("Scan failed for %s",symbol)
    return sorted(out,key=lambda x:x["score"],reverse=True)
def build_report():
    rows=scan_watchlist()
    lines=["👹 DEMON STOCK AI — Research Scan",f'Updated: {datetime.now().strftime("%d-%b-%Y %H:%M")} (server time)',f"Watchlist results: {len(rows)}/{len(WATCHLIST)}","","⚠️ Research only; not a BUY/SELL recommendation.","Yahoo Finance data may be delayed, incomplete or unavailable.","20 sample NSE symbols only; not full NSE/BSE coverage.",""]
    good=[x for x in rows if x["score"]>=65]
    if not good: lines.append("No symbol crossed 65/100. No trade is also a decision.")
    for x in good[:8]:
        lines += [f'{x["symbol"]} | Score {x["score"]}/100',f'Price ₹{x["price"]:.2f} | RSI {x["rsi"]:.1f} | Volume {x["vol"]:.2f}x',f'Illustrative ATR levels: stop ₹{x["stop"]:.2f} | target ₹{x["target"]:.2f}',"Checks: "+", ".join(x["why"]),""] 
    lines.append("Paper-trade first. Independently verify price, liquidity, charges and news.")
    return "\n".join(lines)
