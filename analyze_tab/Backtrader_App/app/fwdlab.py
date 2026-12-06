"""
KAIROS LAB - 24-hour forward-testing agent (v1, 14 Nov 2026). Code only, paper only, never places orders.

Nikhil: "Kairos should have a 24 hour agentic service which should run all setups even if they were not strong in historical data
... put on forward testing ... show trades like the Synaptic dashboard and a strategy performance measurement system ... forward
tests will be retired ... look for tuning parameters where we can find variations ... keep talking to the researcher ... map market
regime with the history of trades and understand which regime each strategy works best in".

What it does (every 5 minutes, own thread, started from app/regimeboard.py's loop):
 1. FORWARD RUNNER - every setup the Strategy Researcher has written in the shared engine format (registry: fwdlab/specs.json;
    first batch MASTER_BACKTESTER/experiments/researcher_batch_2026_11_14, 41 setups) is run on LIVE bars (Binance USD-M klines,
    Yahoo daily), with its main setting AND its two neighbour settings (the variations), from LAB_START. The researcher's own
    engine (engine_rb.sim) is used, so a forward trade is exactly what the backtest would have taken. Only closed bars are used.
 2. COLLECTOR - every dashboard paper rule (data_store/livedesk/trade_log.csv) joins the same record.
 3. REGIME TAGS - each trade gets the official Trend x Volatility label of its market AS OF THE DAY BEFORE ENTRY
    (same maths as the Regime Board: Trend On = ER20 > 0.30 and ADX > 22.5, with the 20-day return and EMA200 side;
    volatility percentile Very Volatile >= 80 / Volatile 60-80 / Normal 30-60 / Calm < 30).
 4. HISTORY REGIME MAP (every 6 h) - every backtest trade the researcher has saved (experiments/*/out/*_trades.csv and
    experiments/*/*_trades.csv) is tagged the same way on MASTER_BACKTESTER data/clean daily bars: which regime each strategy
    works best in, with enough trades to mean something.
 5. PERFORMANCE - per strategy: trades, win %, PF, net, max drawdown, last-20 PF, by regime, by market, live vs backtest.
 6. LIFE CYCLE (forward record only; fixed rules):
      Forward    fewer than 20 closed trades
      Retired    30+ trades and PF < 0.8, or 60+ trades and PF < 1.0  -> stops running (history kept)
      Graduate   30+ trades, PF >= 1.2, both halves PF > 1 and In Line with the Backtest (forward PF >= 70 % of Backtest PF)
                 -> ready for the Kairos Book (24 Nov 2026, Nikhil); no Backtest result = cannot graduate
      Watch      everything else
 7. HAND-OFF - fwdlab/for_researcher.json: graduates, retired, leading variations, regime-gate ideas and regime gaps (regimes
    where no strategy works) - the researcher reads it every run and adds new batches to specs.json.
"""
from __future__ import annotations

import csv
import glob
import importlib
import importlib.util
import json
import math
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "fwdlab")
TLOG = os.path.join(ROOT, "data_store", "livedesk", "trade_log.csv")
MB = os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER")
SPECS_REG = os.path.join(OUT, "specs.json")
SPECS_KEEP = os.path.join(OUT, "specs_keep.json")      # 2026-11-29: memory of every batch ever registered (see _registry)
LAB_START = "2026-11-14"
EVERY, MAP_EVERY, DAILY_EVERY = 300, 6 * 3600, 1800        # daily-bar backtester strategies re-run every 30 min
IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_BATCHES = [{"id": "rb_2026_11_14", "dir": "experiments/researcher_batch_2026_11_14", "engine": "engine_rb", "specs": "specs_rb",
                    "list": "E", "since": "2026-11-14", "note": "41 explored setups (14 Nov)"}]
YAHOO = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN", "INDIAVIX": "^INDIAVIX", "US_SPX_cash": "^GSPC", "US_NDX_cash": "^NDX",
         "US_RUT_cash": "^RUT", "US_DJI_cash": "^DJI", "US_VIX_cash": "^VIX", "US_VIX3M_cash": "^VIX3M", "ETF_GLD": "GLD", "ETF_SLV": "SLV",
         "ETF_GDX": "GDX", "GOLD": "GC=F", "SILVER": "SI=F", "COPPER": "HG=F", "CRUDE": "CL=F", "NATGAS": "NG=F", "ALUMINUM": "ALI=F",
         "ES": "ES=F", "NQ": "NQ=F", "SPY": "SPY", "QQQ": "QQQ", "SPX": "^GSPC", "NDX": "^NDX", "DJI": "^DJI", "RUT": "^RUT",
         "VIX": "^VIX", "GC": "GC=F", "SI": "SI=F", "HG": "HG=F", "CL": "CL=F", "NG": "NG=F", "YM": "YM=F", "RTY": "RTY=F", "ZN": "ZN=F",
         "ZB": "ZB=F", "MES": "ES=F", "MNQ": "NQ=F", "MGC": "GC=F", "SIL": "SI=F", "MCL": "CL=F", "PAXG": "PAXG-USD", "PAXGUSDT": "PAXG-USD", "DXY": "DX-Y.NYB", "TNX": "^TNX"}
CRYPTO = {"BTC", "ETH", "SOL", "BNB", "XRP", "UNI", "ZEC", "LINK", "DASH", "AVAX", "ADA", "DOGE", "TRX", "HYPE", "XMR", "XLM", "BCH",
          "NEAR", "LTC", "SUI", "CC", "PAXG", "DOT", "TON", "AAVE", "ENA", "TAO"}
TREND = {"Up": "Bullish", "Down": "Bearish", "Flat": "Sideways"}
S: dict = globals().get("S") or {"busy": False, "t": 0.0, "map_t": 0.0, "err": None, "errs": [], "thread": None}
_C: dict = globals().get("_C") or {"bars": {}, "mods": {}, "regime": {}}
_LOCK = threading.Lock()


def _now():
    return datetime.now(timezone.utc)


def _j(p, default):
    try:
        return json.load(open(p))
    except Exception:
        return default


def _jsafe(p, default):
    """2026-11-29: read a file the Lab also WRITES. Missing -> default. Present but unreadable (another process mid-write) -> retry,
    then raise, so the run is skipped instead of writing an empty default over it (27 Nov 23:49 IST: specs.json was reset to the
    single default batch and forward_trades.json emptied exactly this way)."""
    if not os.path.exists(p):
        return default
    err = None
    for _ in range(4):
        try:
            with open(p) as f:
                return json.load(f)
        except Exception as e:
            err = e
            time.sleep(0.5)
    raise RuntimeError(f"{os.path.basename(p)} exists but could not be read ({type(err).__name__}) - run skipped, file left as it is")


def _w(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    json.dump(obj, open(tmp, "w"), default=str); os.replace(tmp, p)


# ---------------- live bars ----------------
def _binance(sym, interval, limit=1000):
    url = f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval={interval}&limit={limit}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "KairosLab"}), timeout=20) as r:
        rows = json.loads(r.read())
    d = pd.DataFrame(rows).iloc[:, :7]
    d.columns = ["t", "open", "high", "low", "close", "volume", "tc"]
    d["t"] = pd.to_datetime(d.t, unit="ms"); d["tc"] = pd.to_datetime(d.tc, unit="ms")
    now = pd.Timestamp.utcnow().tz_localize(None)
    d = d[d.tc < now]                                           # closed bars only
    d = d.set_index("t")[["open", "high", "low", "close", "volume"]].astype(float)
    return d


def _yahoo(sym, rng="5y"):
    import updater as U
    df, _tz = U.yahoo_chart(sym, "1d", rng)
    df = df.copy()
    df["ts"] = pd.to_datetime(df.ts, utc=True)
    hold = timedelta(hours=24) if sym.endswith("=X") else timedelta(hours=7)
    df = df[df.ts + hold <= pd.Timestamp.now(tz="UTC")]       # drop a day still trading
    df.index = df.ts.dt.tz_localize(None).dt.normalize()
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    return df[~df.index.duplicated(keep="last")]


US_ALIAS = {"US_CRUDE_WTI": "CRUDE", "US_GOLD_COMEX": "GOLD", "US_SILVER": "SILVER", "US_COPPER": "COPPER", "US_NATGAS": "NATGAS",
            "US_ES": "ES", "US_NQ": "NQ", "US_YM": "YM", "US_RTY": "RTY", "US_ZN_10Y": "ZN", "US_ZB_30Y": "ZB", "IDX_DXY": "DXY",
            "US_TNX_10Y_yield": "TNX", "US_VIX_cash": "VIX"}      # researcher data names -> keys in YAHOO


def bars(name, ttl=900):
    """Live closed bars for a researcher data name (e.g. BTCUSDT_1d, ETHUSDT_4h, NIFTY_1d, US_SPX_cash_1d, FX_EURUSD_1d)
    or a dashboard market key (BTC, GOLD, NIFTY, RELIANCE ...) - daily unless the name says 4h."""
    c = _C["bars"].get(name)
    if c and time.time() - c[0] < ttl:
        return c[1]
    # 1 Dec 2026 (leak L3 / L4, FT001 'SOLUSDT_5m' went to Yahoo as an NSE stock): any _<n>m / _<n>h / _<n>d suffix is the timeframe
    base, tf = (name.rsplit("_", 1) if re.search(r"_\d{1,2}[mhd]$", name) else (name, "1d"))
    base = US_ALIAS.get(base, base)
    if base.startswith("EPB_"):                               # 24 Nov (leak L8): the EMA PB data folder's names (EPB_DOGEUSDT) = Binance futures DOGEUSDT
        base = base[4:]
    if base.endswith("USDT"):
        df = _binance(base, tf, 1000)
    elif base.upper() in CRYPTO:
        df = _binance(base.upper() + "USDT", tf, 1000)
    elif base.startswith("FX_"):
        df = _yahoo(base[3:] + "=X")
    elif base.startswith("ETF_"):
        df = _yahoo(base[4:])                                    # US ETFs from the researcher's data names (ETF_XLE -> XLE)
    elif base in YAHOO:
        df = _yahoo(YAHOO[base])
    else:                                                       # an NSE stock key from the dashboard
        df = _yahoo(base + ".NS")                     # yahoo_chart URL-quotes the symbol itself (M&M)
    _C["bars"][name] = (time.time(), df)
    return df


# ---------------- regime (official Regime Board maths) ----------------
def _adx(h, l, c, n=14):
    up, dn = h.diff(), -l.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0); ndm = dn.where((dn > up) & (dn > 0), 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / n, adjust=False).mean()
    pdi = 100 * pdm.ewm(alpha=1 / n, adjust=False).mean() / atr.replace(0, float("nan"))
    ndi = 100 * ndm.ewm(alpha=1 / n, adjust=False).mean() / atr.replace(0, float("nan"))
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, float("nan"))
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def regime_series(df):
    """Daily bars -> DataFrame[trend, vol] per day, as known at that day's CLOSE (Bullish / Sideways / Bearish x
    Very Volatile / Volatile / Normal / Calm). Needs ~220 days."""
    c, h, l = df.close.astype(float), df.high.astype(float), df.low.astype(float)
    lr = np.log(c / c.shift())
    vol20 = lr.rolling(20).std() * (252 ** 0.5)
    vp = vol20.rolling(252, min_periods=120).apply(lambda a: (a <= a[-1]).mean() * 100, raw=True)
    er = (c - c.shift(20)).abs() / c.diff().abs().rolling(20).sum().replace(0, float("nan"))
    adx = _adx(h, l, c)
    r20 = c / c.shift(20) - 1
    e200 = c / c.ewm(span=200, adjust=False).mean() - 1
    on = (er > 0.30) & (adx > 22.5)
    trend = np.where(on & (r20 > 0) & (e200 > 0), "Bullish", np.where(on & (r20 < 0) & (e200 < 0), "Bearish", "Sideways"))
    vol = np.where(vp >= 80, "Very Volatile", np.where(vp >= 60, "Volatile", np.where(vp >= 30, "Normal", "Calm")))
    out = pd.DataFrame({"trend": trend, "vol": vol}, index=df.index)
    out[vp.isna() | adx.isna()] = None
    return out


