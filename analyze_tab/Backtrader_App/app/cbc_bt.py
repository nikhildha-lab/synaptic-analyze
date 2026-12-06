"""BACKTEST: MapleStax CBC (candle-by-candle) on Gold, BTC, ETH, SOL, DASH, every timeframe (2026-11-11, Nikhil: "is this profitable on
any time frame for gold, btc, eth, sol, dash" - MapleStax CBC v2.00 TradingView indicator, YouTube a9nHd9cckCs). Research only, never orders.

The indicator draws signals; it has no entry / exit rules of its own. Its signal core, copied exactly:
  CBC state flips BULL when close > previous high, BEAR when close < previous low (strict breaks, v1.73), otherwise it keeps its state.
  HTF CBC = the same state on a higher timeframe. EMA cloud = EMA 9 vs EMA 20. VWAP (session, here the UTC day). EMA 200.
Tested as three rule sets (fixed before any result):
  V1 Flip       long on a bull flip, short on a bear flip, always in the market (stop-and-reverse)
  V2 HTF Agree  take an LTF flip only when the last CLOSED higher-timeframe CBC agrees; exit on the opposite LTF flip (then flat)
  V3 Full Stack V2 + EMA 9 above EMA 20 and close above VWAP for longs (mirror for shorts) - the indicator's status table all green / red
Exit = the opposite LTF flip (a close beyond the previous bar's low / high - a 1-bar trailing stop on the close). No target, no time stop.
Fills: signal on a bar's close, trade at the NEXT bar's open (exits too). Costs 0.05 % a side (0.10 % round trip); stress 2x / 3x.
Size: 100 USDT x 5 = 500 USDT notional a trade (project crypto rule) - results also in % per trade.
Look-ahead: the indicator's HTF CBC uses lookahead_on (it can show the forming HTF bar's state); here the HTF state is taken only from
HTF bars that have CLOSED by the LTF bar's close.
Data: MASTER_BACKTESTER data/clean (Binance spot BTC / ETH / SOL, PAXG for gold) from 2021-01-01; DASH 5-min from the Binance futures
monthly kline archive (downloaded on the Mac, cached). Timeframe pairs LTF -> HTF: 5m->15m, 15m->1h, 30m->2h, 1h->4h, 4h->1d, 1d->1w.
"""
from __future__ import annotations

