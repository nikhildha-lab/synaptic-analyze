"""SOL DAILY CBC FLIP - live paper rule (2026-11-11, Nikhil: "ok deploy for SOL on dashboard paper mode"). PROVISIONAL, record only, never orders.
Backtest: FINDINGS_maplestax_cbc.md (MapleStax CBC v2.00, V1 Flip on SOL 1d, Jan 2021 - Oct 2026 Binance spot): 387 trades, PF 1.32,
first 70 % 1.39 / last 30 % 1.08, 3x cost 1.27, best 3 removed 1.06, 6 / 6 years positive - but longs 1.92 / shorts 0.79 and the best of 90 cells.

Rule (exactly the tested V1):
  CBC state on SOLUSDT daily candles (UTC): turns BULL when a day closes above the previous day's high, BEAR when it closes below the
  previous day's low (TradingView f_cbc_state, strict breaks).
  Entry  on a flip, at the next day's open (00:00 UTC): long on a bull flip, short on a bear flip. Always in the market after the first flip
         (the opposite flip closes the trade and opens the reverse one at the same open).
  Stop   the opposite flip = a DAILY CLOSE beyond the previous day's low (long) / high (short); exit at the next open. Not an intraday stop.
  Target none. Time stop none.
  Size   100 USDT x 5 = 500 USDT notional. Costs 0.05 % a side.
Data: Binance USD-M futures SOLUSDT 1d klines (the backtest used spot; the two track within a few basis points). Forward-only: the first
paper trade opens at the first flip after deployment.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timezone

import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "cbcsol")
SYM = "SOLUSDT"
NOTIONAL, COST_SIDE = 500.0, 0.0005
EVERY = 300
S: dict = {"t": 0.0, "busy": False, "err": None}


def _klines(limit=200):
    url = f"https://fapi.binance.com/fapi/v1/klines?symbol={SYM}&interval=1d&limit={limit}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "MarketPulse"}), timeout=15) as r:
        rows = json.loads(r.read())
    d = pd.DataFrame(rows).iloc[:, :7]
    d.columns = ["t", "open", "high", "low", "close", "volume", "tc"]
    d["t"] = pd.to_datetime(d.t, unit="ms"); d["tc"] = pd.to_datetime(d.tc, unit="ms")
    return d.set_index("t")[["open", "high", "low", "close", "tc"]].astype({"open": float, "high": float, "low": float, "close": float})


def _state(h, l, c):
    """Pine f_cbc_state (state starts bear)."""
    st, s = [], False
    for i in range(len(c)):
        if i:
            if s and c[i] < l[i - 1]:
                s = False
            if (not s) and c[i] > h[i - 1]:
                s = True
        st.append(1 if s else -1)
    return st


def _p():
    return os.path.join(OUT, "state.json")


def _load():
    try:
        return json.load(open(_p()))
    except Exception:
        return {"trades": [], "pos": None, "last_day": None, "started": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "log": []}


def _save(st):
    os.makedirs(OUT, exist_ok=True)
    tmp = _p() + ".tmp"; json.dump(st, open(tmp, "w"), indent=1, default=str); os.replace(tmp, _p())


def _pnl(side, e, x):
    return round(NOTIONAL * (side * (x / e - 1) - 2 * COST_SIDE), 2)


def _work():
    st = _load(); now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    d = _klines()
    closed = d[d.tc < now]
    if len(closed) < 30:
        return
    sts = _state(closed.high.values, closed.low.values, closed.close.values)
    days = [x.strftime("%Y-%m-%d") for x in closed.index]
    forming = d[d.tc >= now]
    today_open = float(forming.open.iloc[0]) if len(forming) else None
    last_px = float(d.close.iloc[-1])
    if st.get("last_day") is None:                                      # first run: remember where we are, trade from the next flip
        st["last_day"] = days[-1]; st["state"] = sts[-1]
        st.setdefault("log", []).append(f"{now:%Y-%m-%d %H:%M} started - CBC {'bull' if sts[-1] == 1 else 'bear'} as of {days[-1]}; first trade at the next flip")
    for i in range(1, len(days)):
        if days[i] <= st["last_day"]:
            continue
        flip = sts[i] != sts[i - 1]
        # the next day's open: the following closed bar's open, or today's forming bar
        nxt_open = float(closed.open.iloc[i + 1]) if i + 1 < len(closed) else today_open
        nxt_day = days[i + 1] if i + 1 < len(days) else now.strftime("%Y-%m-%d")
        if flip and nxt_open is not None:
            p = st.get("pos")
            if p and p["side"] != sts[i]:
                t = dict(p, status="closed", closed=f"{nxt_day} 00:00", exit=nxt_open, exit_reason=f"CBC flip {'bull' if sts[i] == 1 else 'bear'} on {days[i]}",
                         pnl=_pnl(p["side"], p["entry"], nxt_open))
                st["trades"].append(t); st["pos"] = None
                st["log"].append(f"{now:%Y-%m-%d %H:%M} CLOSE {'long' if p['side'] == 1 else 'short'} @ {nxt_open} pnl ${t['pnl']}")
            if not st.get("pos"):
                st["pos"] = {"side": sts[i], "opened": f"{nxt_day} 00:00", "entry": nxt_open, "sig_day": days[i],
                             "why": f"{days[i]} closed {'above the previous high' if sts[i] == 1 else 'below the previous low'} (CBC flip)"}
                st["log"].append(f"{now:%Y-%m-%d %H:%M} OPEN {'long' if sts[i] == 1 else 'short'} @ {nxt_open} (flip on {days[i]})")
        st["last_day"] = days[i]; st["state"] = sts[i]
    # the level a daily close must break to flip (shown as the stop)
    st["flip_level"] = float(closed.low.iloc[-1]) if sts[-1] == 1 else float(closed.high.iloc[-1])
    st["last_px"] = last_px; st["at"] = now.strftime("%Y-%m-%d %H:%M")
    st["log"] = st["log"][-100:]
    _save(st)


def tick(force=False):
    if S["busy"] or (not force and time.time() - S["t"] < EVERY):
        return False
    S["t"], S["busy"] = time.time(), True
    try:
        _work(); S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        S["busy"] = False
    return True


def trades():
    st = _load(); out = list(st.get("trades", []))
    p = st.get("pos")
    if p:
        px = st.get("last_px") or p["entry"]
        out.append(dict(p, status="open", now=px, pnl_open=_pnl(p["side"], p["entry"], px), stop=st.get("flip_level")))
    return out


def api(q=None):
    st = _load()
    return {"state": st.get("state"), "pos": st.get("pos"), "flip_level": st.get("flip_level"), "last_px": st.get("last_px"), "last_day": st.get("last_day"),
            "trades": st.get("trades", [])[-30:], "log": st.get("log", [])[-20:], "at": st.get("at"), "err": S.get("err")}