def regime_at(series, when):
    """Label known BEFORE an entry at `when`: the last daily close strictly before the entry's day."""
    if series is None or not len(series):
        return None, None
    d = pd.Timestamp(when).tz_localize(None) if pd.Timestamp(when).tzinfo else pd.Timestamp(when)
    s = series[series.index < d.normalize()]
    if not len(s) or s.iloc[-1].trend is None:
        return None, None
    return s.iloc[-1].trend, s.iloc[-1].vol


def _live_regime(key):
    c = _C["regime"].get(key)
    if c and time.time() - c[0] < 6 * 3600:
        return c[1]
    try:
        rs = regime_series(bars(key, ttl=6 * 3600))
    except Exception:
        rs = None
    _C["regime"][key] = (time.time(), rs)
    return rs


# ---------------- metrics ----------------
def metrics(rets):
    x = [float(v) for v in rets if v is not None and not (isinstance(v, float) and math.isnan(v))]
    n = len(x)
    if not n:
        return {"n": 0}
    g, l = sum(v for v in x if v > 0), -sum(v for v in x if v < 0)
    eq = np.cumsum(x); dd = float((eq - np.maximum.accumulate(np.concatenate([[0], eq]))[1:]).min()) if n else 0.0
    half = n // 2
    pf = lambda a: (round(sum(v for v in a if v > 0) / -sum(v for v in a if v < 0), 2) if any(v < 0 for v in a) else (99.0 if any(v > 0 for v in a) else None))
    return {"n": n, "win": round(100 * sum(v > 0 for v in x) / n), "pf": round(g / l, 2) if l else (99.0 if g else None), "net": round(sum(x), 4),
            "avg": round(sum(x) / n, 5), "max_dd": round(dd, 4), "pf_last20": pf(x[-20:]), "pf_h1": pf(x[:half]) if half >= 5 else None,
            "pf_h2": pf(x[half:]) if n - half >= 5 else None}


def _in_line(sid, pf):
    """forward PF vs Backtest PF (app/fwdpause.py). None = no Backtest result."""
    if not sid:
        return None
    try:
        P = sys.modules.get("fwdpause") or importlib.import_module("fwdpause")
        return P.in_line(sid, pf) if hasattr(P, "in_line") else None
    except Exception:
        return None


def lifecycle(m, retired=False, sid=None):
    n, pf = m.get("n", 0), m.get("pf")
    if retired:
        return "Retired"
    if n >= 30 and pf is not None and pf < 0.8 or n >= 60 and pf is not None and pf < 1.0:
        return "Retired"
    if n >= 30 and pf is not None and pf >= 1.2 and (m.get("pf_h1") or 0) > 1 and (m.get("pf_h2") or 0) > 1 and _in_line(sid, pf):
        return "Graduate"   # 2026-11-24 (Nikhil): PF 1.2 (was 1.3) + In Line with the Backtest
    if n < 20:
        return "Forward"
    return "Watch"


# ---------------- forward runner ----------------
def _registry():
    reg = _jsafe(SPECS_REG, None)                         # 29 Nov: never replace an unreadable registry with the default
    if not reg:
        reg = {"batches": DEFAULT_BATCHES, "how": "The researcher adds a batch here when it writes new setups in the engine_rb format "
               "(E = [(id, name, kind, markets, func, p, neighbours, extra)], func(df, p, **kw) -> signal dict, engine.sim(df, S, market, crypto, bar_hours))."}
        _w(SPECS_REG, reg)
    # 2026-11-29 (Nikhil: "check leaks or unwanted trades which got stopped"): a researcher run had OVERWRITTEN specs.json and cut it
    # from ~280 batches to 1-5, so most researcher setups silently left the Lab. Guard: every batch ever seen is kept in specs_keep.json;
    # one that disappears from specs.json is put back on the next run, unless its folder is listed under "removed" or no longer exists.
    try:
        keep = _j(SPECS_KEEP, None) or {"batches": []}
        kk = lambda b: (os.path.normpath(b.get("dir", "")), b.get("specs"))
        removed = {os.path.normpath(x) for x in reg.get("removed") or []}
        cur = {kk(b) for b in reg.get("batches") or []}
        back = [b for b in keep["batches"] if kk(b) not in cur and os.path.normpath(b.get("dir", "")) not in removed
                and os.path.exists(os.path.join(MB, b.get("dir", ""), (b.get("specs") or "") + ".py"))]
        if back:
            reg["batches"] = (reg.get("batches") or []) + back
            reg["restore_log"] = ((reg.get("restore_log") or []) + [time.strftime("%Y-%m-%d %H:%M") + f" put back {len(back)} batch(es) that had disappeared from specs.json"])[-20:]
            _w(SPECS_REG, reg)
            _C["specs_restored"] = (time.time(), len(back))
        allb = {kk(b): b for b in keep["batches"]}
        allb.update({kk(b): b for b in reg.get("batches") or []})
        if len(allb) != len(keep["batches"]):
            _w(SPECS_KEEP, {"batches": list(allb.values()), "why": "every Lab batch ever registered (fwdlab._registry guard, 29 Nov 2026)"})
    except Exception as e:
        _C["specs_guard_error"] = str(e)[:160]
    return reg


def _mod(path, name):
    """Import a researcher module from its folder, reloaded when its file changes."""
    f = os.path.join(path, name + ".py")
    mt = os.path.getmtime(f)
    key = f + "|v2"                                       # v2: modules cached before the 15 Nov same-name fix were the wrong file
    if path in sys.path:                                  # 15 Nov: this batch's folder FIRST, so its own files win the import
        sys.path.remove(path)
    sys.path.insert(0, path)
    if MB not in sys.path:
        sys.path.insert(1, MB)
    c = _C["mods"].get(key)
    if c and c[0] == mt:
        return c[1]
    # a batch's own helper modules (ind.py, kuber.py ...) can share a name with an app module or another batch's helper:
    # hide every same-named module while this batch imports, then put the app's modules back (15 Nov: ks batch vs app/kuber.py)
    local = {x[:-3] for x in os.listdir(path) if x.endswith(".py")}
    saved = {}
    for nm in local:
        mm = sys.modules.get(nm)
        if mm is None or nm == name:
            continue
        if os.path.dirname(os.path.abspath(getattr(mm, "__file__", "") or "")) != os.path.abspath(path):
            saved[nm] = sys.modules.pop(nm)              # someone else's module with this name: hide it, restore after
        else:
            sys.modules.pop(nm)                         # this batch's own helper: drop it so an edited file is re-read
    # 15 Nov fix: batches reuse spec file names (specs_v, specs_y ...). The old code reloaded whatever module already held the name -
    # i.e. ANOTHER batch's file - so only the last batch per name ever ran (X07-X23, X28-X41 never reached the Lab). Always import
    # the module fresh from THIS folder; another batch's module with the name is set aside and put back afterwards.
    own = sys.modules.get(name)
    if own is not None:
        if os.path.dirname(os.path.abspath(getattr(own, "__file__", "") or "")) == os.path.abspath(path):
            sys.modules.pop(name)
        else:
            saved[name] = sys.modules.pop(name)
    importlib.invalidate_caches()
    try:
        m = importlib.import_module(name)
        if os.path.abspath(getattr(m, "__file__", "") or "") != os.path.abspath(f):
            raise ImportError(f"{name} resolved to {getattr(m, '__file__', '?')}, expected {f}")
    finally:
        for nm, mm in saved.items():
            sys.modules[nm] = mm
    _C["mods"][key] = (mt, m)
    return m


def _ctx(kind):
    return {"INDIAVIX": lambda: dict(vix=bars("INDIAVIX_1d")), "VIX": lambda: dict(vix=bars("US_VIX_cash_1d")),
            "VIX3M": lambda: dict(vix=bars("US_VIX_cash_1d"), vix3m=bars("US_VIX3M_cash_1d"))}[kind]()


def _stock_mtime():
    """Newest stock data file the stock books are built from (daily top-up: MASTER_BACKTESTER/tools/stock_topup.py)."""
    c = _C.get("stock_mt")
    if c and time.time() - c[0] < 600:
        return c[1]
    mt = 0.0                                              # only STOCK updates count (the gauge / funding parts must not rebuild every book)
    f = os.path.join(MB, "data", "nse_nifty500", "nifty500_daily_part_live.csv")
    if os.path.exists(f):
        mt = os.path.getmtime(f)
    try:
        us = (_j(os.path.join(MB, "data", "stock_topup_state.json"), {}).get("us") or {}).get("at")
        if us:
            mt = max(mt, datetime.fromisoformat(us).timestamp())
    except Exception:
        pass
    _C["stock_mt"] = (time.time(), mt)
    return mt


def _hook_rebuilds(batch_dir, name):
    """2026-11-24 (leak L3 / L4): True only when the batch's bars_hook REBUILDS <name> itself. Books that the hook only reads
    (built once by a script run by hand - mkbars.py, p888.py ...) must not be moved aside: nothing would make them again and the
    setup errors on every run (S261124-4, S261124-8, RT888, RT889 lost their bars this way on 24 Nov)."""
    for py in glob.glob(os.path.join(batch_dir, "specs*.py")):
        try:
            t = open(py, encoding="utf-8", errors="ignore").read()
        except Exception:
            continue
        i = t.find("def bars_hook")
        if i < 0:
            continue
        j = t.find("\ndef ", i + 10)
        body = t[i:j if j > 0 else len(t)].splitlines()
        for k, ln in enumerate(body):
            if name in ln:
                near = " ".join(body[k:k + 2])
                return not ("return pd.read_csv" in near and "to_csv" not in near)
        return "to_csv" in "\n".join(body)
    return False


