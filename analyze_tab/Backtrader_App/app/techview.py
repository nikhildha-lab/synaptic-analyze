"""
TECHNICALS - one page for every market (2026-12-06, Nikhil: "Build rest of the pages"; plan doc "Synaptic Research Pages: Revamp Plan",
Technicals section, modelled on the SGX Nifty page: market read, signals by timeframe, support / resistance map, returns, momentum and
volatility, expected move, behaviour and seasonality, global cues).

Markets and data (read only):
  india     indices  : yahoo_daily_deep.csv / synaptic_daily_extra.csv (^NSEI, ^NSEBANK, ^BSESN, ^CNXIT, ^NSEMDCP50, ^CRSLDX, ^INDIAVIX)
            stocks   : MASTER_BACKTESTER/data/nse_nifty500 (split-adjusted daily closes, Nifty 500 incl. F&O names)
  commodity          : yahoo_daily_deep.csv (GC=F, SI=F, HG=F, CL=F) + synaptic_us_commod.csv daily (ALI=F, NG=F) - global futures, $
  crypto             : Binance public klines (1h, 4h, 1d), top 50 list from app/obzones.py
Timeframes: crypto 1h / 4h / Daily / Weekly; others Daily / Weekly / Monthly (intraday for Indian stocks comes later, from Dhan).
The signal grid is a summary of standard indicators - UNTESTED, not a signal. GIFT Nifty is not in our data yet. Not advice.
"""
from __future__ import annotations

import glob
import json
import math
import os
import time
import urllib.request

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.abspath(os.path.join(HERE, ".."))
MD = os.path.join(ROOT, "data_store", "market_data")
MB_CANDIDATES = [os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER")), os.path.expanduser("~/Documents/MASTER_BACKTESTER")]
INDICES = {"NIFTY": ("^NSEI", "Nifty 50"), "BANKNIFTY": ("^NSEBANK", "Bank Nifty"), "SENSEX": ("^BSESN", "Sensex"), "NIFTYIT": ("^CNXIT", "Nifty IT"),
           "MIDCAP50": ("^NSEMDCP50", "Nifty Midcap 50"), "NIFTY500": ("^CRSLDX", "Nifty 500"), "INDIAVIX": ("^INDIAVIX", "India VIX")}
COMMOD = {"GOLD": ("GC=F", "Gold"), "SILVER": ("SI=F", "Silver"), "COPPER": ("HG=F", "Copper"), "CRUDE": ("CL=F", "Crude Oil (WTI)"),
          "NATGAS": ("NG=F", "Natural Gas"), "ALUMINUM": ("ALI=F", "Aluminium")}
CUES = [("ES=F", "S&P 500 Futures"), ("NQ=F", "Nasdaq 100 Futures"), ("YM=F", "Dow Futures"), ("^N225", "Nikkei 225"), ("^HSI", "Hang Seng"),
        ("DX-Y.NYB", "Dollar Index"), ("^TNX", "US 10-Year Yield"), ("INR=X", "USD / INR"), ("BZ=F", "Brent Crude"), ("^INDIAVIX", "India VIX"), ("^VIX", "US VIX")]
_C: dict = globals().get("_C") or {}
UA = {"User-Agent": "Mozilla/5.0 (MarketPulse paper desk)"}


def _mb():
    for p in MB_CANDIDATES:
        if os.path.isdir(p):
            return p
    return MB_CANDIDATES[0]


def _yahoo():
    fs = [os.path.join(MD, "yahoo_daily_deep.csv"), os.path.join(MD, "synaptic_daily_extra.csv"), os.path.join(MD, "synaptic_daily.csv"),
          os.path.join(MD, "synaptic_us_commod.csv")]
    key = tuple(os.path.getmtime(f) for f in fs if os.path.exists(f))
    if _C.get("y_k") == key:
        return _C["y"]
    parts = []
    for f in fs:
        if not os.path.exists(f):
            continue
        d = pd.read_csv(f)
        if "interval" in d:
            d = d[d.interval.astype(str).str.lower().isin(["1d", "d", "daily"])]
        dc = next(c for c in d.columns if c.startswith("date") or c.startswith("datetime"))
        d["date"] = pd.to_datetime(d[dc].astype(str).str[:10], errors="coerce")
        parts.append(d[["date", "symbol", "open", "high", "low", "close"]])
    Y = pd.concat(parts).dropna(subset=["date", "close"]).drop_duplicates(["symbol", "date"], keep="last").sort_values(["symbol", "date"])
    out = {s: g.set_index("date")[["open", "high", "low", "close"]] for s, g in Y.groupby("symbol")}
    _C["y_k"], _C["y"] = key, out
    return out


def _stocks():
    fs = sorted(glob.glob(os.path.join(_mb(), "data", "nse_nifty500", "nifty500_daily_part*.csv")))
    key = tuple((x, os.path.getmtime(x)) for x in fs)
    if _C.get("s_k") == key:
        return _C["s"]
    P = pd.concat([pd.read_csv(x) for x in fs])
    P["date"] = pd.to_datetime(P.day, unit="D")
    P = P[P.date >= pd.Timestamp("2014-01-01")].drop_duplicates(["sym", "date"], keep="last").sort_values(["sym", "date"])
    out = {s: g.set_index("date").rename(columns={"o": "open", "h": "high", "l": "low", "c": "close"})[["open", "high", "low", "close"]] for s, g in P.groupby("sym")}
    names = {}
    try:
        L = pd.read_csv(os.path.join(_mb(), "data", "nse_nifty500", "ind_nifty500list.csv"))
        names = dict(zip(L["Symbol"], L["Company Name"]))
    except Exception:
        pass
    _C["s_k"], _C["s"], _C["s_names"] = key, out, names
    return out


def _binance(sym, interval, limit=1000):
    base = "PAXG" if sym == "GOLD" else sym
    k = ("bn", base, interval)
    c = _C.get(k)
    ttl = 60 if interval in ("1h", "4h") else 600
    if c and time.time() - c[0] < ttl:
        return c[1]
    for url in (f"https://api.binance.com/api/v3/klines?symbol={base}USDT&interval={interval}&limit={limit}",
                f"https://fapi.binance.com/fapi/v1/klines?symbol={base}USDT&interval={interval}&limit={min(limit, 1500)}"):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=8) as r:
                rows = json.loads(r.read().decode())
            if rows:
                d = pd.DataFrame([[pd.to_datetime(x[0], unit="ms"), float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in rows],
                                 columns=["date", "open", "high", "low", "close"]).set_index("date")
                _C[k] = (time.time(), d)
                return d
        except Exception:
            continue
    return None


def _crypto_list():
    try:
        return json.load(open(os.path.join(ROOT, "data_store", "livedesk", "obzones", "universe.json")))["list"]
    except Exception:
        return ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "LINK", "AVAX", "TRX"]