import io
import json
import os
import time
import urllib.request
import zipfile

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "research", "cbc_bt")
CLEAN = os.path.expanduser("~/Documents/MASTER_BACKTESTER/data/clean")
START = "2021-01-01"
COST = 0.0010
NOTIONAL = 500.0
MARKETS = {"GOLD": "PAXGUSDT", "BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "DASH": "DASHUSDT"}
PAIRS = [("5m", "15min", "5min"), ("15m", "1h", "15min"), ("30m", "2h", "30min"), ("1h", "4h", "1h"), ("4h", "1D", "4h"), ("1d", "W-SUN", "1D")]
S: dict = {}


def _dash_5m():
    p = os.path.join(OUT, "DASHUSDT_5m.csv")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 7 * 86400:
        return pd.read_csv(p, parse_dates=["datetime"])
    frames = []
    for m in pd.period_range(START[:7], pd.Timestamp.utcnow().strftime("%Y-%m"), freq="M"):
        url = f"https://data.binance.vision/data/futures/um/monthly/klines/DASHUSDT/5m/DASHUSDT-5m-{m}.zip"
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read()
        except Exception:
            continue
        z = zipfile.ZipFile(io.BytesIO(raw)); nm = z.namelist()[0]
        with z.open(nm) as f:
            d = pd.read_csv(f, header=None)
        if not str(d.iloc[0, 0]).isdigit():
            d = d.iloc[1:]
        d = d.iloc[:, :6]; d.columns = ["t", "open", "high", "low", "close", "volume"]
        d = d.astype(float); ts = d.t.astype("int64"); ts = np.where(ts > 1e14, ts // 1000, ts)
        d["datetime"] = pd.to_datetime(ts, unit="ms"); frames.append(d[["datetime", "open", "high", "low", "close", "volume"]])
    if not frames:
        return None
    D = pd.concat(frames).drop_duplicates("datetime").sort_values("datetime")
    os.makedirs(OUT, exist_ok=True); D.to_csv(p, index=False)
    return D


def load(mkt):
    sym = MARKETS[mkt]
    if mkt == "DASH":
        d = _dash_5m()
    else:
        d = pd.read_csv(os.path.join(CLEAN, f"{sym}_5m.csv"), parse_dates=["datetime"])
    d = d[d.datetime >= START].set_index("datetime").sort_index()
    return d[["open", "high", "low", "close", "volume"]].astype(float)


def resample(d5, rule):
    if rule == "5min":
        return d5.copy()
    r = d5.resample(rule, label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return r.dropna()


def cbc_state(h, l, c):
    st = np.zeros(len(c), dtype=np.int8); s = 0
    for i in range(1, len(c)):
        if s >= 0 and c[i] < l[i - 1] and s != -1:
            s = -1
        elif s <= 0 and c[i] > h[i - 1] and s != 1:
            s = 1
        st[i] = s
    return st


def _cbc_exact(h, l, c):
    """Pine f_cbc_state: state starts false (bear); bear flip if state and close < low[1]; bull flip if not state and close > high[1]."""
    st = np.zeros(len(c), dtype=np.int8); s = False
    for i in range(1, len(c)):
        if s and c[i] < l[i - 1]:
            s = False
        if (not s) and c[i] > h[i - 1]:
            s = True
        st[i] = 1 if s else -1
    st[0] = -1
    return st


def frame(d5, ltf_rule, htf_rule):
    L = resample(d5, ltf_rule); Hh = resample(d5, htf_rule)
    lst = _cbc_exact(L.high.values, L.low.values, L.close.values)
    hst = _cbc_exact(Hh.high.values, Hh.low.values, Hh.close.values)
    lstep = pd.Timedelta(ltf_rule); hstep = pd.Timedelta("7D") if htf_rule.startswith("W") else pd.Timedelta(htf_rule)
    hl = pd.DataFrame({"hclose_t": Hh.index + hstep, "hst": hst}).sort_values("hclose_t")
    lt = pd.DataFrame({"lclose_t": L.index + lstep}).reset_index(drop=True)
    m = pd.merge_asof(lt, hl, left_on="lclose_t", right_on="hclose_t", direction="backward")      # last HTF bar CLOSED by this LTF close
    F = L.copy(); F["st"] = lst; F["hst"] = m["hst"].values
    F["ema9"] = F.close.ewm(span=9, adjust=False).mean(); F["ema20"] = F.close.ewm(span=20, adjust=False).mean()
    hlc3 = (F.high + F.low + F.close) / 3; day = F.index.floor("D")
    F["vwap"] = (hlc3 * F.volume).groupby(day).cumsum() / F.volume.groupby(day).cumsum().replace(0, np.nan)
    return F


def simulate(F, variant):
    o = F.open.values; c = F.close.values; st = F.st.values; hst = F.hst.values
    e9, e20, vw = F.ema9.values, F.ema20.values, F.vwap.values
    idx = F.index; n = len(F)
    flip = np.zeros(n, dtype=np.int8); flip[1:] = np.where(st[1:] != st[:-1], st[1:], 0)
    trades = []; pos = 0; ent = None
    for i in range(1, n - 1):
        f = flip[i]
        if f == 0:
            continue
        if pos != 0 and f == -pos:                                     # opposite LTF flip -> exit at next open
            px = o[i + 1]; trades.append((idx[ent], idx[i + 1], pos, o[ent], px)); pos = 0
        if pos == 0:
            ok = True
            if variant in ("V2", "V3"):
                ok = (not np.isnan(hst[i])) and hst[i] == f
            if ok and variant == "V3":
                ok = (e9[i] >= e20[i] and c[i] > vw[i]) if f == 1 else (e9[i] < e20[i] and c[i] < vw[i])
            if ok:
                pos = int(f); ent = i + 1
    T = pd.DataFrame(trades, columns=["entry_t", "exit_t", "side", "entry", "exit"])
    if not T.empty:
        T["ret"] = T.side * (T.exit / T.entry - 1)
        T["bars"] = ((T.exit_t - T.entry_t) / (idx[1] - idx[0])).round().astype(int)
    return T


def stats(T, cut):
    def one(x, mult=1.0):
        if x is None or x.empty:
            return {"n": 0}
        net = x.ret - COST * mult; w, l = net[net > 0].sum(), -net[net < 0].sum()
        return {"n": int(len(x)), "win": round(float((net > 0).mean() * 100), 1), "avg_pct": round(float(net.mean() * 100), 3),
                "pf": round(float(w / l), 2) if l > 0 else None, "sum_pct": round(float(net.sum() * 100), 1), "usd": round(float(net.sum() * NOTIONAL))}
    if T.empty:
        return {"n": 0}
    s = one(T); s["gross_avg_pct"] = round(float(T.ret.mean() * 100), 3)
    s["cost2x"] = one(T, 2); s["cost3x"] = one(T, 3)
    s["train"] = one(T[T.entry_t < cut]); s["test"] = one(T[T.entry_t >= cut]); s["test2x"] = one(T[T.entry_t >= cut], 2)
    s["minus_best3"] = one(T.sort_values("ret").iloc[:-3]) if len(T) > 3 else None
    s["years"] = {str(y): one(g) for y, g in T.groupby(T.entry_t.dt.year)}
    s["years_pos"] = sum(1 for v in s["years"].values() if v.get("n", 0) >= 10 and (v.get("avg_pct") or 0) > 0)
    s["years_n"] = sum(1 for v in s["years"].values() if v.get("n", 0) >= 10)
    s["long"] = one(T[T.side == 1]); s["short"] = one(T[T.side == -1])
    s["avg_bars"] = round(float(T.bars.mean()), 1)
    return s


def run(markets=None):
    t0 = time.time(); res = {"built": time.strftime("%Y-%m-%d %H:%M"), "cells": {}, "data": {}}
    allT = []
    for mkt in (markets or list(MARKETS)):
        try:
            d5 = load(mkt)
        except Exception as e:
            res["data"][mkt] = {"err": f"{type(e).__name__}: {str(e)[:120]}"}; continue
        if d5 is None or d5.empty:
            res["data"][mkt] = {"err": "no data"}; continue
        res["data"][mkt] = {"from": str(d5.index[0]), "to": str(d5.index[-1]), "bars5m": int(len(d5))}
        cut = d5.index[0] + (d5.index[-1] - d5.index[0]) * 0.7
        for ltf, htf, rule in PAIRS:
            F = frame(d5, rule, htf)
            for v in ("V1", "V2", "V3"):
                T = simulate(F, v)
                key = f"{mkt}|{ltf}|{v}"
                res["cells"][key] = stats(T, cut); res["cells"][key]["split"] = str(cut)[:10]
                if not T.empty:
                    allT.append(T.assign(mkt=mkt, tf=ltf, variant=v))
    os.makedirs(OUT, exist_ok=True)
    if allT:
        pd.concat(allT).to_csv(os.path.join(OUT, "trades.csv.gz"), index=False)
    res["secs"] = round(time.time() - t0, 1)
    json.dump(res, open(os.path.join(OUT, "results.json"), "w"), indent=1, default=str)
    return res


def lookahead_check(mkt="BTC", n=40, seed=3):
    """Cut the data at a signal bar, replace everything after it with random bars: the same flip (and HTF agreement) must still appear."""
    rng = np.random.default_rng(seed); d5 = load(mkt).iloc[-60000:]
    F = frame(d5, "15min", "1h"); st = F.st.values
    flips = [i for i in range(100, len(F) - 50) if st[i] != st[i - 1]]
    pick = rng.choice(flips, size=min(n, len(flips)), replace=False); ok = bad = 0
    for i in pick:
        t_end = F.index[i] + pd.Timedelta("15min")
        a = d5[d5.index < t_end].copy()
        fut = d5[d5.index >= t_end].iloc[:300].copy()
        noise = a.close.iloc[-1] * (1 + rng.normal(0, 0.004, len(fut))).cumprod()
        fut["open"] = noise; fut["close"] = noise * (1 + rng.normal(0, 0.001, len(fut)))
        fut["high"] = np.maximum(fut.open, fut.close) * 1.002; fut["low"] = np.minimum(fut.open, fut.close) * 0.998
        G = frame(pd.concat([a, fut]), "15min", "1h")
        j = G.index.get_loc(F.index[i])
        if G.st.values[j] == st[i] and G.st.values[j - 1] == st[i - 1] and (np.isnan(F.hst.values[i]) or G.hst.values[j] == F.hst.values[i]):
            ok += 1
        else:
            bad += 1
    return {"same": ok, "changed": bad}