def _book_refresh(batch_dir, name):
    """A batch caches its stock-book bars in <batch>/bars/BOOK_*.csv (some for a day, some for ever). When the stock data is newer,
    move the cache aside (bars/_stale/, never deleted) so the batch's own builder makes it again from the new data."""
    smt = _stock_mtime()
    src = ""                                              # move a cached stock panel only if this batch's code writes it again
    for py in glob.glob(os.path.join(batch_dir, "*.py")):
        try:
            t = open(py, encoding="utf-8", errors="ignore").read()
            src += t if "to_pickle" in t else ""
        except Exception:
            pass
    pans = [p for p in glob.glob(os.path.join(batch_dir, "bars", "panel_*.pkl")) if os.path.basename(p) in src or "panel_{" in src]
    for p in glob.glob(os.path.join(batch_dir, "bars", "panel_*.pkl")):      # a panel this batch only READS (copied in at test time):
        if p in pans:                                                       # take the newest same-named panel a builder batch made,
            continue                                                        # if it has the same shape (same tuple of frames)
        try:
            cands = [q for q in glob.glob(os.path.join(MB, "experiments", "*", "bars", os.path.basename(p))) if q != p and os.path.getmtime(q) > os.path.getmtime(p)]
            if not cands:
                continue
            q = max(cands, key=os.path.getmtime)
            memo = _C.setdefault("panel_tried", {})
            if memo.get(p) == (q, os.path.getmtime(q)):
                continue                                                    # already compared this pair - do not re-read 100+ MB each run
            memo[p] = (q, os.path.getmtime(q))
            a_, b_ = pd.read_pickle(p), pd.read_pickle(q)
            if type(a_) is type(b_) and (not isinstance(a_, tuple) or len(a_) == len(b_)):
                d = os.path.join(batch_dir, "bars", "_stale"); os.makedirs(d, exist_ok=True)
                import shutil
                shutil.copy2(p, os.path.join(d, os.path.basename(p))); shutil.copy2(q, p)
                f2 = os.path.join(batch_dir, "bars", name + ".csv")
                if os.path.exists(f2):
                    os.replace(f2, os.path.join(d, name + ".csv"))
        except Exception:
            pass
    rebuild = _hook_rebuilds(batch_dir, name)
    for f in ([os.path.join(batch_dir, "bars", name + ".csv")] if rebuild else []) + pans:
        try:                                              # the book's csv (only if the hook rebuilds it), and the stock panels some batches cache under bars/ too
            if os.path.exists(f) and os.path.getmtime(f) < smt:
                d = os.path.join(batch_dir, "bars", "_stale"); os.makedirs(d, exist_ok=True)
                os.replace(f, os.path.join(d, os.path.basename(f)))
        except Exception:
            pass


def _spread_live(name, fallback=None):
    """SPRD_<A>__<B> = synthetic long-A / short-B daily price, the researcher's formula (researcher_run_2026_11_19_1910/specs_x.py),
    rebuilt from the Lab's live daily bars for A and B."""
    try:
        a, b = name.split("_", 1)[1].split("__")
        A = bars(a).copy(); B = bars(b).copy()
        A.index = pd.to_datetime(A.index).normalize(); B.index = pd.to_datetime(B.index).normalize()
        A = A[~A.index.duplicated()]; B = B[~B.index.duplicated()]
        ix = A.index.intersection(B.index); A, B = A.loc[ix], B.loc[ix]
        ro = (A.open / A.close.shift(1) - 1) - (B.open / B.close.shift(1) - 1)
        rc = (A.close / A.close.shift(1) - 1) - (B.close / B.close.shift(1) - 1)
        P = 100 * (1 + rc.fillna(0)).cumprod(); O = P.shift(1) * (1 + ro)
        d = pd.DataFrame({"open": O, "close": P}).dropna(); d["high"] = d[["open", "close"]].max(axis=1); d["low"] = d[["open", "close"]].min(axis=1)
        d["volume"] = 1.0
        return d[["open", "high", "low", "close", "volume"]] if len(d) > 300 else fallback
    except Exception:
        return fallback


def _params(fn):
    try:
        import inspect
        return set(inspect.signature(fn).parameters)
    except Exception:
        return set()


class _VerifyTL(threading.local):    # 22 Nov: set only by app/engine_unify.py (identical-trade check) in ITS OWN thread:
    def __init__(self):               # {"engine": module, "since": "1900-01-01", "only": {ids}} - a Lab run in another thread is untouched
        self.d = {}

    def get(self, k, default=None):
        return self.d.get(k, default)


_VERIFY = _VerifyTL()


def _code_fp(fn):
    """Fingerprint of a strategy's own code (its signal function's source). The Lab freezes the first one it sees per strategy
    (fwdlab/fingerprints.json); a later change is flagged by the leak audit (L13) - the tested code must be the code that runs."""
    import hashlib, inspect
    try:
        return hashlib.sha1(inspect.getsource(fn).encode()).hexdigest()[:12]
    except Exception:
        return None


def run_forward(store, retired, errs):
    """Run every registered setup x setting x market on live bars; add trades entered on or after LAB_START."""
    reg = _registry()
    seen_strats = {}
    for b in reg.get("batches", []):
        path = os.path.join(MB, b["dir"])
        try:
            eng = _VERIFY.get("engine") or _mod(path, b["engine"]); sp = _mod(path, b["specs"])
            E = getattr(sp, b.get("list", "E"))
            hook = getattr(sp, "bars_hook", None)   # 2026-11-22: batch-built markets (PERP_*, BOOK_*, SPRD_* ...) - see below
        except Exception as e:
            errs.append(f"batch {b.get('id')}: {type(e).__name__}: {e}"[:200]); continue
        since = _VERIFY.get("since") or max(LAB_START, b.get("since") or LAB_START)
        if _VERIFY.get("only") and b.get("id") not in _VERIFY.get("only"):
            continue
        ev = getattr(eng, "ENGINE_VERSION", "own copy")    # 22 Nov: one shared engine (MASTER_BACKTESTER/engine/rb.py) - which one ran
        for e in E:
            try:
                eid, name, kind, mk, fn, p, nbrs, ex = e
                mk = [(x, None) if isinstance(x, str) else tuple(x)[:2] for x in mk]   # 2026-11-21: a batch (G01) listed markets as plain names - that crashed every Lab run from 11:10
            except Exception as ex_:
                errs.append(f"batch {b.get('id')} entry: {type(ex_).__name__}: {ex_}"[:200]); continue
            if kind != "single":
                continue                                        # pair / India intraday engines: not live yet
            for k, setting in enumerate((p,) + tuple(nbrs)):
                sid = f"{eid}@{setting}"
                seen_strats[sid] = {"batch": b["id"], "id": eid, "name": name, "setting": setting, "main": k == 0,
                                    "markets": [m for m, _ in mk], "engine": ev, "code": _code_fp(fn)}
                if sid in retired:
                    continue
                for m, _start in mk:
                    try:
                        # 2026-11-22 (Nikhil: "winning strategies are not moving to Kairos Lab"): researcher batches that trade a market
                        # they BUILD (perp bars with taker volume, monthly stock books, spreads) ship bars_hook(name) in their specs file.
                        # The Lab never called it, so X512 / X515 / X517 / X556 / X570 / X574 / X584 / X448 / X581SOL / X582BTC ... failed
                        # every run with a Yahoo / Binance error and never traded. Use the batch's own builder first.
                        if hook is not None and str(m).startswith("BOOK_"):
                            _book_refresh(path, m)              # 2026-11-22: rebuild a stock book once newer stock data arrives
                        df = hook(m) if hook is not None else None
                        if str(m).startswith("SPRD_"):         # 2026-11-22: the batch's spread uses data/clean files that stop in Aug -
                            df = _spread_live(m, df)           # same formula on live daily bars (data plumbing, rules unchanged)
                        if df is None:
                            df = bars(m)
                        pin = _VERIFY.get("pin")                # engine check: both engines must see the SAME bars (a book can be rebuilt between runs)
                        if pin is not None:
                            df = pin.setdefault(m, df)
                        if len(df) < (2 if str(m).startswith("BOOK_") else 60):   # 22 Nov: an event book (X337: 9 yearly bars) is short by design
                            continue
                        kw = {kk: vv for kk, vv in ex.items() if kk in ("sides", "time")}
                        if "ctx" in ex:
                            kw.update(_ctx(ex["ctx"]))
                        if "market" in _params(fn):          # 2026-11-22: X581 / X58x read per-coin data by market name (backtest passes it too)
                            kw["market"] = m
                        dl = str(df.index[-1])[:10]          # how fresh the bars are
                        if str(m).startswith("BOOK_") and hook is not None:   # a book's last bar is its last COMPLETED trade (a book that
                            bf = os.path.join(path, "bars", m + ".csv")      # sits out a month looks old): use the stock data it was built from
                            if os.path.exists(bf) and os.path.getmtime(bf) >= _stock_mtime() > 0:
                                dl = max(dl, datetime.fromtimestamp(_stock_mtime(), IST).strftime("%Y-%m-%d"))
                        seen_strats[sid].setdefault("data_last", {})[m] = dl
                        crypto = "USDT" in m; bh = 4 if m.endswith("_4h") else 1 if m.endswith("_1h") else 0.25 if m.endswith("_15m") else 24
                        Sg = fn(df, setting, **kw)
                        t = eng.sim(df, Sg, m.replace("_1d", "").replace("_cash", ""), crypto=crypto, bar_hours=bh)
                    except Exception as ex_:
                        errs.append(f"{sid} {m}: {type(ex_).__name__}: {ex_}"[:200]); continue
                    if not len(t):
                        continue
                    try:                                        # 2 Dec: a position opened before the start and still held at it
                        et_, xt_ = pd.to_datetime(t.entry_time), pd.to_datetime(t.exit_time)
                        cy = t[(et_ < pd.Timestamp(since)) & ((t.why == "end") | (xt_ >= pd.Timestamp(since)))]
                        if len(cy):
                            ts0, p0 = _carry_px(df, since)
                            for _, r in cy.iterrows():
                                if ts0 is None or pd.Timestamp(r.exit_time) < ts0:
                                    continue
                                key = f"{sid}|{m}|carry|{pd.Timestamp(r.entry_time).isoformat()}"
                                if store.get(key, {}).get("status") == "closed":
                                    continue
                                base = {"sid": sid, "src": "lab", "id": eid, "name": name, "setting": setting, "main": k == 0, "market": m,
                                        "why": r.why, "bars": None, "stop": float(r.stop) if "stop" in r and pd.notna(r.stop) else None,
                                        "now": float(df.close.iloc[-1]), "bar_hours": bh}
                                store[key] = _carry_rec(base, ts0, p0, "long" if r.side == "L" else "short", r.exit, r.entry_time,
                                                        float(r.entry), "open" if r.why == "end" else "closed", r.exit_time)
                    except Exception as ex_:
                        errs.append(f"{sid} {m} carry: {type(ex_).__name__}: {ex_}"[:200])
                    t = t[pd.to_datetime(t.entry_time) >= pd.Timestamp(since)]
                    for _, r in t.iterrows():
                        key = f"{sid}|{m}|{pd.Timestamp(r.entry_time).isoformat()}"
                        old = store.get(key)
                        if old and old.get("status") == "closed":
                            continue                            # closed trades are frozen
                        net = float(r.gross - r.costpart - (r.fund if "fund" in r else 0.0))
                        store[key] = {"sid": sid, "src": "lab", "id": eid, "name": name, "setting": setting, "main": k == 0,
                                      "market": m, "side": "long" if r.side == "L" else "short", "entry_time": str(r.entry_time),
                                      "exit_time": str(r.exit_time), "entry": float(r.entry), "exit": float(r.exit),
                                      "status": "open" if r.why == "end" else "closed", "why": r.why, "ret": round(net, 6),
                                      "bars": int(r.bars) if "bars" in r else None,
                                      # 22 Nov (Kairos opens to every qualified / shortlisted strategy, app/labrules.py): the stop set at
                                      # entry (engine rb-3) and the last close, so Kairos can size and fill the same trade
                                      "stop": float(r.stop) if "stop" in r and pd.notna(r.stop) else None,
                                      "now": float(df.close.iloc[-1]), "bar_hours": bh}
    return seen_strats


# ---------------- the MASTER_BACKTESTER dashboard's strategies (14 Nov, Nikhil: "get them over here, start testing and running") ----
POS_SCRIPTS = [   # scripts whose strategy list is defined before the line `rows = []` (that line starts their own backtest loop)
    {"id": "r75", "file": "experiments/research75/single_asset.py", "kind": "r75",
     "markets": ["NIFTY", "BANKNIFTY", "SPX", "NDX", "BTC", "ETH", "SOL"]},
    {"id": "cls", "file": "experiments/classics/classics.py", "kind": "classics",
     "markets": ["NIFTY", "BANKNIFTY", "SPX", "NDX", "BTC", "ETH", "SOL", "GOLD"]}]
