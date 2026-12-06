"""
CRASH-DAY CONTINUATION SHORT (C09) - PAPER ONLY, RECORD-ONLY (2026-11-14, found by the Strategy Researcher; Nikhil: "these decisions
should be taken by agent only").

Test: MASTER_BACKTESTER/FINDINGS_researcher_batch_2026_11_14.md (BTC / ETH / SOL daily 2017-26): 60 trades, PF 2.15, train 1.97 /
test 2.94, 2x / 3x costs 2.10 / 2.05, best 3 removed 1.70, 8 of 9 years, random entries -86 bp. PROVISIONAL (171 settings tried in
total). SOL loses (PF 0.84), so this records BTC and ETH only.
Rule (frozen):
  signal : a UTC day closes more than 2 x ATR14 below the prior close (ATR of the days before it) AND below its 50-day SMA
  entry  : short at the next UTC day's open
  stop   : entry + 2 x ATR14 (ATR through the signal day)       target : entry - 3 x ATR14 (1.5R)
  time   : out at the close of the 5th day (entry day = day 1)
  size   : 500 USDT notional (100 USDT x 5), 0.05 % a side
Live is a little stricter than the backtest: the stop and target are also checked on the entry day (the backtest checks from day 2).
Prices: Binance USD-M futures klines (1d for signals, 1h to walk stops / targets). One trade per coin at a time. Never places orders.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "crashshort")
MKTS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT"}
P, STOP_ATR, TGT_ATR, DAYS, NOTIONAL, COST = 2.0, 2.0, 3.0, 5, 500.0, 0.0005
EVERY = 300
IST = timezone(timedelta(hours=5, minutes=30))
S: dict = globals().get("S") or {"t": 0.0, "err": None}
_LOCK = threading.Lock()


def _load():
    try:
        return json.load(open(os.path.join(OUT, "state.json")))
    except Exception:
        return {"trades": [], "used": {}, "start": datetime.now(timezone.utc).strftime("%Y-%m-%d")}


def _save(st):
    os.makedirs(OUT, exist_ok=True)
    p = os.path.join(OUT, "state.json"); tmp = p + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1, default=str); os.replace(tmp, p)


def _klines(sym, interval, limit):
    url = f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval={interval}&limit={limit}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "MarketPulse"}), timeout=15) as r:
        rows = json.loads(r.read())
    return to_df(rows)


def to_df(rows):
    d = pd.DataFrame(rows).iloc[:, :7]
    d.columns = ["t", "open", "high", "low", "close", "volume", "tc"]
    d["t"] = pd.to_datetime(d.t, unit="ms", utc=True); d["tc"] = pd.to_datetime(d.tc, unit="ms", utc=True)
    d = d.set_index("t")
    d[["open", "high", "low", "close"]] = d[["open", "high", "low", "close"]].astype(float)
    return d


def signal(d1, now):
    """d1 = daily bars (may include today's forming bar). -> dict for the last CLOSED day, or None."""
    d = d1[d1.tc < now]                                   # closed days only
    if len(d) < 60:
        return None
    c, h, l = d.close, d.high, d.low
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()                           # value at i uses days <= i
    a0 = atr.shift(1)                                     # ATR known before the signal day
    sma50 = c.rolling(50).mean()
    i = len(d) - 1
    drop = c.iloc[i] - c.iloc[i - 1]
    ok = bool(drop < -P * a0.iloc[i] and c.iloc[i] < sma50.iloc[i])
    return {"day": d.index[i].strftime("%Y-%m-%d"), "ok": ok, "close": float(c.iloc[i]), "prev": float(c.iloc[i - 1]),
            "drop_atr": round(float(-drop / a0.iloc[i]), 2) if a0.iloc[i] else None, "atr": float(atr.iloc[i]),
            "sma50": float(sma50.iloc[i]), "below_sma50": bool(c.iloc[i] < sma50.iloc[i])}


def _pnl(entry, exit_):
    gross = (entry - exit_) / entry * NOTIONAL
    return round(gross - COST * NOTIONAL * (1 + exit_ / entry), 2)


def manage(t, h1, now):
    """Walk 1h bars from the entry: stop first, then target, then the time stop. Updates t in place."""
    t0 = pd.Timestamp(t["entry_utc"])
    bars = h1[(h1.index >= t0) & (h1.tc < now)]
    t_end = t0 + pd.Timedelta(days=DAYS)                  # close of day 5
    for ts, b in bars.iterrows():
        if ts >= t_end:
            break
        if b.high >= t["stop"]:
            return _close(t, t["stop"], "stop 2 ATR", ts)
        if b.low <= t["target"]:
            return _close(t, t["target"], "target 3 ATR", ts)
    if now >= t_end:
        last = bars[bars.index < t_end]
        px = float(last.close.iloc[-1]) if len(last) else float(h1.close.iloc[-1])
        return _close(t, px, "time stop (close of day 5)", t_end)
    px = float(h1.close.iloc[-1])
    t["now"] = px; t["pnl_open"] = _pnl(t["entry"], px)
    return t


def _close(t, px, why, ts):
    t.update(status="closed", exit=round(px, 6), exit_reason=why, closed=pd.Timestamp(ts).tz_convert(IST).strftime("%Y-%m-%d %H:%M"))
    t["pnl"] = _pnl(t["entry"], px); t["r"] = round(t["pnl"] / t["risk_money"], 3) if t.get("risk_money") else None
    t.pop("pnl_open", None)
    return t


def tick(force=False):
    if not force and time.time() - S["t"] < EVERY:
        return False
    with _LOCK:
        S["t"] = time.time()
        st = _load(); now = pd.Timestamp.now(tz="UTC")
        try:
            for k, sym in MKTS.items():
                d1 = _klines(sym, "1d", 120)
                h1 = _klines(sym, "1h", 24 * 8)
                for t in st["trades"]:
                    if t["mkt"] == k and t["status"] == "open":
                        manage(t, h1, now)
                sg = signal(d1, now)
                st.setdefault("signals", {})[k] = sg
                if not sg or not sg["ok"] or st["used"].get(k) == sg["day"] or sg["day"] < st.get("start", "0"):
                    continue
                if any(t["mkt"] == k and t["status"] == "open" for t in st["trades"]):
                    st["used"][k] = sg["day"]; continue
                nxt = d1[d1.index > pd.Timestamp(sg["day"], tz="UTC")]
                if not len(nxt):
                    continue
                entry = float(nxt.open.iloc[0]); t0 = nxt.index[0]
                stop, tgt = entry + STOP_ATR * sg["atr"], entry - TGT_ATR * sg["atr"]
                risk = round((stop - entry) / entry * NOTIONAL + COST * NOTIONAL * (1 + stop / entry), 2)
                t = {"mkt": k, "side": "short", "status": "open", "signal_day": sg["day"], "entry_utc": t0.isoformat(),
                     "opened": t0.tz_convert(IST).strftime("%Y-%m-%d %H:%M"), "entry": round(entry, 6), "stop": round(stop, 6),
                     "target": round(tgt, 6), "risk_money": risk,
                     "why": f"{sg['day']} closed {sg['drop_atr']} ATR below the prior close and below the 50-day SMA ({sg['sma50']:.2f})"}
                manage(t, h1, now)
                st["trades"].append(t); st["used"][k] = sg["day"]
            st["at"] = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"); S["err"] = None
        except Exception as e:
            S["err"] = f"{type(e).__name__}: {e}"[:200]
        _save(st)
    return True


def trades():
    return [t for t in _load().get("trades", []) if t.get("status") in ("open", "closed")]


def api():
    st = _load()
    return {"name": "Crash-Day Continuation Short (C09)", "record_only": True, "signals": st.get("signals", {}), "at": st.get("at"),
            "open": [t for t in st.get("trades", []) if t["status"] == "open"], "closed": [t for t in st.get("trades", []) if t["status"] == "closed"][-30:],
            "err": S.get("err"), "rule": __doc__.split("Rule (frozen):")[1].split("Prices:")[0].strip()}
