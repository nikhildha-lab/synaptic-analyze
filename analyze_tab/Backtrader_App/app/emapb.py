"""EMA PULLBACK - live paper rule (2026-11-11, Nikhil: "onboard this strategy for top 20 crypto coins and gold", with the PDF
"EMA 20/50/200 Pullback Strategy" of 11 Nov 2026). PROVISIONAL, record only, never orders.

PDF backtest (Binance spot, to 19 Oct 2026, $1000 x 40x): Gold (PAXG) 2020-26 PF 1.19 long + short (longs 1.74 / shorts 0.70), 5 of 7 years;
BTC / ETH / SOL lose at 40x and are about break-even with a fixed $ risk (PF 1.01 / 0.93 / 1.05). The other coins were never tested.

Rule (exactly the PDF's DEFAULT_CFG signal and exit logic, only the size differs):
  Charts  main 4h, confirmation 1h, exits walked on 5m candles. UTC, candle open times. EMA 20 / 50 / 200 on closes (ewm span, adjust=False).
  Long    4h candle closes > EMA200 and EMA20 > EMA50 > EMA200; its low touches EMA20, 50 or 200 and it closes back above that EMA, close in the
          upper half of the candle; at least one 1h candle inside it shows the same rejection at its own EMAs. Short = mirror.
  Days    no entries Saturday or Sunday (UTC, the entry time).
  Entry   open of the next 4h candle. One trade at a time per market.
  Stop    long: lowest low of the last 10 4h candles (incl. the signal candle) - 0.15 %; short: highest high + 0.15 %. Never widened.
  Exits   +1R: book 50 %, stop to entry + 0.10 % (covers fees); +2.5R: close the rest. Stop and target in the same 5m candle -> the stop first;
          a gap through the stop fills at the worse open.
  Time    no time stop (none in the PDF).
  Size    100 USDT x 5 = 500 USDT notional (desk standard; the PDF's $1000 x 40x is not used). At 5x the liquidation filter
          (stop must sit 0.2 % inside liquidation) only skips a stop wider than 19.3 %. Fees 0.05 % a side on notional.
Books   2026-11-11: three books run side by side, same rules, each its own record - "emapb" 4h / 1h (the PDF), "emapb_1h" 1h / 15m,
        "emapb_15m" 15m / 5m (Nikhil: "run on 15 min, 1 hour taking confirmation from 5 min and 15 min"). Swing stop = last 10 MAIN candles.
Markets top 20 coins by market cap (CoinGecko, refreshed daily; stablecoins, wrapped coins and gold tokens left out; must have a Binance USDT
        perpetual) + Gold as PAXGUSDT (the PDF's gold). Prices: Binance USD-M futures klines. Forward only: each market's first trade comes from
        the first 4h candle that closes after it was added.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "emapb")
FAPI = "https://fapi.binance.com/fapi/v1"
CFG = dict(swing_n=10, sl_buffer=0.0015, tp1_r=1.0, tp1_frac=0.5, be_buf=0.001, final_r=2.5,
           notional=500.0, leverage=5.0, mmr=0.005, liq_safety=0.002, fee=0.0005)
STABLE = {"USDT", "USDC", "USDS", "USDE", "DAI", "FDUSD", "PYUSD", "USD1", "TUSD", "USDD", "BUSD", "USDP", "GUSD", "FRAX", "USDG", "RLUSD", "USDF",
          "SUSDE", "SUSDS", "USDTB", "USDX", "USD0", "EURC", "BFUSD", "LUSD", "CRVUSD", "GHO", "USYC", "BUIDL", "USTB", "OUSG", "FIGR_HELOC"}
SKIP = {"WBTC", "WETH", "STETH", "WSTETH", "WEETH", "CBBTC", "RETH", "METH", "LBTC", "SOLVBTC", "BTCB", "JITOSOL", "MSOL", "BNSOL", "WBETH",
        "RSETH", "EZETH", "PAXG", "XAUT", "LEO", "WBT", "BGB", "OKB", "CRO", "GT", "KCS", "HTX"}
FALLBACK = ["BTC", "ETH", "XRP", "BNB", "SOL", "TRX", "HYPE", "ZEC", "XMR", "DOGE", "LINK", "ADA", "XLM", "BCH", "SUI", "AVAX", "LTC", "HBAR", "TON", "DOT"]
GOLD = ("GOLD", "PAXGUSDT")
EVERY = 300
S: dict = {"t": 0.0, "busy": False, "err": None, "errs": {}}
# 2026-11-11 (Nikhil: "run on 15 min, 1 hour taking confirmation from 5 min and 15 min"): two more books beside the PDF's 4h / 1h, same rules,
# each its own record. The PDF found both lower pairs losing (1h / 15m PF 0.81-0.95, 15m / 5m PF 0.33-0.84: fees bigger than the edge).
BOOKS = {"emapb": {"main": "4h", "conf": "1h", "every": 300},
         "emapb_1h": {"main": "1h", "conf": "15m", "every": 120},
         "emapb_15m": {"main": "15m", "conf": "5m", "every": 60},
         # 2026-11-12 (Nikhil: "yes add on dashboard"): CALM-MARKET SHORTS - same rule, SHORTS ONLY, crypto only (no Gold), and only when the
         # coin's 20-day realised volatility is in the bottom 15 % of its past 365 days (daily candles closed before the entry day).
         # Backtest (FINDINGS_ema_pullback_features.md): 4h PF 1.58 / 169 trades (crypto 1.66), 1h PF 1.26 / 579 trades (crypto 1.32),
         # both halves > 1.2 on 1h; vs all shorts 0.94 / 0.92. Record only.
         "emapb_cs": {"main": "4h", "conf": "1h", "every": 300, "sides": (-1,), "crypto_only": True, "calm_pct": 15},
         "emapb_1h_cs": {"main": "1h", "conf": "15m", "every": 120, "sides": (-1,), "crypto_only": True, "calm_pct": 15},
         # 2026-11-12 (Nikhil: "onboard this version also on the dashboard as EMAPBV3 ... run on 15 min, 1 hour and 4 hour, on Gold and top 20
         # crypto"): the BEST VERSION (EMA_Pullback_Best_Version.pdf / FINDINGS_ema_pullback_best_version.md) - LONGS only when RSI14 of the
         # signal candle > 55, SHORTS only when calm (volatility percentile < 15), no Gold shorts. Tested on 4h only (BTC/ETH/SOL/Gold PF 1.42;
         # top-20 altcoins PF 1.00); the 1h and 15m books are untested with these filters. Record only.
         "emapbv3_4h": {"main": "4h", "conf": "1h", "every": 300, "rsi_long": 55, "calm_pct": 15, "calm_side": -1, "no_gold_short": True,
                        # 2026-11-24 (Nikhil: "lets keep to those also bnb") - only the markets the backtest backed; open trades elsewhere still close normally
                        "only": ("BTC", "ETH", "SOL", "BNB", "GOLD")},
         "emapbv3_1h": {"main": "1h", "conf": "15m", "every": 120, "rsi_long": 55, "calm_pct": 15, "calm_side": -1, "no_gold_short": True},
         "emapbv3_15m": {"main": "15m", "conf": "5m", "every": 60, "rsi_long": 55, "calm_pct": 15, "calm_side": -1, "no_gold_short": True}}
PD = {"5m": "5min", "15m": "15min", "1h": "1h", "4h": "4h"}
BS: dict = {b: {"t": 0.0, "err": None} for b in BOOKS}
_LOCK = threading.Lock()


# ------------------------------------------------------------------ data
def _get(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "MarketPulse"}), timeout=timeout) as r:
        return json.loads(r.read())


def _klines(sym, interval, limit=1000, start=None):
    url = f"{FAPI}/klines?symbol={sym}&interval={interval}&limit={limit}" + (f"&startTime={int(start)}" if start is not None else "")
    rows = _get(url)
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "tc"])
    d = pd.DataFrame([r[:7] for r in rows], columns=["t", "open", "high", "low", "close", "volume", "tc"])
    d["t"] = pd.to_datetime(d.t, unit="ms"); d["tc"] = pd.to_datetime(d.tc, unit="ms")
    return d.set_index("t")[["open", "high", "low", "close", "tc"]].astype({"open": float, "high": float, "low": float, "close": float})


def _now():
    return pd.Timestamp.now(tz="UTC").tz_localize(None)


def _closed(d, now):
    return d[d.tc < now]


# ------------------------------------------------------------------ universe
_UNI: dict = {}

def _universe(st):
    """[(key, binance symbol)] - top 20 coins by market cap with a Binance USDT perpetual, + Gold. Refreshed once a day."""
    u = st.get("universe") or {}
    if _UNI.get("day") == _now().strftime("%Y-%m-%d") and _UNI.get("list"):          # shared by the three books
        st["universe"] = dict(_UNI)
        return [tuple(x) for x in _UNI["list"]]
    if u.get("day") == _now().strftime("%Y-%m-%d") and u.get("list"):
        _UNI.update(u)
        return [tuple(x) for x in u["list"]]
    perps = set()
    try:
        info = _get(f"{FAPI}/exchangeInfo", timeout=30)
        perps = {s["symbol"] for s in info.get("symbols", []) if s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and s.get("quoteAsset") == "USDT"}
    except Exception as e:
        S["errs"]["exchangeInfo"] = str(e)[:120]
    coins = []
    try:
        cg = _get("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=60&page=1", timeout=20)
        coins = [str(c.get("symbol", "")).upper() for c in cg]
        src = "coingecko"
    except Exception as e:
        S["errs"]["coingecko"] = str(e)[:120]
        coins, src = list(FALLBACK), "fallback list"
    out = []
    for c in coins:
        if c in STABLE or c in SKIP or c.startswith("USD") or any(k == c for k, _ in out):
            continue
        sym = next((s for s in (f"{c}USDT", f"1000{c}USDT") if not perps or s in perps), None)
        if sym is None:
            continue
        out.append((c, sym))
        if len(out) >= 20:
            break
    if not out:
        out = [(c, f"{c}USDT") for c in FALLBACK]
    out.append(GOLD)
    st["universe"] = {"day": _now().strftime("%Y-%m-%d"), "list": [list(x) for x in out], "src": src}
    _UNI.clear(); _UNI.update(st["universe"])
    return out


# ------------------------------------------------------------------ signals (the PDF's rejections() + build_signals(), same maths)
def _ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def _rejections(df):
    h, l, c = df["high"], df["low"], df["close"]
    e = {p: _ema(c, p) for p in (20, 50, 200)}
    rng = (h - l).replace(0, np.nan)
    lr = pd.Series(False, index=df.index); sr = pd.Series(False, index=df.index)
    for p in (20, 50, 200):
        lr |= (l <= e[p]) & (c > e[p])
        sr |= (h >= e[p]) & (c < e[p])
    lr &= ((c - l) / rng >= 0.5).fillna(False)
    sr &= ((h - c) / rng >= 0.5).fillna(False)
    valid = e[200].notna()
    return lr & valid, sr & valid, e


def signals(main, conf, tf="4h"):
    """One row per setup: sig_time (= the 4h candle's close = next candle's open), side, stop, plus EMAs for the record. CLOSED candles only."""
    lr, sr, e = _rejections(main)
    c = main["close"]
    up = (c > e[200]) & (e[20] > e[50]) & (e[50] > e[200])
    dn = (c < e[200]) & (e[20] < e[50]) & (e[50] < e[200])
    ls, ss = lr & up, sr & dn
    clr, csr, _ = _rejections(conf)
    bucket = conf.index.floor(PD[tf])
    ls &= clr.groupby(bucket).any().reindex(main.index, fill_value=False)
    ss &= csr.groupby(bucket).any().reindex(main.index, fill_value=False)
    n = CFG["swing_n"]
    lo = main["low"].rolling(n).min() * (1 - CFG["sl_buffer"])
    hi = main["high"].rolling(n).max() * (1 + CFG["sl_buffer"])
    rows = []
    for t in main.index[ls.values]:
        rows.append((t, t + pd.Timedelta(PD[tf]), 1, float(lo[t]), [round(float(e[p][t]), 6) for p in (20, 50, 200)]))
    for t in main.index[ss.values]:
        rows.append((t, t + pd.Timedelta(PD[tf]), -1, float(hi[t]), [round(float(e[p][t]), 6) for p in (20, 50, 200)]))
    rows = [r for r in rows if r[1].dayofweek not in (5, 6)]              # no Saturday / Sunday entries (UTC)
    return sorted(rows, key=lambda r: r[1])


def trend(main):
    """'up' / 'down' / 'mixed' on the last closed 4h candle - for the status table only."""
    c = main["close"]; e = {p: _ema(c, p) for p in (20, 50, 200)}
    if c.iloc[-1] > e[200].iloc[-1] and e[20].iloc[-1] > e[50].iloc[-1] > e[200].iloc[-1]:
        return "up"
    if c.iloc[-1] < e[200].iloc[-1] and e[20].iloc[-1] < e[50].iloc[-1] < e[200].iloc[-1]:
        return "down"
    return "mixed"


# ------------------------------------------------------------------ position walk (the PDF's simulate() loop for one trade, resumable)
def open_pos(key, sym, side, entry_t, entry, sl, why):
    risk = side * (entry - sl)
    if not np.isfinite(risk) or risk <= 0:
        return None, "stop on the wrong side of entry"
    sl_pct = risk / entry
    liq_dist = 1.0 / CFG["leverage"] - CFG["mmr"]
    if sl_pct > liq_dist - CFG["liq_safety"]:
        return None, f"stop {sl_pct * 100:.1f}% is beyond the 5x liquidation filter"
    qty = CFG["notional"] / entry
    return {"key": key, "sym": sym, "side": side, "opened": entry_t.strftime("%Y-%m-%d %H:%M"), "entry_ms": int(entry_t.value // 10**6),
            "entry": entry, "sl0": sl, "stop": sl, "sl_pct": round(sl_pct * 100, 3), "tp1": entry + side * CFG["tp1_r"] * risk,
            "tp2": entry + side * CFG["final_r"] * risk, "qty": qty, "left": qty, "partial": False, "fills": [],
            "liq": entry * (1 - side * liq_dist), "walked_ms": None, "why": why}, None


def walk(p, bars):
    """Advance an open position through closed 5m bars (DataFrame, index = open time). Returns the exit dict when it closes, else None."""
    sg = p["side"]
    hit = (lambda lvl, x: x <= lvl) if sg == 1 else (lambda lvl, x: x >= lvl)
    reach = (lambda lvl, x: x >= lvl) if sg == 1 else (lambda lvl, x: x <= lvl)
    for t, b in bars.iterrows():
        ms = int(t.value // 10**6)
        if ms < p["entry_ms"] or (p["walked_ms"] is not None and ms <= p["walked_ms"]):
            continue
        first = ms == p["entry_ms"]
        o, adv, fav = b.open, (b.low if sg == 1 else b.high), (b.high if sg == 1 else b.low)
        p["walked_ms"] = ms
        tstr = t.strftime("%Y-%m-%d %H:%M")
        if not first and hit(p["liq"], o) and hit(p["stop"], o):
            return _close(p, p["liq"], "liquidated", tstr)
        if hit(p["stop"], adv):
            px = o if (not first and hit(p["stop"], o)) else p["stop"]
            return _close(p, px, "cost-covered" if p["partial"] else "stop", tstr)
        if not p["partial"] and reach(p["tp1"], fav):
            q = p["qty"] * CFG["tp1_frac"]
            p["fills"].append([p["tp1"], q, "tp1", tstr]); p["left"] -= q; p["partial"] = True
            p["stop"] = p["entry"] * (1 + sg * CFG["be_buf"])
            if hit(p["stop"], adv):
                return _close(p, p["stop"], "cost-covered", tstr)
            if reach(p["tp2"], fav):
                return _close(p, p["tp2"], "target", tstr)
            continue
        if p["partial"] and reach(p["tp2"], fav):
            return _close(p, p["tp2"], "target", tstr)
    return None


def _money(p, last_px=None):
    """Net $ of the fills so far (+ the rest marked at last_px when given), after 0.05 % a side."""
    fills = list(p["fills"]) + ([[last_px, p["left"], "mark", ""]] if last_px is not None and p["left"] > 0 else [])
    gross = sum(p["side"] * (px - p["entry"]) * q for px, q, *_ in fills)
    cost = CFG["fee"] * p["entry"] * p["qty"] + sum(CFG["fee"] * px * q for px, q, *_ in fills)
    return round(gross - cost, 2)


def _close(p, px, why, tstr):
    p["fills"].append([px, p["left"], why, tstr]); p["left"] = 0.0
    risk_usd = abs(p["entry"] - p["sl0"]) * p["qty"]
    net = _money(p)
    return dict(p, status="closed", closed=tstr, exit=px, exit_reason=why, pnl=net, r=round(net / risk_usd, 2) if risk_usd else None)


# ------------------------------------------------------------------ state
def _p(book="emapb"):
    return os.path.join(OUT if book == "emapb" else os.path.join(ROOT, "data_store", "livedesk", book), "state.json")


def _load(book="emapb"):
    try:
        return json.load(open(_p(book)))
    except Exception:
        return {"trades": [], "pos": {}, "last_bar": {}, "busy_ms": {}, "mkt": {}, "px": {}, "log": [], "started": _now().strftime("%Y-%m-%d %H:%M")}


def _save(st, book="emapb"):
    os.makedirs(os.path.dirname(_p(book)), exist_ok=True)
    tmp = _p(book) + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1, default=str); os.replace(tmp, _p(book))


def _log(st, msg):
    st.setdefault("log", []).append(f"{_now():%Y-%m-%d %H:%M} {msg}")
    st["log"] = st["log"][-200:]


def _walk_live(st, key, now):
    """Walk one open position through 5m candles up to now; record it when it closes."""
    p = st["pos"].get(key)
    if not p:
        return
    start = p["walked_ms"] + 1 if p["walked_ms"] is not None else p["entry_ms"]
    for _ in range(20):                                               # 1,500 x 5m = 5 days a page
        b = _closed(_klines(p["sym"], "5m", 1500, start), now)
        if b.empty:
            break
        x = walk(p, b)
        if x:
            st["trades"].append(x); st["pos"].pop(key, None)
            st["busy_ms"][key] = int(pd.Timestamp(x["closed"]).value // 10**6)
            _log(st, f"CLOSE {key} {'long' if x['side'] == 1 else 'short'} @ {x['exit']:.6g} ({x['exit_reason']}) ${x['pnl']}")
            return
        start = p["walked_ms"] + 1
        if len(b) < 1500:
            break


_VP: dict = {}


def vol_pct(sym, day):
    """Volatility percentile known at 00:00 UTC of `day`: 20-day realised vol of daily closes BEFORE that day, ranked within its own
    previous 365 values (0-100). Same maths as the backtest (ema_pullback_features.py). Cached per symbol per day."""
    k = (sym, str(day)[:10])
    if k in _VP:
        return _VP[k]
    d = _klines(sym, "1d", 700)
    d = d[d.index < pd.Timestamp(day)]
    r = np.log(d.close).diff()
    rv = (r.rolling(20).std() * np.sqrt(365)).dropna()
    v = None
    if len(rv) >= 200:
        a = rv.values[-365:]                                     # = rolling(365, min_periods=200) in the backtest
        v = round(float((a[:-1] < a[-1]).mean() * 100), 1)
    if len(_VP) > 500:
        _VP.clear()
    _VP[k] = v
    return v


def rsi14(c):
    """Wilder RSI(14) of closes (same as the backtests)."""
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(); dn = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def _book_ok(book, key, sym, side, sig_t, rsi=None):
    """Extra filters of a book (sides / crypto only / RSI for longs / calm market). Returns (ok, note).
    calm_side: the calm filter applies only to that side (v3: shorts); without it, to every trade the book takes (the _cs books are shorts only)."""
    cfg = BOOKS[book]
    if side not in cfg.get("sides", (1, -1)):
        return False, "side not traded in this book"
    if cfg.get("crypto_only") and key == GOLD[0]:
        return False, "crypto only"
    if cfg.get("no_gold_short") and key == GOLD[0] and side == -1:
        return False, "no Gold shorts"
    if cfg.get("rsi_long") is not None and side == 1:
        if rsi is None or not np.isfinite(rsi):
            return False, "no RSI"
        if rsi <= cfg["rsi_long"]:
            return False, f"RSI {rsi:.0f} <= {cfg['rsi_long']}"
        return True, f"RSI {rsi:.0f} (> {cfg['rsi_long']})"
    if cfg.get("calm_pct") is not None and cfg.get("calm_side", side) == side:
        vp = vol_pct(sym, sig_t.floor("D"))
        if vp is None:
            return False, "no volatility history"
        if vp >= cfg["calm_pct"]:
            return False, f"volatility percentile {vp:.0f} >= {cfg['calm_pct']}"
        return True, f"volatility percentile {vp:.0f} (calm, < {cfg['calm_pct']})"
    return True, ""


def _market(st, key, sym, now, book="emapb"):
    tf, cf = BOOKS[book]["main"], BOOKS[book]["conf"]
    _walk_live(st, key, now)
    lb = st["last_bar"].get(key)
    last4 = (now - pd.Timedelta(PD[tf])).floor(PD[tf])               # the newest main-timeframe candle that has closed
    if lb is not None and pd.Timestamp(lb) >= last4:
        return
    main = _closed(_klines(sym, tf, 1000), now)
    conf = _closed(_klines(sym, cf, 1000), now)
    if len(main) < 260:
        st["mkt"][key] = {"sym": sym, "note": f"only {len(main)} {tf} candles - waiting for EMA 200 history"}
        st["last_bar"][key] = str(main.index[-1]) if len(main) else None
        return
    conf = conf[conf.index >= main.index[0]]
    sig = signals(main, conf, tf)
    rsi = rsi14(main.close) if BOOKS[book].get("rsi_long") is not None else None
    if lb is None:                                                    # first sight of this market: trade from the next main-timeframe close on
        st["last_bar"][key] = str(main.index[-1])
        _log(st, f"added {key} ({sym}) - trend {trend(main)}; first trade from the next {tf} close")
    else:
        for t, sig_t, side, sl, ema in sig:
            if t <= pd.Timestamp(lb):
                continue
            ok, note = _book_ok(book, key, sym, side, sig_t, float(rsi.get(t, np.nan)) if rsi is not None else None)
            if not ok:
                if "side not traded" not in note:
                    _log(st, f"skip {key} {'long' if side == 1 else 'short'} signal of {t:%m-%d %H:%M} - {note}")
                continue
            if st["pos"].get(key) or int(sig_t.value // 10**6) < st["busy_ms"].get(key, 0):
                _log(st, f"skip {key} {'long' if side == 1 else 'short'} signal of {t:%m-%d %H:%M} - a trade is open")
                continue
            nxt = main[main.index >= sig_t]
            if len(nxt):
                entry = float(nxt.open.iloc[0])
            else:
                f = _klines(sym, tf, 2)
                f = f[f.index == sig_t]
                if f.empty:
                    continue
                entry = float(f.open.iloc[0])
            why = (f"{tf} {t:%d %b %H:%M} UTC {'low touched' if side == 1 else 'high touched'} EMA 20/50/200 ({ema[0]:.6g} / {ema[1]:.6g} / {ema[2]:.6g}) "
                   f"and closed back {'above' if side == 1 else 'below'} in the {'upper' if side == 1 else 'lower'} half · {cf} confirmed" + (f" · {note}" if note else ""))
            p, err = open_pos(key, sym, side, sig_t, entry, sl, why)
            if err:
                _log(st, f"skip {key} signal of {t:%m-%d %H:%M}: {err}")
                continue
            st["pos"][key] = p
            _log(st, f"OPEN {key} {'long' if side == 1 else 'short'} @ {entry:.6g} stop {sl:.6g} ({p['sl_pct']}%) 1R {p['tp1']:.6g} 2.5R {p['tp2']:.6g}")
            _walk_live(st, key, now)
        st["last_bar"][key] = str(main.index[-1])
    last_sig = sig[-1] if sig else None
    st["mkt"][key] = {"sym": sym, "trend": trend(main), "close4h": float(main.close.iloc[-1]), "bar": str(main.index[-1]),
                      "last_signal": f"{'long' if last_sig[2] == 1 else 'short'} {last_sig[0]:%d %b %H:%M}" if last_sig else None}


def _work(book="emapb"):
    with _LOCK:
        st = _load(book); now = _now()
        for k in ("pos", "last_bar", "busy_ms", "mkt", "px"):
            st.setdefault(k, {})
        uni = _universe(st)
        try:
            st["px"] = {x["symbol"]: float(x["price"]) for x in _get(f"{FAPI}/ticker/price")}
        except Exception as e:
            S["errs"]["ticker"] = str(e)[:120]
        keys = {k: s for k, s in uni if not (BOOKS[book].get("crypto_only") and k == GOLD[0])}
        only = BOOKS[book].get("only")
        if only:                                                         # fixed list: keep it even if a coin drops out of the top 20
            umap = dict(uni)
            keys = {k: umap.get(k, GOLD[1] if k == GOLD[0] else f"{k}USDT") for k in only}
        st["markets_only"] = list(only) if only else None
        keys.update({k: p["sym"] for k, p in st["pos"].items()})
        if only:                                                         # drop old market rows for coins this book no longer watches
            st["mkt"] = {k: v for k, v in st["mkt"].items() if k in keys}
        keys.update({k: p["sym"] for k, p in st["pos"].items()})        # a coin that left the top 20 keeps being walked until its trade closes
        for key, sym in keys.items():
            try:
                _market(st, key, sym, now, book)
                S["errs"].pop(f"{book}:{key}", None)
            except Exception as e:
                S["errs"][f"{book}:{key}"] = f"{type(e).__name__}: {str(e)[:120]}"
        st["at"] = now.strftime("%Y-%m-%d %H:%M"); st["book"] = f"{BOOKS[book]['main']} / {BOOKS[book]['conf']}"
        _save(st, book)


def tick(force=False):
    """Run every book that is due (4h / 1h every 5 min, 1h / 15m every 2 min, 15m / 5m every minute)."""
    if S["busy"]:
        return False
    S["busy"] = True
    ran = False
    try:
        for b, cfg in BOOKS.items():
            if not force and time.time() - BS[b]["t"] < cfg["every"]:
                continue
            BS[b]["t"] = time.time(); ran = True
            try:
                _work(b); BS[b]["err"] = None
            except Exception as e:
                BS[b]["err"] = f"{type(e).__name__}: {str(e)[:160]}"
        S["t"] = time.time(); S["err"] = "; ".join(f"{b}: {v['err']}" for b, v in BS.items() if v["err"]) or None
    finally:
        S["busy"] = False
    return ran


_CC: dict = {}


def sym_of(key):
    """Binance perpetual for a market key (from any book's universe or open trades); GOLD -> PAXGUSDT."""
    if key == GOLD[0]:
        return GOLD[1]
    for b in BOOKS:
        st = _load(b)
        for k, s in ((st.get("universe") or {}).get("list") or []):
            if k == key:
                return s
        p = (st.get("pos") or {}).get(key)
        if p:
            return p["sym"]
    return f"{key}USDT"


def candles(sym, a0, a1):
    """Chart candles for app/tradecharts.py: [[epoch, o, h, l, c]] from a0 to a1 (epoch s); 15m up to 3 days, 1h up to 15, else 4h. Cached 60 s."""
    span = a1 - a0
    iv, step = ("5m", 300) if span <= 12 * 3600 else ("15m", 900) if span <= 3 * 86400 else (("1h", 3600) if span <= 15 * 86400 else ("4h", 14400))
    k = (sym, iv, int(a0) // 60, int(a1) // 60)
    h = _CC.get(k)
    if h and time.time() - h[0] < 60:
        return h[1], step
    d = _klines(sym, iv, 1000, int(a0) * 1000)
    d = d[d.index <= pd.Timestamp(a1, unit="s")]
    cs = [[int(t.value // 10**9), float(r.open), float(r.high), float(r.low), float(r.close)] for t, r in zip(d.index, d.itertuples())]
    if len(_CC) > 300:
        _CC.clear()
    _CC[k] = (time.time(), cs)
    return cs, step


def trades(book="emapb"):
    st = _load(book); out = list(st.get("trades", []))
    for k, p in (st.get("pos") or {}).items():
        px = (st.get("px") or {}).get(p["sym"])
        out.append(dict(p, status="open", now=px, pnl_open=_money(p, px) if px else None))
    return out


def api(q=None):
    book = q if q in BOOKS else "emapb"
    st = _load(book)
    return {"book": book, "tf": f"{BOOKS[book]['main']} / {BOOKS[book]['conf']}", "universe": st.get("universe"), "mkt": st.get("mkt"), "pos": st.get("pos"), "trades": st.get("trades", [])[-50:],
            "log": st.get("log", [])[-40:], "at": st.get("at"), "started": st.get("started"), "err": S.get("err"), "errs": S.get("errs")}