LEG_MKTS = {"NIFTY", "BANKNIFTY", "BTC", "ETH", "SOL", "GOLD", "SPX", "NDX", "PAXG",            # single live markets only
            "DIXON", "DLF", "KALYANKJIL", "TRENT", "M&M", "ADANIENT", "TCS", "TECHM"}       # (baskets / portfolios skipped)
LEG_SKIP = {"cpr_multiframe", "peer_stocks", "ml_signal"}   # need intraday / other-symbol data or sklearn: backtest parity failed
LEG_FEED = {"GOLD": "PAXGUSDT"}       # the backtester's GOLD is PAXG (crypto/PAXG.csv), so the live feed is Binance PAXGUSDT
_D: dict = globals().get("_D") or {"t": 0.0, "ns": {}}


def _exec_defs(rel):
    """Run a backtest script's definitions only (everything before `rows = []`), never its own loop or file writes."""
    path = os.path.join(MB, rel)
    mt = os.path.getmtime(path)
    c = _D["ns"].get(rel)
    if c and c[0] == mt:
        return c[1]
    src = open(path).read()
    cut = src.index("\nrows = []")
    for d in (os.path.dirname(path), os.path.join(MB, "experiments", "research75")):
        if d not in sys.path:
            sys.path.insert(0, d)
    ns = {"__file__": path, "__name__": "fwdlab_defs"}
    exec(compile(src[:cut], path, "exec"), ns)
    _D["ns"][rel] = (mt, ns)
    return ns


CARRY_COST = 0.001      # 2 Dec 2026: a carried-in position is counted as if bought at the start bar's open: 0.05 % in + 0.05 % out


def _carry_px(df, since):
    """first bar at / after the forward start: its time and open price (the price a follower would have paid on day one)"""
    ix = pd.DatetimeIndex(df.index)
    k = int(ix.searchsorted(pd.Timestamp(since)))
    if k >= len(ix):
        return None, None
    return ix[k], float(df["open"].iloc[k])


def _carry_rec(base, t_start, p0, side, exit_px, orig_entry, orig_px, status, exit_time):
    """2 Dec 2026 (Nikhil: "many strategies in forward testing are not even started .. fill missing historical trades if we have the
    records"): a position the rule opened BEFORE its forward start and still held at the start used to be dropped, so 371 strategies
    showed 0 trades while in the market. It is now recorded once, from the start bar's open (only forward P&L counts), marked carried."""
    sg = 1.0 if side == "long" else -1.0
    ret = sg * (float(exit_px) / p0 - 1.0) - CARRY_COST if p0 else 0.0
    return dict(base, side=side, entry_time=str(t_start), exit_time=str(exit_time), entry=p0, exit=float(exit_px), status=status,
                ret=round(ret, 6), carried=True, orig_entry=str(orig_entry), orig_entry_price=orig_px)


def _segments(r, held, since):
    """Daily returns + held position -> trades: runs of same-sign exposure that start on or after `since`."""
    out, cur, acc, t0, side = [], 0, 1.0, None, None
    idx, hv, rv = list(r.index), np.sign(held.reindex(r.index).fillna(0).values), r.fillna(0).values
    for i, (s_, x) in enumerate(zip(hv, rv)):
        if s_ != cur:
            if cur != 0 and t0 is not None:
                out.append((t0, idx[i - 1], side, acc - 1, "closed"))
            acc, cur, t0, side = 1.0, s_, (idx[i] if s_ != 0 else None), ("long" if s_ > 0 else "short")
        if s_ != 0:
            acc *= (1 + x)
    if cur != 0 and t0 is not None:
        out.append((t0, idx[-1], side, acc - 1, "open"))
    sn = pd.Timestamp(since); res = [o for o in out if pd.Timestamp(o[0]) >= sn]
    for t0_, t1_, sd_, _r, st_ in out:                      # 2 Dec: a run that began before the start and was still on at the start
        if pd.Timestamp(t0_) < sn <= pd.Timestamp(t1_):
            k0 = next(i for i, d in enumerate(idx) if pd.Timestamp(d) >= sn); k1 = idx.index(t1_)
            acc2 = float(np.prod([1 + x for x in rv[k0:k1 + 1]])) if k1 >= k0 else 1.0
            res.append((idx[k0], t1_, sd_, acc2 - 1 - CARRY_COST, st_, t0_))
    return res


def _store_seg(store, sid, eid, name, mk, segs, src="lab"):
    for sg in segs:
        t0, t1, side, ret, st = sg[:5]
        key = f"{sid}|{mk}|{pd.Timestamp(t0).isoformat()}" + ("|carry" if len(sg) > 5 else "")
        if store.get(key, {}).get("status") == "closed":
            continue
        store[key] = {"sid": sid, "src": src, "id": eid, "name": name, "setting": None, "main": True, "market": mk, "side": side,
                      "entry_time": str(t0), "exit_time": str(t1), "status": st, "why": "position", "ret": round(float(ret), 6)}
        if len(sg) > 5:
            store[key].update(carried=True, orig_entry=str(sg[5]))


def run_daily(store, retired, errs):
    """research75 + classics position strategies, and every strategies/<name> engine with run_*_backtest(symbol, daily_path)."""
    strats = {}
    for sc in POS_SCRIPTS:
        try:
            ns = _exec_defs(sc["file"])
        except Exception as e:
            errs.append(f"{sc['id']}: {type(e).__name__}: {e}"[:200]); continue
        if sc["kind"] == "r75":
            items = [(num, name, g, None, "g") for num, name, g in ns.get("S", [])]
        else:
            items = [(num, name, fn, only, "pos") for num, name, fn, only in ns.get("POS", [])] + \
                    [(num, name, fn, None, "ev") for num, name, fn in ns.get("EV", [])]
        for num, name, fn, only, how in items:
            sid = f"{sc['id']}:{num}"
            strats[sid] = {"batch": sc["id"], "id": sid, "name": name, "setting": None, "main": True, "markets": sc["markets"]}
            if sid in retired:
                continue
            for mk in sc["markets"]:
                if _C.get("gate") is not None and _C["gate"].market_failed(sid, mk):
                    continue                                    # 19 Nov: this market's own backtest failed
                if (num == "#9" and mk not in ("NIFTY", "BANKNIFTY")) or (only == "nocrypto" and mk in ("BTC", "ETH", "SOL")) \
                        or (only == "us" and mk not in ("SPX", "NDX")):
                    continue
                try:
                    d = bars(mk).copy()
                    d.index = pd.to_datetime(d.index).normalize()
                    d.attrs["crypto"] = mk in ("BTC", "ETH", "SOL")
                    if num == "#9" and "VIX" in ns:
                        ns["VIX"] = bars("INDIAVIX").close.rename(None)
                    if how == "pos":
                        r, held = ns["run_pos"](d, fn(d).clip(lower=0)); tr = tdt = None
                    else:
                        r, held, tr, tdt = (tuple(fn(d)) + (None, None))[:4]
                    if tr is not None and tdt is not None and len(tr) == len(tdt):   # event strategy: its own trade list
                        for ret, dt in zip(list(tr), list(tdt)):
                            if pd.Timestamp(dt) >= pd.Timestamp(LAB_START):
                                key = f"{sid}|{mk}|{pd.Timestamp(dt).isoformat()}"
                                store[key] = {"sid": sid, "src": "bt", "id": sid, "name": name, "setting": None, "main": True,
                                              "market": mk, "side": "long", "entry_time": str(dt), "exit_time": str(dt),
                                              "status": "closed", "why": "event", "ret": round(float(ret), 6)}
                    else:
                        _store_seg(store, sid, sid, name, mk, _segments(r, held, LAB_START), src="bt")
                except Exception as e:
                    errs.append(f"{sid} {mk}: {type(e).__name__}: {e}"[:200])
    sdir = os.path.join(MB, "strategies")
    if MB not in sys.path:
        sys.path.insert(1, MB)
    for d in (os.path.join(MB, "engine"),):
        if d not in sys.path:
            sys.path.insert(1, d)
    tmp = os.path.join(OUT, "tmp"); os.makedirs(tmp, exist_ok=True)
    import re
    for name in sorted(os.listdir(sdir)) if os.path.isdir(sdir) else []:
        f = os.path.join(sdir, name, "backtest_swing.py")
        if not os.path.exists(f):
            continue
        src = open(f).read()
        m = re.search(r"^def (run_\w+)\(symbol, daily_path", src, re.M)
        if not m or name in LEG_SKIP:
            continue
        summ = os.path.join(MB, "results", name, "summary_results.csv")
        syms = []
        try:
            syms = sorted({str(x).upper() for x in pd.read_csv(summ)["symbol"].dropna().unique()} & LEG_MKTS)
        except Exception:
            pass
        sid = f"leg:{name}"
        strats[sid] = {"batch": "strategies", "id": sid, "name": (src.split('"""')[1].strip().splitlines()[0] if src.startswith('"""') else name)[:90],
                       "setting": None, "main": True, "markets": syms}
        if sid in retired or not syms:
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"leg_{name}", f)
            mod = importlib.util.module_from_spec(spec)
            sys.path.insert(0, os.path.dirname(f)); spec.loader.exec_module(mod)
            run = getattr(mod, m.group(1))
        except Exception as e:
            errs.append(f"{sid}: import {type(e).__name__}: {e}"[:200]); continue
        for sym in syms:
            try:
                live = bars(LEG_FEED.get(sym, sym))
            except Exception:
                continue                                        # a market with no live feed (e.g. MCX) - skipped
            p = os.path.join(tmp, f"{sym}.csv")
            live.reset_index().rename(columns={live.index.name or "index": "date", "t": "date"}).to_csv(p, index=False)
            try:
                cap0 = 200_000.0 if sym in ("NIFTY", "BANKNIFTY") else 100_000.0
                out = run(sym, p, capital=cap0)
                tr = out[0] if isinstance(out, tuple) else out
                cap = float(out[2]) if isinstance(out, tuple) and len(out) > 2 else 100_000.0
            except Exception as e:
                errs.append(f"{sid} {sym}: {type(e).__name__}: {e}"[:200]); continue
            if tr is None or not len(tr) or "entry_time" not in tr:
                continue
            pnl = tr["net_pnl"] if "net_pnl" in tr else tr.get("pnl")
            if pnl is None:
                continue
            tr = tr.assign(_r=pnl.astype(float) / cap0)
            tr = tr[pd.to_datetime(tr.entry_time) >= pd.Timestamp(LAB_START)]
            for _, x in tr.iterrows():
                key = f"{sid}|{sym}|{pd.Timestamp(x.entry_time).isoformat()}"
                if store.get(key, {}).get("status") == "closed":
                    continue
                st = "open" if str(x.get("exit_reason", "")) in ("end_of_data", "end", "eod_open") else "closed"
                store[key] = {"sid": sid, "src": "bt", "id": sid, "name": strats[sid]["name"], "setting": None, "main": True, "market": sym,
                              "side": str(x.get("side", "")), "entry_time": str(x.entry_time), "exit_time": str(x.get("exit_time")),
                              "status": st, "why": str(x.get("exit_reason", "")), "ret": round(float(x._r), 6)}
    return strats


