"""BNF 25-DAY MA DIP BUY - live paper rule s261123_1_bnf (23 Nov 2026, Nikhil: "push it to Kairos").

Strategy S261123-1 (registry): PROVISIONAL on NSE all EQ stocks incl. delisted (Researcher A, PF 1.14 on 2,917 trades after 0.30 %
round trip) and CONFIRMED out of sample on US top 200 stocks (Researcher B, PF 1.54 on 484). Rules exactly as frozen
(MASTER_BACKTESTER/experiments/scout/2026-11-23/S261123-1.py, MAIN setting) on the SAME data the test used
(MASTER_BACKTESTER/data/nse_bhav_eq, filled every NSE trading day at 19:00 IST by app/kairosdata.py):
   signal on a closed day t: close <= SMA25 x 0.80, 20-day average traded value >= Rs 10 crore, no |1-day move| > 35 % in 30 days
   buy at the next open; sell limit at the last closed day's SMA25 (filled at max(open, level) when the high reaches it);
   time stop 20 sessions at the close; split guard (open > 35 % below the previous close -> out at the previous close); no price stop
   one open trade per stock; long only; Rs 1,00,000 per trade; costs 0.10 % a side + 0.10 % STT on the sell (0.30 % round trip)
Only trades ENTERED on or after START are paper trades (no back-filled history). A trade shows up after its entry day's bhavcopy
(about 19:00 IST), opened at that day's 09:15 open. Caveat carried from the test: it does not clearly beat buying the same liquid
names on any day (NSE 80th, US 65th percentile of any-day random buys). PAPER ONLY - nothing is sent to any broker.
State: data_store/livedesk/bnfdip/state.json."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MB = os.environ.get("MASTER_BACKTESTER") or os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER")
DATA = os.path.join(MB, "data", "nse_bhav_eq")
OUT = os.path.join(ROOT, "data_store", "livedesk", "bnfdip")
RULE = "s261123_1_bnf"
START = "2026-11-23"                  # first entry day that counts as a paper trade
D, TMAX, LIQ = 0.20, 20, 1e8           # frozen MAIN setting
NOTIONAL, COST_SIDE, STT = 100000.0, 0.001, 0.001
S: dict = {"t": 0, "busy": False, "err": None}


def _load():
    try:
        return json.load(open(os.path.join(OUT, "state.json")))
    except Exception:
        return {"trades": [], "signals": []}


def _save(st):
    os.makedirs(OUT, exist_ok=True); p = os.path.join(OUT, "state.json"); tmp = p + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1, default=str); os.replace(tmp, p)


def _bars():
    y = datetime.now().year
    parts = []
    for yr in (y - 1, y):
        f = os.path.join(DATA, f"{yr}.csv.gz")
        if os.path.exists(f):
            d = pd.read_csv(f, usecols=["date", "symbol", "series", "open", "high", "low", "close", "value"])
            parts.append(d[d.series == "EQ"].drop(columns="series"))
    df = pd.concat(parts)
    df["date"] = pd.to_datetime(df["date"])
    return df.drop_duplicates(["symbol", "date"]).sort_values(["symbol", "date"]).reset_index(drop=True)


def _one(g):
    """The frozen research loop, plus: a trade still running on the last closed bar stays OPEN; a signal on the last bar is pending."""
    c = g["close"].to_numpy(float); n = len(c)
    if n < 60:
        return [], None
    o, h, v = g["open"].to_numpy(float), g["high"].to_numpy(float), g["value"].to_numpy(float)
    dt = [str(x)[:10] for x in g["date"].to_numpy()]
    sma = pd.Series(c).rolling(25).mean().to_numpy()
    liq = pd.Series(v).rolling(20).mean().to_numpy()
    r = np.abs(pd.Series(c).pct_change().to_numpy())
    big = pd.Series((r > 0.35).astype(float)).rolling(30, min_periods=1).max().to_numpy() > 0
    sig = lambda t: c[t] <= sma[t] * (1 - D) and liq[t] >= LIQ and not big[t]
    out, t, sym = [], 30, g["symbol"].iat[0]
    while t < n - 1:
        if not sig(t):
            t += 1; continue
        j = t + 1; k = j; px = why = None
        x = {"sym": sym, "signal_date": dt[t], "dev": round(float(c[t] / sma[t] - 1) * 100, 1), "entry_date": dt[j], "entry": float(o[j])}
        while True:
            if k > j and o[k] < c[k - 1] * 0.65:
                px, why = c[k - 1], "split guard"; break
            lvl = sma[k - 1]
            if h[k] >= lvl:
                px, why = max(o[k], lvl), "back to SMA25"; break
            if k - j + 1 >= TMAX:
                px, why = c[k], "time stop (20 sessions)"; break
            if k == n - 1:
                break
            k += 1
        if why:
            x.update(status="closed", exit_date=dt[k], exit=float(px), exit_reason=why, bars=k - j + 1)
            t = k + 1
        else:
            x.update(status="open", now=float(c[k]), as_of=dt[k], target=round(float(sma[k]), 2), bars=k - j + 1)
            t = n
        out.append(x)
    pend = None
    if sig(n - 1) and not (out and out[-1]["status"] == "open"):
        pend = {"sym": sym, "signal_date": dt[n - 1], "dev": round(float(c[n - 1] / sma[n - 1] - 1) * 100, 1), "close": float(c[n - 1]),
                "target_now": round(float(sma[n - 1]), 2)}
    return out, pend


def _pnl(entry, px):
    ret = px / entry - 1
    return round(NOTIONAL * (ret - 2 * COST_SIDE - STT * px / entry), 2)


def _work():
    try:
        df = _bars()
        trades, pend = [], []
        for _, g in df.groupby("symbol", sort=False):
            tr, p = _one(g.reset_index(drop=True))
            trades += [x for x in tr if x["entry_date"] >= START]
            if p:
                pend.append(p)
        for x in trades:
            if x["status"] == "closed":
                x["pnl"] = _pnl(x["entry"], x["exit"])
            else:
                x["pnl_open"] = _pnl(x["entry"], x["now"])
        st = {"trades": sorted(trades, key=lambda x: (x["entry_date"], x["sym"])), "signals": sorted(pend, key=lambda x: x["dev"]),
              "data_to": str(df.date.max())[:10], "at": datetime.now().isoformat(timespec="seconds")}
        _save(st); S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        S["busy"] = False


def tick(force=False):
    if S["busy"] or (not force and time.time() - S["t"] < 1800):
        return False
    S["t"] = time.time(); S["busy"] = True
    threading.Thread(target=_work, name="bnfdip", daemon=True).start()
    return True


def trades():
    try:
        tick()                         # also refreshed from here, so no Market Pulse restart is needed for the livedesk.py tick line
    except Exception:
        pass
    return [x for x in _load().get("trades", []) if x.get("status") in ("open", "closed")]


def api():
    st = _load()
    return {"name": "BNF 25-Day Average Dip Buy (NSE stocks, daily)", "rule_id": RULE, "trades": st.get("trades", [])[-60:], "signals": st.get("signals", []),
            "data_to": st.get("data_to"), "err": S.get("err"), "at": st.get("at"),
            "rule": "Close 20 % or more below its 25-day average (liquid NSE stock, Rs 10 cr a day) -> buy next open; sell at the 25-day average "
                    "or after 20 sessions. Rs 1,00,000 a trade, 0.30 % round trip. Paper only."}


if __name__ == "__main__":
    S["busy"] = True; _work(); st = _load()
    print("err", S["err"], "data_to", st.get("data_to"), "trades", len(st["trades"]), "pending signals", len(st["signals"]))
    for p in st["signals"][:15]:
        print(p)