# ------------------------------------------------------------------ indicators
def _rsi(c, n=14):
    d = c.diff(); up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(); dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _atr(d, n=14):
    tr = pd.concat([d.high - d.low, (d.high - d.close.shift()).abs(), (d.low - d.close.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def _adx(d, n=14):
    up = d.high.diff(); dn = -d.low.diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0); mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = _atr(d, n)
    pdi = 100 * pd.Series(pdm, d.index).ewm(alpha=1 / n, adjust=False).mean() / a
    mdi = 100 * pd.Series(mdm, d.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean(), pdi, mdi


def _supertrend(d, n=10, m=3.0):
    a = _atr(d, n); hl = (d.high + d.low) / 2; ub = (hl + m * a).values; lb = (hl - m * a).values; c = d.close.values
    up = np.ones(len(d), bool)
    for i in range(1, len(d)):
        ub[i] = ub[i] if ub[i] < ub[i - 1] or c[i - 1] > ub[i - 1] else ub[i - 1]
        lb[i] = lb[i] if lb[i] > lb[i - 1] or c[i - 1] < lb[i - 1] else lb[i - 1]
        up[i] = True if c[i] > ub[i - 1] else False if c[i] < lb[i - 1] else up[i - 1]
    return up[-1]


def _grid(d):
    """one timeframe -> {indicator: (word, detail)}"""
    if d is None or len(d) < 35:
        return None
    c = d.close; x = float(c.iloc[-1]); out = {}
    for n in (20, 50, 100, 200):
        if len(c) >= n:
            m = float(c.rolling(n).mean().iloc[-1])
            out[f"MA {n}"] = ("Bullish" if x > m * 1.001 else "Bearish" if x < m * 0.999 else "Neutral", _fmt(m))
    r = float(_rsi(c).iloc[-1]); out["RSI 14"] = ("Bullish" if r >= 60 else "Bearish" if r <= 40 else "Neutral", f"{r:.0f}")
    e12, e26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean(); mac = e12 - e26; h = float((mac - mac.ewm(span=9, adjust=False).mean()).iloc[-1])
    out["MACD"] = ("Bullish" if h > 0 else "Bearish", "histogram " + ("above" if h > 0 else "below") + " zero")
    adx, pdi, mdi = _adx(d); a = float(adx.iloc[-1])
    out["ADX 14"] = ("Neutral" if a < 20 else "Bullish" if pdi.iloc[-1] > mdi.iloc[-1] else "Bearish", f"{a:.0f} {'(weak trend)' if a < 20 else ''}".strip())
    out["Supertrend"] = ("Bullish" if _supertrend(d) else "Bearish", "10, 3")
    mb = c.rolling(20).mean(); sd = c.rolling(20).std(); pb = float(((c - (mb - 2 * sd)) / (4 * sd)).iloc[-1])
    out["Bollinger"] = ("Bullish" if pb > 0.8 else "Bearish" if pb < 0.2 else "Neutral", f"{pb * 100:.0f}% of the band")
    return out


def _levels(d):
    c = float(d.close.iloc[-1]); p = d.iloc[-2] if len(d) >= 2 else d.iloc[-1]; L = []
    P = (p.high + p.low + p.close) / 3; rg = p.high - p.low
    for k, v in (("Pivot", P), ("R1", 2 * P - p.low), ("R2", P + rg), ("S1", 2 * P - p.high), ("S2", P - rg)):
        L.append((k + " (classic)", v))
    for k, v in (("H3", p.close + rg * 1.1 / 4), ("H4", p.close + rg * 1.1 / 2), ("L3", p.close - rg * 1.1 / 4), ("L4", p.close - rg * 1.1 / 2)):
        L.append((k + " (Camarilla)", v))
    L += [("Previous Day High", p.high), ("Previous Day Low", p.low)]
    w = d.resample("W-FRI").agg({"high": "max", "low": "min"}).dropna(); m = d.resample("ME").agg({"high": "max", "low": "min"}).dropna()
    if len(w) >= 2:
        L += [("Previous Week High", w.high.iloc[-2]), ("Previous Week Low", w.low.iloc[-2])]
    if len(m) >= 2:
        L += [("Previous Month High", m.high.iloc[-2]), ("Previous Month Low", m.low.iloc[-2])]
    y = d[d.index >= d.index[-1] - pd.Timedelta(days=365)]
    L += [("52-Week High", y.high.max()), ("52-Week Low", y.low.min())]
    s = d.tail(60); hi, lo = s.high.max(), s.low.min()
    for f in (0.382, 0.5, 0.618):
        L.append((f"Fibonacci {f * 100:.1f}% (60 days)", hi - (hi - lo) * f))
    step = 10 ** math.floor(math.log10(c)) / (2 if c / 10 ** math.floor(math.log10(c)) < 3 else 1)
    for r in (math.floor(c / step) * step, math.ceil(c / step) * step):
        if r > 0:
            L.append(("Round Number", r))
    rows = [{"name": k, "p": float(v), "dist": round((float(v) / c - 1) * 100, 2), "side": "Resistance" if v > c else "Support"} for k, v in L if v and abs(float(v) / c - 1) <= 0.12]
    rows.sort(key=lambda r: abs(r["dist"]))
    return rows[:16]


def _returns(d):
    c = d.close; x = c.iloc[-1]; t = c.index[-1]; out = {}
    def back(days):
        s = c[c.index <= t - pd.Timedelta(days=days)]
        return float(s.iloc[-1]) if len(s) else None
    for k, days in (("1 Day", None), ("1 Week", 7), ("1 Month", 30), ("3 Months", 91), ("6 Months", 182), ("1 Year", 365), ("3 Years", 1095)):
        b = float(c.iloc[-2]) if days is None and len(c) >= 2 else back(days) if days else None
        out[k] = {"pct": round((x / b - 1) * 100, 2), "pts": round(float(x - b), 4)} if b else None
    ys = c[c.index < pd.Timestamp(t.year, 1, 1)]
    out["Year to Date"] = {"pct": round((x / ys.iloc[-1] - 1) * 100, 2), "pts": round(float(x - ys.iloc[-1]), 4)} if len(ys) else None
    return out


def _momo(d):
    c = d.close; x = float(c.iloc[-1]); a = float(_atr(d).iloc[-1]); r = c.pct_change()
    hv = r.rolling(20).std() * math.sqrt(252) * 100; hvy = hv.tail(252).dropna()
    ma200 = c.rolling(200).mean().iloc[-1] if len(c) >= 200 else np.nan
    return {"RSI 14": round(float(_rsi(c).iloc[-1]), 1), "Rate of Change 20": round(float((x / c.iloc[-21] - 1) * 100), 2) if len(c) > 21 else None,
            "ATR 14 (% of price)": round(a / x * 100, 2), "Volatility 20 Days (yearly %)": round(float(hv.iloc[-1]), 1) if not np.isnan(hv.iloc[-1]) else None,
            "Volatility Percentile (1 year)": int((hvy < hv.iloc[-1]).mean() * 100) if len(hvy) > 50 else None,
            "Distance From 200-Day Average": round((x / ma200 - 1) * 100, 2) if not np.isnan(ma200) else None}, a


def _season(d):
    c = d.close; r = c.pct_change().dropna()
    r5 = r[r.index >= r.index[-1] - pd.Timedelta(days=5 * 365)]
    wd = {n: round(float(r5[r5.index.dayofweek == i].mean() * 100), 3) for i, n in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri"]) if (r5.index.dayofweek == i).sum() > 20}
    m = c.resample("ME").last().pct_change().dropna() * 100
    m = m[m.index >= m.index[-1] - pd.DateOffset(years=10)]
    heat = {}
    for t, v in m.items():
        heat.setdefault(str(t.year), {})[t.month] = round(float(v), 1)
    gaps = (d.open / d.close.shift() - 1).dropna(); gaps = gaps[gaps.index >= gaps.index[-1] - pd.Timedelta(days=365)]
    sd = r.tail(252).std()
    return {"weekday": wd, "months": heat, "gap_up": int((gaps > 0.005).sum()), "gap_down": int((gaps < -0.005).sum()), "days": int(len(gaps)),
            "big_moves": int((r.tail(252).abs() > 2 * sd).sum())}


def _fmt(v):
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.2f}" if abs(v) >= 1 else f"{v:.4g}"


def _read(name, g, x, lv, mo):
    lines = []
    if g:
        mas = [k for k in ("MA 20", "MA 50", "MA 200") if k in g]
        above = [k for k in mas if g[k][0] == "Bullish"]
        if mas:
            lines.append(f"{name} is above its {', '.join(k.replace('MA ', '') for k in above)}-day averages." if len(above) == len(mas) else
                         f"{name} is below its {', '.join(k.replace('MA ', '') for k in mas)}-day averages." if not above else
                         f"{name} is above its {', '.join(k.replace('MA ', '') for k in above)}-day and below its {', '.join(k.replace('MA ', '') for k in mas if k not in above)}-day averages.")
    r = mo.get("RSI 14")
    if r is not None:
        lines.append(f"RSI is {r:.0f}: " + ("stretched to the upside." if r >= 70 else "firm, not stretched." if r >= 55 else "stretched to the downside." if r <= 30 else "weak." if r <= 45 else "neutral."))
    sup = next((l for l in lv if l["side"] == "Support"), None); res = next((l for l in lv if l["side"] == "Resistance"), None)
    if sup or res:
        lines.append(" ".join(x for x in [f"Nearest resistance {_fmt(res['p'])} ({res['name']}, {res['dist']:+.2f}%)." if res else "",
                                          f"Nearest support {_fmt(sup['p'])} ({sup['name']}, {sup['dist']:+.2f}%)." if sup else ""] if x))
    return lines


def _series(market, sym):
    if market == "crypto":
        return _binance(sym, "1d"), sym
    if market == "commodity":
        y, nm = COMMOD.get(sym, (None, sym))
        return _yahoo().get(y), nm
    if sym in INDICES:
        y, nm = INDICES[sym]
        return _yahoo().get(y), nm
    S = _stocks()
    return S.get(sym), (_C.get("s_names") or {}).get(sym, sym)


def symbols(market):
    if market == "crypto":
        return [{"sym": s, "name": s} for s in _crypto_list()]
    if market == "commodity":
        return [{"sym": k, "name": v[1]} for k, v in COMMOD.items()]
    S = _stocks(); N = _C.get("s_names") or {}
    return [{"sym": k, "name": v[1]} for k, v in INDICES.items()] + [{"sym": s, "name": N.get(s, s)} for s in sorted(S)]


def cues():
    Y = _yahoo(); out = []
    for y, nm in CUES:
        d = Y.get(y)
        if d is None or len(d) < 2:
            continue
        x, p = float(d.close.iloc[-1]), float(d.close.iloc[-2])
        out.append({"name": nm, "last": x, "chg": round((x / p - 1) * 100, 2), "date": str(d.index[-1].date())})
    return out


def _clean(o):
    """NaN / inf -> None everywhere (the page's JSON cannot carry NaN); numpy numbers -> plain Python."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        v = float(o)
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def api(market="india", sym=None) -> dict:
    return _clean(_api(market, sym))


def _api(market="india", sym=None) -> dict:
    t0 = time.time()
    m = (market or "india").lower()
    s = (sym or {"india": "NIFTY", "commodity": "GOLD", "crypto": "BTC"}.get(m, "NIFTY")).upper()
    d, name = _series(m, s)
    if d is None or len(d) < 60:
        return {"market": m, "sym": s, "err": f"{s}: not enough daily history in our data", "symbols": symbols(m)}
    d = d.dropna()
    x = float(d.close.iloc[-1])
    tfs = {}
    if m == "crypto":
        for tf, iv in (("1 Hour", "1h"), ("4 Hours", "4h")):
            tfs[tf] = _grid(_binance(s, iv))
    tfs["Daily"] = _grid(d)
    wk = d.resample("W-FRI").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    tfs["Weekly"] = _grid(wk)
    if m != "crypto":
        mo_ = d.resample("ME").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        tfs["Monthly"] = _grid(mo_)
    tfs = {k: v for k, v in tfs.items() if v}
    count = {k: {"Bullish": sum(1 for w in v.values() if w[0] == "Bullish"), "Bearish": sum(1 for w in v.values() if w[0] == "Bearish"),
                 "Neutral": sum(1 for w in v.values() if w[0] == "Neutral")} for k, v in tfs.items()}
    lv = _levels(d); mo, atr = _momo(d)
    exp = {"day": round(atr, 4), "day_pct": round(atr / x * 100, 2), "week": round(atr * math.sqrt(5), 4), "week_pct": round(atr * math.sqrt(5) / x * 100, 2)}
    chart = [[str(i.date()), round(float(r.close), 6)] for i, r in d.tail(260).iterrows()]
    out = {"ok": True, "market": m, "sym": s, "name": name, "last": x, "date": str(d.index[-1].date()), "chg_pct": round((x / float(d.close.iloc[-2]) - 1) * 100, 2),
           "read": _read(name, tfs.get("Daily"), x, lv, mo), "grid": {k: {i: list(w) for i, w in v.items()} for k, v in tfs.items()}, "count": count,
           "levels": lv, "returns": _returns(d), "momentum": mo, "expected": exp, "season": _season(d), "chart": chart,
           "cues": cues() if m in ("india", "commodity") else None, "symbols": symbols(m), "secs": None,
           "notes": ["The signal grid summarises standard indicators. It is untested and not a signal.",
                     "Daily data: Indian indices, commodities and global cues from Yahoo (commodities are global futures in $); stocks are Nifty 500 split-adjusted closes; crypto from Binance.",
                     "GIFT Nifty is not in our data yet. Research only. Not advice."]}
    out["secs"] = round(time.time() - t0, 2)
    return out