# ---------------- TradingView ports: forward test of the Tuner's variants (14 Nov) ----------------
# The TradingView Tuner (MASTER_BACKTESTER/tradingview/tuner/tune.py) backtests once and writes forward.json:
# the author-default and the tuned setting of every candidate. Here each one runs on LIVE bars with the same
# TradingView-style broker; only trades that start after the variant's 'since' count. No backtest is repeated here.
TV_FWD = os.path.join(MB, "tradingview", "tuner", "forward.json")
TV_FEED = {"BTCUSDT": ("bn", "BTCUSDT"), "ETHUSDT": ("bn", "ETHUSDT"), "SOLUSDT": ("bn", "SOLUSDT"), "PAXGUSDT": ("bn", "PAXGUSDT"),
           "GOLD": ("bn", "PAXGUSDT"),             # the backtester's GOLD_1h is a copy of PAXGUSDT_1h
           "NIFTY": ("yh", "^NSEI"), "BANKNIFTY": ("yh", "^NSEBANK"), "US_ES": ("yh", "ES=F"), "US_NQ": ("yh", "NQ=F"),
           "US_GOLD_COMEX": ("yh", "GC=F"), "ETF_QQQ": ("yh", "QQQ")}
TV_EVERY, TUNE_EVERY = 600, 2 * 3600
_TV: dict = globals().get("_TV") or {"t": 0.0, "meta": {}, "tune_t": 0.0, "proc": None}


def _yh_intraday(sym, tf):
    import updater as U
    nse = sym.startswith("^NSE")
    df, _tz = U.yahoo_chart(sym, "15m" if nse else "60m", "60d" if nse else "730d")
    df = df.copy(); ts = pd.to_datetime(df.ts, utc=True)
    step = timedelta(minutes=15 if nse else 60)
    df = df[ts + step <= pd.Timestamp.now(tz="UTC")]; ts = ts[df.index]
    df.index = (ts.dt.tz_convert("Asia/Kolkata") if nse else ts).dt.tz_localize(None)   # NSE files are IST, others UTC
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    df = df[~df.index.duplicated(keep="last")]
    rule = {"1h": "1h", "4h": "4h", "15m": "15min"}.get(tf)
    if rule and not (tf == "1h" and not nse) and not (tf == "15m" and nse):
        df = df.resample(rule, label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
        df = df.iloc[:-1]                                       # the last bucket may still be filling
    return df


def tv_bars(market, tf):
    k = f"{market}|{tf}"
    c = _C["bars"].get("tv|" + k)
    if c and time.time() - c[0] < 540:
        return c[1]
    how, sym = TV_FEED[market]
    if how == "bn":
        df = _binance(sym, tf, 1500)
    elif tf == "1d":
        df = _yahoo(sym)
    else:
        df = _yh_intraday(sym, tf)
    _C["bars"]["tv|" + k] = (time.time(), df)
    return df


def run_tv(store, retired, errs):
    fw = _j(TV_FWD, {}).get("variants", [])
    if MB not in sys.path:
        sys.path.insert(1, MB)
    from tradingview.broker import Broker
    from tradingview import gauntlet as TG
    strats = {}
    for v in fw:
        short = v["strategy"].split("_")[0] if v["strategy"][:1] == "r" and v["strategy"][1:4].isdigit() else v["strategy"]
        gid = f"tv:{short}:{v['market']}:{v['tf']}"
        sid = f"{gid}:{v['variant']}"
        try:
            mod = importlib.import_module(f"tradingview.strategies.{v['strategy']}")
            title = (getattr(mod, "META", {}) or {}).get("title") or v["strategy"]
        except Exception as e:
            errs.append(f"{sid}: import {type(e).__name__}: {e}"[:200]); continue
        setting = ", ".join(f"{a}={b}" for a, b in (v.get("params") or {}).items()) or "author default"
        strats[sid] = {"batch": "tv", "id": gid, "name": f"{title} [{v['tf']}]"[:90], "setting": setting,
                       "main": v["variant"] == "default", "markets": [v["market"]], "since": v.get("since")}
        if sid in retired or v["market"] not in TV_FEED:
            continue
        try:
            df = tv_bars(v["market"], v["tf"])
            b = Broker(**TG.fair_broker(mod, v["market"])).run(df, mod.Strategy(df, **(v.get("params") or {})))
        except Exception as e:
            errs.append(f"{sid}: {type(e).__name__}: {e}"[:200]); continue
        since = pd.Timestamp(v.get("since") or LAB_START)
        rows = [dict(t, status="closed") for t in b.trades if t.get("entry_time") is not None and pd.Timestamp(t["entry_time"]) >= since]
        try:                                                    # 2 Dec: a position opened before the start and still held at it
            ts0, p0 = _carry_px(df, since)
            cy = [dict(t, status="closed") for t in b.trades if t.get("entry_time") is not None and pd.Timestamp(t["entry_time"]) < since
                  and t.get("exit_time") is not None and pd.Timestamp(t["exit_time"]) >= since]
            if b.pos and b.entry_time is not None and pd.Timestamp(b.entry_time) < since:
                cy.append({"dir": int(np.sign(b.pos)), "qty": abs(b.pos), "entry_time": b.entry_time, "exit_time": df.index[-1],
                           "entry_price": b.avg, "exit_price": float(df.close.iloc[-1]), "status": "open"})
            mg = {}                                             # pieces of one position (partial exits) -> one carried trade
            for t in cy:
                g = mg.setdefault(str(t["entry_time"]), dict(t, _q=0.0, _qx=0.0))
                q = abs(float(t.get("qty") or 1.0)); g["_q"] += q; g["_qx"] += q * float(t["exit_price"])
                if t["status"] == "open" or str(t["exit_time"]) > str(g["exit_time"]):
                    g["exit_time"] = t["exit_time"]
                if t["status"] == "open":
                    g["status"] = "open"
            cy = [dict(g, exit_price=g["_qx"] / g["_q"]) for g in mg.values() if g["_q"] > 0]
            for t in cy:
                if ts0 is None:
                    break
                key = f"{sid}|carry|{pd.Timestamp(t['entry_time']).isoformat()}"
                if store.get(key, {}).get("status") == "closed":
                    continue
                base = {"sid": sid, "src": "tv", "id": gid, "name": strats[sid]["name"], "setting": setting, "main": strats[sid]["main"],
                        "market": v["market"], "why": str(t.get("reason", "position"))}
                store[key] = _carry_rec(base, ts0, p0, "long" if t["dir"] > 0 else "short", t["exit_price"], t["entry_time"],
                                        float(t["entry_price"]), t["status"], t["exit_time"])
        except Exception as e:
            errs.append(f"{sid} carry: {type(e).__name__}: {e}"[:200])
        if b.pos and b.entry_time is not None and pd.Timestamp(b.entry_time) >= since:
            last = float(df.close.iloc[-1])
            rows.append({"dir": int(np.sign(b.pos)), "qty": abs(b.pos), "entry_time": b.entry_time, "exit_time": df.index[-1],
                         "entry_price": b.avg, "pnl": b.pos * (last - b.avg), "reason": "open", "status": "open"})
        mg = {}                     # 2 Dec: pieces of one position (partial exits / the open rest) share an entry time - add them up
        for t in rows:              # (before, each piece overwrote the last one, so only one piece's P&L was kept)
            g = mg.get(str(t["entry_time"]))
            if g is None:
                mg[str(t["entry_time"])] = dict(t, _n=abs(float(t["entry_price"]) * float(t["qty"])))
            else:
                g["pnl"] = float(g["pnl"]) + float(t["pnl"]); g["_n"] += abs(float(t["entry_price"]) * float(t["qty"]))
                if t["status"] == "open" or str(t.get("exit_time")) > str(g.get("exit_time")):
                    g["exit_time"] = t.get("exit_time")
                if t["status"] == "open":
                    g["status"], g["reason"] = "open", "open"
        for t in mg.values():
            key = f"{sid}|{pd.Timestamp(t['entry_time']).isoformat()}"
            if store.get(key, {}).get("status") == "closed" and t["status"] == "closed":
                continue
            notional = float(t["_n"]) or 1.0
            store[key] = {"sid": sid, "src": "tv", "id": gid, "name": strats[sid]["name"], "setting": setting, "main": strats[sid]["main"],
                          "market": v["market"], "side": "long" if t["dir"] > 0 else "short", "entry_time": str(t["entry_time"]),
                          "exit_time": str(t.get("exit_time")), "status": t["status"], "why": str(t.get("reason", "")),
                          "ret": round(float(t["pnl"]) / notional, 6)}
    return strats


# ---------------- "30 Crypto Strategies" book (15 Nov, Nikhil: "put this to research and testing") ----------------
# All 30 (plus the book's control runs) forward-tested on live Binance USD-M bars with the same engine as the backtest
# (MASTER_BACKTESTER/experiments/book30). Basis / OI strategies (S26, S27) need live perp-spot / OI feeds - not run here.
BOOK_DIR = os.path.join(MB, "experiments", "book30")
BOOK_START = "2026-11-15"
BOOK_EVERY = 600
_BK: dict = globals().get("_BK") or {"t": 0.0, "meta": {}}
BOOK_VERDICT = {}


def run_book30(store, retired, errs):
    if BOOK_DIR not in sys.path:
        sys.path.insert(0, BOOK_DIR)
    import engine30 as E30, strats30 as S30
    for m in (E30, S30):
        importlib.reload(m)
    verdict = _j(os.path.join(BOOK_DIR, "out", "verdicts.json"), {})
    bh = {"15m": 0.25, "1h": 1.0, "4h": 4.0, "1d": 24.0}
    strats, cache = {}, {}
    for sid, (fn, tf, mks, kw, title) in S30.REG.items():
        if sid.startswith(("S26", "S27")):
            continue
        gid = f"book:{sid}"
        strats[gid] = {"batch": "book30", "id": gid, "name": f"{sid} {title} [{tf}]"[:90], "setting": "book default",
                       "main": not sid.endswith(("c", "d")), "markets": [m.replace("USDT", "") for m in mks],
                       "verdict": verdict.get(sid)}
        if gid in retired:
            continue
        for mk in mks:
            try:
                k = (mk, tf)
                if k not in cache:
                    df = _binance(mk, tf, 1500); df.index.name = None
                    d1 = _binance(mk, "1d", 1000); d1.index = d1.index.normalize()
                    cache[k] = (df, d1)
                df, d1 = cache[k]
                # 22 Nov (Kairos Desk review): ask for the OPEN trade too - the Lab showed book:S02 with 0 trades while the Desk's live
                # rule (app/passbooks.py, same engine30 / strats30 code) held 2 open S02 shorts. Same call as passbooks.
                tr, op = E30.run(df, fn(df, {"d1": d1}, **kw), bar_hours=bh[tf], return_open=True)
                strats[gid].setdefault("data_last", {})[mk.replace("USDT", "")] = str(df.index[-1])[:10]
            except Exception as e:
                errs.append(f"{gid} {mk}: {type(e).__name__}: {e}"[:200]); continue
            if op and pd.Timestamp(op["entry_time"]) >= pd.Timestamp(BOOK_START):
                key = f"{gid}|{mk}|{pd.Timestamp(op['entry_time']).isoformat()}"
                if store.get(key, {}).get("status") != "closed":
                    store[key] = {"sid": gid, "src": "book", "id": gid, "name": strats[gid]["name"], "setting": "book default",
                                  "main": strats[gid]["main"], "market": mk.replace("USDT", ""), "side": "long" if op["side"] > 0 else "short",
                                  "entry_time": str(op["entry_time"]), "exit_time": "", "status": "open", "why": "open", "ret": None, "R": None}
            if not len(tr):
                continue
            tr = tr[tr.entry_time >= pd.Timestamp(BOOK_START)]
            last = df.index[-1]
            for x in tr.itertuples():
                key = f"{gid}|{mk}|{pd.Timestamp(x.entry_time).isoformat()}"
                if store.get(key, {}).get("status") == "closed":
                    continue
                st = "closed"                                   # the engine only reports finished trades
                store[key] = {"sid": gid, "src": "book", "id": gid, "name": strats[gid]["name"], "setting": "book default",
                              "main": strats[gid]["main"], "market": mk.replace("USDT", ""), "side": "long" if x.side > 0 else "short",
                              "entry_time": str(x.entry_time), "exit_time": str(x.exit_time), "status": st, "why": x.why,
                              "ret": round(float(x.ret), 6), "R": round(float(x.R), 3)}
    return strats


# ── Freqtrade repo strategies that passed the MASTER_BACKTESTER gauntlet (FINDINGS_freqtrade_strategies.md) ──
# Paper only. ReinforcedAverageStrategy (pandas port, checked against real freqtrade) on live Binance USD-M 4h bars.
FT_DIR = os.path.join(MB, "experiments", "freqtrade_lab")
FT_START = "2026-11-15"
FT_EVERY = 600
_FT: dict = globals().get("_FT") or {"t": 0.0, "meta": {}, "skip": []}
FT_MARKETS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "ADAUSDT", "AVAXUSDT", "BCHUSDT", "BNBUSDT", "DOGEUSDT", "HYPEUSDT",
              "LINKUSDT", "LTCUSDT", "NEARUSDT", "SUIUSDT", "TRXUSDT", "UNIUSDT", "XLMUSDT", "XMRUSDT", "XRPUSDT", "ZECUSDT"]


FT_STRATS = [   # (id, module, name, setting, timeframe, bars, verdict) - 15 Nov: CombinedBinHAndCluc added (PROVISIONAL)
    ("ft:ReinforcedAverage", "ras_port", "Freqtrade ReinforcedAverage - EMA 8/21 cross above 2-day SMA50 [4h]",
     "repo default (-20% stop, +50% target)", "4h", 1500, "PASS"),
    ("ft:CombinedBinHAndCluc", "cbc_port", "Freqtrade CombinedBinHAndCluc - Bollinger dip-buy [5m]",
     "repo default (-5% stop, +5% target, exit above BB mid in profit)", "5m", 1500, "PROVISIONAL")]


def run_freqtrade(store, retired, errs):
    if FT_DIR not in sys.path:
        sys.path.insert(0, FT_DIR)
    strats, skipped = {}, []
    for gid, modname, name, setting, tf, nbar, verdict in FT_STRATS:
        mod = importlib.reload(importlib.import_module(modname))
        strats[gid] = {"batch": "freqtrade", "id": gid, "name": name, "setting": setting,
                       "main": True, "markets": [m.replace("USDT", "") for m in FT_MARKETS], "verdict": verdict}
        if gid in retired:
            continue
        for mk in FT_MARKETS:
            try:
                df = _binance(mk, tf, nbar)
            except urllib.error.HTTPError as e:
                skipped.append(f"{mk} ({e.code})"); continue  # symbol not listed on Binance USD-M
            except Exception as e:
                errs.append(f"{gid} {mk}: {type(e).__name__}: {e}"[:200]); continue
            tr = mod.run(df[["open", "high", "low", "close", "volume"]])
            strats[gid].setdefault("data_last", {})[mk.replace("USDT", "")] = str(df.index[-1])[:10]   # 22 Nov: freshness for the Leak Audit
            if not len(tr):
                continue
            tr = tr[tr.entry >= pd.Timestamp(FT_START)]
            for x in tr.itertuples():
                key = f"{gid}|{mk}|{pd.Timestamp(x.entry).isoformat()}"
                if store.get(key, {}).get("status") == "closed":
                    continue
                st = "open" if x.why == "end" else "closed"
                store[key] = {"sid": gid, "src": "ft", "id": gid, "name": name, "setting": setting, "main": True,
                              "market": mk.replace("USDT", ""), "side": "long", "entry_time": str(x.entry),
                              "exit_time": "" if st == "open" else str(x.exit), "status": st, "why": x.why,
                              "ret": round(float(x.ret), 6)}
    _FT["skip"] = sorted(set(skipped))
    return strats



# 15 Nov (Nikhil: OI accumulation idea): OI Accumulation Box, 4 frozen versions on every NSE stock / index future, daily,
# from the daily F&O files. FINDINGS_oi_accumulation.md: DOES NOT PASS (fragile) - forward-tested as a lead. Paper only.
OIA_DIR = os.path.join(MB, "experiments", "oi_accumulation")
OIA_START = "2026-11-16"
_OIA: dict = globals().get("_OIA") or {"t": 0.0, "meta": {}}


def run_oiacc(store, retired, errs):
    if OIA_DIR not in sys.path:
        sys.path.insert(0, OIA_DIR)
    import oiacc_lab as OL
    importlib.reload(OL)
    strats = {}
    for gid, (name, t) in OL.run(ROOT).items():
        strats[gid] = {"batch": "oiacc", "id": gid, "name": name, "setting": "frozen 15 Nov (train to Mar 2026)",
                       "main": gid == "oiacc:main", "markets": sorted(set(t.sym))[:12] if len(t) else ["NSE F&O"], "verdict": "FAIL (lead)"}
        if gid in retired or not len(t):
            continue
        t = t[t.entry_time >= pd.Timestamp(OIA_START)]
        for x in t.itertuples():
            key = f"{gid}|{x.sym}|{pd.Timestamp(x.entry_time).isoformat()}"
            if store.get(key, {}).get("status") == "closed":
                continue
            st = "open" if x.why == "open" else "closed"
            store[key] = {"sid": gid, "src": "lab", "id": gid, "name": name, "setting": strats[gid]["setting"], "main": strats[gid]["main"],
                          "market": x.sym, "side": "long", "entry_time": str(x.entry_time), "exit_time": "" if st == "open" else str(x.exit_time),
                          "status": st, "why": x.why, "ret": round(float(x.ret), 6)}
    return strats

# 15 Nov: Binance futures stats (OI, long / short ratios) - the files X05 / X10 read stopped on 28 Oct. Top them up every 30 min.
_BM: dict = globals().get("_BM") or {"t": 0.0, "res": None}


def metrics_tick(errs):
    if time.time() - _BM["t"] < 1800 and _BM.get("v") == 3:   # v2 = windowed paging (fills the 28 Oct - 13 Nov gap)
        return _BM["res"]
    _BM["v"] = 3
    _BM["t"] = time.time()
    try:
        tools = os.path.join(MB, "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import binance_perp_history as BPH                 # 15 Nov: gold / silver perps - full history once, then new bars
        importlib.reload(BPH)
        _BM["perp"] = BPH.ensure()
        import binance_metrics_live as BML
        importlib.reload(BML)
        _BM["res"] = BML.topup_all()
    except Exception as e:
        errs.append(f"binance metrics top-up: {type(e).__name__}: {e}"[:200])
    return _BM["res"]

def tuner_tick():
    """The TradingView Tuner service: every 2 h start tune.py in the background (low priority, 25 min budget) if it is not
    running. It only backtests what it has never run (new candidates, researcher queue, changed code) - otherwise it exits."""
    p = _TV.get("proc")
    if p is not None and p.poll() is None:
        return "running"
    if time.time() - _TV["tune_t"] < TUNE_EVERY:
        return "idle"
    _TV["tune_t"] = time.time()
    import subprocess
    script = os.path.join(MB, "tradingview", "tuner", "tune.py")
    if not os.path.exists(script):
        return "missing"
    log = open(os.path.join(OUT, "tuner.log"), "a")
    log.write(f"\n--- {_now().isoformat()} start\n"); log.flush()
    _TV["proc"] = subprocess.Popen(["nice", "-n", "15", sys.executable, script, "--budget", "1500"], cwd=MB, stdout=log, stderr=log)
    return "started"


def collect_dashboard():
    """Every dashboard paper rule from the trade log, as lab records (money P&L, not %)."""
    out = []
    try:
        with open(TLOG, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    pnl = float(r["pnl"]) if r.get("pnl") not in (None, "") else None
                except Exception:
                    pnl = None
                out.append({"sid": "dash:" + r["rule"], "src": "dashboard", "id": r["rule"], "name": r.get("rule_label") or r["rule"],
                            "market": r.get("key") or r.get("market"), "side": r.get("side"), "entry_time": r.get("opened_ist"),
                            "exit_time": r.get("closed_ist"), "status": r.get("status"), "ret": pnl, "ccy": r.get("ccy"),
                            "r": r.get("r"), "group": r.get("group")})
    except Exception as e:
        S["errs"].append(f"trade log: {e}"[:160])
    return out


def _tag(rec):
    """Regime of the trade's market as known before its entry (daily bars of that market)."""
    m = str(rec.get("market") or "")
    key = m[:-3] + "_1d" if m.endswith("_4h") else m
    key = {"BTCUSDT_1d": "BTC", "ETHUSDT_1d": "ETH", "SOLUSDT_1d": "SOL", "PAXGUSDT_1d": "PAXG", "BTCUSDT": "BTC", "ETHUSDT": "ETH",
           "SOLUSDT": "SOL", "PAXGUSDT": "PAXG", "US_ES": "ES", "US_NQ": "NQ", "US_GOLD_COMEX": "GC", "ETF_QQQ": "QQQ"}.get(key, key)
    rs = _live_regime(key) if key else None
    t, v = regime_at(rs, rec["entry_time"]) if rec.get("entry_time") else (None, None)
    rec["trend"], rec["vol"] = t, v
    return rec


# ---------------- history regime map ----------------
def _clean_daily(market):
    """MASTER_BACKTESTER data/clean daily bars for a backtest market name."""
    import engine.clean_data as CD
    base = market.replace("_4h", "").replace("_1d", "")
    for cand in (f"{base}_1d", f"{base}_cash_1d", f"{base}USDT_1d", f"US_{base}_1d"):
        if os.path.exists(os.path.join(MB, "data", "clean", cand + ".csv")):
            d = CD.load(cand)
            d.index = pd.to_datetime(d.index).tz_localize(None) if getattr(d.index, "tz", None) else pd.to_datetime(d.index)
            return d
    return None


def history_map():
    """Tag every saved backtest trade with its regime and aggregate per strategy x regime."""
    if MB not in sys.path:
        sys.path.insert(1, MB)
    files = [f for f in glob.glob(os.path.join(MB, "experiments", "*", "out", "*_trades.csv")) +
             glob.glob(os.path.join(MB, "experiments", "*", "*_trades.csv")) if os.path.getsize(f) < 30e6]
    reg_cache, strat = {}, {}
    for f in files:
        try:
            t = pd.read_csv(f)
        except Exception:
            continue
        mcol = "market" if "market" in t.columns else "sym" if "sym" in t.columns else None
        if mcol is None or "entry_time" not in t.columns:
            continue
        if "net_pnl" in t.columns:
            ret = t.net_pnl.astype(float)
        elif "gross" in t.columns:
            ret = t.gross - t.get("costpart", 0) - t.get("fund", 0)
        else:
            continue
        sid = os.path.basename(f).replace("_trades.csv", "")
        exp = os.path.basename(os.path.dirname(f) if os.path.basename(os.path.dirname(f)) != "out" else os.path.dirname(os.path.dirname(f)))
        sid = f"{exp}:{sid}"
        rows = []
        for mk, g in t.assign(_ret=ret).groupby(mcol):
            if mk not in reg_cache:
                try:
                    d = _clean_daily(str(mk)); reg_cache[mk] = regime_series(d) if d is not None and len(d) > 260 else None
                except Exception:
                    reg_cache[mk] = None
            rs = reg_cache[mk]
            if rs is None:
                continue
            for et, rv in zip(g.entry_time, g._ret):
                tr, vo = regime_at(rs, et)
                if tr:
                    rows.append((tr, vo, float(rv), str(mk)))
        if len(rows) < 20:
            continue
        cell = {}
        for tr, vo, rv, mk in rows:
            for k in (f"{tr} · {vo}", tr, vo):
                cell.setdefault(k, []).append(rv)
        strat[sid] = {"n": len(rows), "all": metrics([r[2] for r in rows]), "cells": {k: metrics(v) for k, v in cell.items()},
                      "markets": sorted({r[3] for r in rows})}
    ideas = []
    for sid, s in strat.items():
        base = s["all"].get("pf") or 0
        for k, m in s["cells"].items():
            if "·" in k and m["n"] >= 15 and (m.get("pf") or 0) >= 1.3 and (m.get("pf") or 0) >= base + 0.3:
                ideas.append({"strategy": sid, "regime": k, "n": m["n"], "pf": m["pf"], "pf_all": base,
                              "idea": f"trade {sid} only in {k}: PF {m['pf']} on {m['n']} trades vs {base} overall - test with walk-forward"})
    ideas.sort(key=lambda x: -(x["pf"] or 0))
    cells_best = {}
    for sid, s in strat.items():
        for k, m in s["cells"].items():
            if "·" in k and m["n"] >= 15:
                cells_best.setdefault(k, []).append((m.get("pf") or 0, sid, m["n"]))
    gaps = [{"regime": k, "best": sorted(v, reverse=True)[0]} for k, v in cells_best.items() if sorted(v, reverse=True)[0][0] < 1.1]
    res = {"at": _now().isoformat(), "files": len(files), "strategies": strat, "regime_ideas": ideas[:40], "gaps": gaps}
    _w(os.path.join(OUT, "regime_map.json"), res)
    return res


# ---------------- one pass ----------------
def _pm(idx, sid):
    """Post-Mortem (docs/kairos/postmortem/_index.json) -> (top cause, date) for a Lab sid, or (None, None)."""
    v = idx.get(sid) if isinstance(idx, dict) else None
    if v is None and isinstance(idx, dict) and str(sid).startswith("dash:"):
        v = idx.get(str(sid)[5:].split(" (")[0])
    return ((v or {}).get("cause"), (v or {}).get("last_date")) if isinstance(v, dict) else (None, None)


def _gate():
    """2026-11-19 (Nikhil: "kairos lab should show failed backtested strategy, should not be queued for testing"): app/fwdgate.py."""
    import importlib as _il
    import fwdgate
    if os.path.getmtime(fwdgate.__file__) != _C.get("gate_mt"):
        _il.reload(fwdgate); _C["gate_mt"] = os.path.getmtime(fwdgate.__file__)
    return fwdgate


def run_once(do_map=False):
    errs = []
    store = _jsafe(os.path.join(OUT, "forward_trades.json"), {})     # 29 Nov: unreadable store -> skip the run, never empty it
    retired_real = _j(os.path.join(OUT, "retired.json"), {})
    FG = _gate()
    G = FG.gate()
    _C["gate"] = G
    retired = FG.Skip(retired_real, G)                   # runners skip retired setups AND setups whose backtest failed
    PMI = _j(os.path.join(ROOT, "docs", "kairos", "postmortem", "_index.json"), {})   # 21 Nov: Post-Mortem top cause per strategy
    metrics_tick(errs)                                   # fresh OI / long-short stats before X05 / X10 run
    strats = run_forward(store, retired, errs)
    try:                                                 # 22 Nov: freeze each strategy's code fingerprint the first time it runs
        fpf = os.path.join(OUT, "fingerprints.json"); FP = _j(fpf, {}); now = datetime.now(IST).strftime("%Y-%m-%d %H:%M")
        for sid_, v_ in strats.items():
            if not v_.get("code"):
                continue
            f_ = FP.get(sid_)
            if f_ is None:
                FP[sid_] = {"code": v_["code"], "engine": v_.get("engine"), "first": now}
            else:
                f_["now_code"], f_["now_engine"], f_["seen"] = v_["code"], v_.get("engine"), now
        _w(fpf, FP)
    except Exception as e:
        errs.append(f"fingerprints: {type(e).__name__}: {e}"[:200])
    dmeta = _j(os.path.join(OUT, "daily_strats.json"), {})
    if time.time() - _D["t"] >= DAILY_EVERY or not dmeta:
        _D["t"] = time.time()
        try:
            dmeta = run_daily(store, retired, errs)
            _w(os.path.join(OUT, "daily_strats.json"), dmeta)
        except Exception as e:
            errs.append(f"daily runners: {type(e).__name__}: {e}"[:200])
    strats.update(dmeta)
    tmeta = _TV["meta"]
    if time.time() - _TV["t"] >= TV_EVERY or not tmeta:
        _TV["t"] = time.time()
        try:
            tmeta = _TV["meta"] = run_tv(store, retired, errs)
        except Exception as e:
            errs.append(f"tradingview runner: {type(e).__name__}: {e}"[:200])
    strats.update(tmeta)
    bmeta = _BK["meta"]
    if time.time() - _BK["t"] >= BOOK_EVERY or not bmeta:
        _BK["t"] = time.time()
        try:
            bmeta = _BK["meta"] = run_book30(store, retired, errs)
        except Exception as e:
            errs.append(f"book30 runner: {type(e).__name__}: {e}"[:200])
    strats.update(bmeta)
    ometa = _OIA["meta"]
    if time.time() - _OIA["t"] >= 1800 or not ometa:
        _OIA["t"] = time.time()
        try:
            ometa = _OIA["meta"] = run_oiacc(store, retired, errs)
        except Exception as e:
            errs.append(f"oiacc runner: {type(e).__name__}: {e}"[:200])
    strats.update(ometa)
    fmeta = _FT["meta"]
    if time.time() - _FT["t"] >= FT_EVERY or not fmeta:
        _FT["t"] = time.time()
        try:
            fmeta = _FT["meta"] = run_freqtrade(store, retired, errs)
        except Exception as e:
            errs.append(f"freqtrade runner: {type(e).__name__}: {e}"[:200])
    strats.update(fmeta)
    try:
        tstate = tuner_tick()
    except Exception as e:
        tstate = "error"; errs.append(f"tuner: {type(e).__name__}: {e}"[:200])
    for v in store.values():                                  # open forward trades of a failed-backtest setup: stopped, kept as history
        if v.get("status") == "open" and v.get("src") != "dashboard" and G.failed(v.get("sid"), strats.get(v.get("sid"))):
            _bv = G.verdict(v.get("sid"), strats.get(v.get("sid")))
            v["status"], v["why"] = "stopped", ("stopped - paused: " + _bv[2] if _bv[0] == "Paused" else "stopped - backtest failed (19 Nov gate)")
    _w(os.path.join(OUT, "forward_trades.json"), store)
    lab = [_tag(dict(v)) for v in store.values()]
    dash = collect_dashboard()
    ccys = {}
    for r in dash:
        ccys.setdefault(r["sid"], set()).add(r.get("ccy") or "")
    for r in dash:                                            # a rule that trades in two currencies (Rs and $) is two records -
        if len(ccys[r["sid"]]) > 1:                             # P&L in different money cannot be added into one PF
            r["sid"] = f"{r['sid']} ({r.get('ccy') or '?'})"
    dash = [_tag(r) for r in dash]
    allrec = lab + dash
    by = {}
    for r in allrec:
        by.setdefault(r["sid"], []).append(r)
    table = []
    for sid, rs in by.items():
        cl = sorted([r for r in rs if r["status"] == "closed" and r.get("ret") is not None], key=lambda r: str(r.get("exit_time")))
        m = metrics([r["ret"] for r in cl])
        reg = {}
        for r in cl:
            if r.get("trend"):
                reg.setdefault(f"{r['trend']} · {r['vol']}", []).append(r["ret"])
        meta = strats.get(sid, {})
        bv = G.verdict(sid, meta)
        st = (("Paused" if bv[0] == "Paused" else "Failed Backtest") if bv[1] else lifecycle(m, retired=dict.__contains__(retired, sid), sid=sid))   # 24 Nov: Paused
        if st == "Retired" and not dict.__contains__(retired, sid) and sid.split(":")[0] != "dash":
            retired[sid] = {"at": _now().isoformat(), "metrics": m}
        per_mk = {}
        for r in cl:
            per_mk.setdefault(str(r["market"]), []).append(r["ret"])
        mk5 = {k: metrics(v) for k, v in per_mk.items() if len(v) >= 5}
        dur = {"markets_5plus": len(mk5), "profitable": sum(1 for m in mk5.values() if (m.get("pf") or 0) > 1)}   # durability across symbols
        table.append({"sid": sid, "src": rs[0]["src"], "id": rs[0]["id"], "name": rs[0]["name"], "setting": meta.get("setting"), "durability": dur,
                      "main": meta.get("main", True), "metrics": m, "status": st, "open": sum(1 for r in rs if r["status"] == "open"),
                      "backtest": bv[0], "backtest_why": bv[2], "post_mortem": _pm(PMI, sid)[0], "post_mortem_date": _pm(PMI, sid)[1],
                      "unit": "% of notional" if rs[0]["src"] in ("lab", "bt", "tv", "book", "ft") else (rs[0].get("ccy") or ""),
                      "data_last": min((meta.get("data_last") or {}).values(), default=None),
                      "by_regime": {k: metrics(v) for k, v in reg.items()},
                      # 2 Dec 2026 (leak L5): every market the setup RUNS on, not only the ones that have traded (book:S04 showed only SOL)
                      "markets": sorted({str(m) for m in (meta.get("markets") or [])} | {str(r["market"]) for r in rs})[:60]})
    for sid, meta in strats.items():                            # setups with no forward trade yet
        if sid not in by:
            bv = G.verdict(sid, meta)
            table.append({"sid": sid, "src": "ft" if meta.get("batch") == "freqtrade" else "book" if meta.get("batch") == "book30" else "tv" if meta.get("batch") == "tv" else "bt" if meta.get("batch") in ("r75", "cls", "strategies") else "lab", "id": meta["id"], "name": meta["name"], "setting": meta["setting"], "main": meta["main"],
                          "metrics": {"n": 0}, "status": (("Paused" if bv[0] == "Paused" else "Failed Backtest") if bv[1] else "Retired" if dict.__contains__(retired, sid) else "Forward"),
                          "backtest": bv[0], "backtest_why": bv[2], "post_mortem": _pm(PMI, sid)[0], "post_mortem_date": _pm(PMI, sid)[1], "open": 0, "unit": "% of notional",
                          "by_regime": {}, "markets": meta["markets"], "data_last": min((meta.get("data_last") or {}).values(), default=None)})
    # 2026-11-24 (Nikhil: "whatever is in Kairos should be shown in Forward Test also"): every Kairos Book rule gets a row
    # (a placeholder with 0 trades if it has not traded yet) and each row in the book is marked "kairos".
    try:
        import importlib
        dv = sys.modules.get("deskview") or importlib.import_module("deskview")
        if _C.get("dv_mt") != os.path.getmtime(dv.__file__):           # pick up edits to the book list without a restart
            importlib.reload(dv); _C["dv_mt"] = os.path.getmtime(dv.__file__)
        bk = _j(dv.BOOKS, {}) if "_j" in globals() else json.load(open(dv.BOOKS))
        rem = bk.get("remove") or {}
        rem = set(rem.keys()) if isinstance(rem, dict) else set(rem)
        bm = dv._book_meta()
        have = {x["sid"] for x in table}
        for rule in sorted((set(dv.LAB_SID) | set(bm)) - rem):
            mt = bm.get(rule) or {}
            lbl = dv.LABEL.get(rule) or mt.get("label") or rule
            tier = mt.get("tier") or dv.TIER.get(rule) or "Qualified"
            sids = list((mt.get("sids") or {}).values()) or [dv.LAB_SID.get(rule) or "dash:" + rule]
            for sid in sids:
                hits = [x for x in table if x["sid"] == sid or x["sid"].startswith(sid + " (")]
                if not hits:
                    hits = [{"sid": sid, "src": "dashboard", "id": rule, "name": lbl, "setting": None, "durability": {}, "main": True,
                             "metrics": {"n": 0}, "status": "Forward", "open": 0, "backtest": "Passed", "backtest_why": "in Kairos Book (" + tier + ")",
                             "post_mortem": None, "post_mortem_date": None, "unit": "", "by_regime": {}, "markets": [], "data_last": None}]
                    table.extend(hits)
                for x in hits:
                    x["kairos"] = {"rule": rule, "label": lbl, "tier": tier}
    except Exception as e:
        S["errs"].append(f"kairos rows: {type(e).__name__}: {e}"[:200])
    _w(os.path.join(OUT, "retired.json"), dict(retired))
    # leading variation per setup (forward), once each has 10+ trades
    var = {}
    for x in table:
        if x["src"] in ("lab", "bt", "tv", "book", "ft") and x["metrics"].get("n", 0) >= 10:
            var.setdefault(x["id"], []).append(x)
    leaders = []
    for i, xs in var.items():
        best = max(xs, key=lambda z: z["metrics"].get("pf") or 0)
        main = next((z for z in xs if z["main"]), None)
        if main and best["sid"] != main["sid"]:
            leaders.append({"setup": i, "main": main["sid"], "main_pf": main["metrics"].get("pf"), "leader": best["sid"],
                            "leader_pf": best["metrics"].get("pf"), "n": best["metrics"]["n"]})
    hist = _j(os.path.join(OUT, "regime_map.json"), {})
    if do_map or not hist:
        try:
            hist = history_map()
        except Exception as e:
            errs.append(f"history map: {type(e).__name__}: {e}"[:200])
    now_reg = {}
    for k in ("BTC", "ETH", "SOL", "GOLD", "SILVER", "CRUDE", "NIFTY", "BANKNIFTY", "ES", "NQ"):
        rs = _live_regime(k)
        if rs is not None and len(rs):
            now_reg[k] = f"{rs.iloc[-1].trend} · {rs.iloc[-1].vol}" if rs.iloc[-1].trend else None
    handoff = {"at": _now().isoformat(), "graduates": [x for x in table if x["status"] == "Graduate"],
               "retired": [{"sid": k, **v} for k, v in dict(retired).items()], "variation_leaders": leaders,
               "failed_backtest_not_run": sum(1 for x in table if x["status"] == "Failed Backtest"),
               "regime_ideas": (hist or {}).get("regime_ideas", [])[:20], "regime_gaps": (hist or {}).get("gaps", []),
               "regime_now": now_reg,
               "tradingview_tuner": {k: v for k, v in _j(os.path.join(MB, "tradingview", "tuner", "results.json"), {}).items() if k != "candidates"},
               "tuner_how": "To tune more TradingView ports, add {strategy, market, tf, params?} rows to MASTER_BACKTESTER/tradingview/tuner/queue.json; "
                            "the Tuner backtests each setting once (ledger), and Kairos Lab forward-tests the default + tuned variant.",
               "ask": "Confirm graduates out of sample and decide on Kairos (books.json); test regime-gate ideas with walk-forward; "
                      "write new setups for the regime gaps and for the regimes markets are in now; add every new batch to fwdlab/specs.json."}
    # 2026-11-22 (Nikhil: "winning strategies are not moving to Kairos Lab - don't make mistakes like these"): every backtest winner
    # must be forward-tested here. app/winnercheck.py lists winners that are blocked (gate error) or have no Lab code yet.
    try:
        import winnercheck as _wc
        if _C.get("wc_mt") != os.path.getmtime(_wc.__file__):
            importlib.reload(_wc); _C["wc_mt"] = os.path.getmtime(_wc.__file__)
        _wcr = _wc.check(table)
        handoff["winners_not_in_lab"] = [x for x in _wcr["rows"] if x["state"] in ("blocked", "stalled", "not_in_lab")]
        handoff["winners_counts"] = _wcr["counts"]
        if handoff["winners_not_in_lab"]:
            handoff["ask"] = ("PRIORITY FIRST: port every strategy in winners_not_in_lab to the engine_rb format with its FROZEN backtest rules "
                              "and register the batch in fwdlab/specs.json (state 'blocked' = Lab gate error: report it; 'stalled' = its data has no live feed: build / name a live source). Then: " + handoff["ask"])
    except Exception as e:
        errs.append(f"winnercheck: {type(e).__name__}: {e}"[:200])
    # 2026-11-29 (Nikhil: "place the missing ones and keep a monitoring system that we don't miss out"): every shortlisted idea that
    # is not on the Backtest page yet (app/btcoverage.py) goes to the Researcher FIRST, with why and what is needed.
    try:
        import btcoverage as _bc
        if _C.get("bc_mt") != os.path.getmtime(_bc.__file__):
            importlib.reload(_bc); _C["bc_mt"] = os.path.getmtime(_bc.__file__)
        _cov = _bc.coverage(MB, _bc.on_page_now(MB))
        need = {"no_file": "run the backtest (frozen rules, RULEBOOK.md) and save the trades",
                "no_trades": "the backtest took 0 trades - check the rules / data and re-run",
                "too_few": "fewer than 5 trades on every market - run it on the longest history / more markets",
                "money_format": "trades are rupee option P&L - add ret_pct (% of the margin used) to each trade",
                "plain_fail": "the registry asks for a re-test - re-run it and save the trades",
                "not_read": "the trades file is not in a format the Backtest builder reads - fix it",
                "unreadable": "the trades file cannot be read - fix it"}
        miss = [{"key": x["key"], "name": x["name"], "since": x["date"], "days": x.get("age_days"), "why": x.get("diagnosis"),
                 "do": need.get(x.get("code"), "")} for x in (_cov.get("groups") or {}).get("gap") or [] if x.get("code") != "pending"]
        handoff["missing_from_backtest"] = miss
        handoff["missing_how"] = ("Save trades as data/idea_trades/<ID>.json = {label, tf, trades:[{market, side, entry_time, exit_time, ret_pct}]} "
                                  "(or experiments/<run>/out/<ID>_trades.csv); the Backtest page scores it within minutes.")
        if miss:
            handoff["ask"] = (f"PRIORITY FIRST (no leaks): {len(miss)} shortlisted ideas are not on the Backtest page - work through "
                              "missing_from_backtest, oldest first, as each row's 'do' says. Then: " + handoff["ask"])
    except Exception as e:
        errs.append(f"btcoverage: {type(e).__name__}: {e}"[:200])
    _w(os.path.join(OUT, "for_researcher.json"), handoff)
    summary = {"at": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), "lab_start": LAB_START, "table": table,
               "open": [r for r in allrec if r["status"] == "open"][-200:],
               "closed": sorted([r for r in allrec if r["status"] == "closed"], key=lambda r: str(r.get("exit_time")))[-200:],
               "counts": {"strategies": len(table), "lab": sum(1 for x in table if x["src"] == "lab"), "backtester": sum(1 for x in table if x["src"] == "bt"), "tradingview": sum(1 for x in table if x["src"] == "tv"), "book30": sum(1 for x in table if x["src"] == "book"), "freqtrade": sum(1 for x in table if x["src"] == "ft"),
                          "dashboard": sum(1 for x in table if x["src"] == "dashboard"), "kairos": len({(x.get("kairos") or {}).get("rule") for x in table if x.get("kairos")}),
                          **{s: sum(1 for x in table if x["status"] == s) for s in ("Forward", "Watch", "Graduate", "Retired", "Failed Backtest")},
                          "running": sum(1 for x in table if x["status"] in ("Forward", "Watch", "Graduate"))},
               "regime_now": now_reg, "history": {"at": (hist or {}).get("at"), "files": (hist or {}).get("files"),
                                                  "ideas": (hist or {}).get("regime_ideas", [])[:15], "gaps": (hist or {}).get("gaps", [])},
               "leaders": leaders, "errors": errs[:30],
               "tuner": {**{k: v for k, v in _j(os.path.join(MB, "tradingview", "tuner", "results.json"), {}).items() if k != "candidates"},
                         "state": tstate}}
    _w(os.path.join(OUT, "summary.json"), summary)
    try:                                                    # 2026-11-22 (Nikhil: "yes download data"): daily stock top-up after 17:30 IST
        import stocktopup as _stu
        if _C.get("stu_mt") != os.path.getmtime(_stu.__file__):
            importlib.reload(_stu); _C["stu_mt"] = os.path.getmtime(_stu.__file__)
        _stu.start()
    except Exception as e:
        _C["topup_err"] = f"{type(e).__name__}: {e}"[:200]
    try:                                                    # 2026-11-22 (Nikhil: "keep one way to keep the code"): a NEW batch that
        import engine_unify as _eu                          # pasted its own engine copy is checked (identical trades) and pointed
        if _C.get("eu_mt") != os.path.getmtime(_eu.__file__):   # at the shared engine - at most 3 a run, once an hour
            importlib.reload(_eu); _C["eu_mt"] = os.path.getmtime(_eu.__file__)
        if time.time() - _C.get("eu_t", 0) >= 3600:
            _C["eu_t"] = time.time(); _eu.auto()
    except Exception as e:
        _C["unify_err"] = f"{type(e).__name__}: {e}"[:200]
    try:                                                    # 2026-11-22 (Nikhil: "create a regular audit for these leaks"): app/leakaudit.py
        import leakaudit as _la                             # every 15 min: every place a backtest winner can stop silently
        if _C.get("la_mt") != os.path.getmtime(_la.__file__):
            importlib.reload(_la); _C["la_mt"] = os.path.getmtime(_la.__file__)
        _la.tick(summary, locals().get("_wcr"))
    except Exception as e:
        _C["leak_err"] = f"{type(e).__name__}: {e}"[:200]
    return summary


def _work(do_map):
    try:
        with _LOCK:
            run_once(do_map)
        S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {e}"[:200]
    finally:
        S["busy"] = False


def tick(force=False):
    if S.get("busy") or (not force and time.time() - S["t"] < EVERY):
        return False
    S["t"] = time.time(); S["busy"] = True
    do_map = force or time.time() - S["map_t"] >= MAP_EVERY
    if do_map:
        S["map_t"] = time.time()
    S["thread"] = threading.Thread(target=_work, args=(do_map,), name="fwdlab", daemon=True)
    S["thread"].start()
    return True


def api(strategy=None):
    s = _j(os.path.join(OUT, "summary.json"), {})
    s["busy"], s["err"] = S.get("busy"), S.get("err")
    if strategy:
        s["detail"] = next((x for x in s.get("table", []) if x["sid"] == strategy), None)
        hm = _j(os.path.join(OUT, "regime_map.json"), {}).get("strategies", {})
        s["detail_history"] = {k: v for k, v in hm.items() if strategy.split("@")[0].replace("dash:", "") in k}
    return s
