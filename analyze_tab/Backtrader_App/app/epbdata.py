"""EMA Pullback research data - 5-minute Binance USD-M futures klines for the top 20 coins (12 Nov 2026, Nikhil: "now test on top 20
crypto coins for last 2 years"). Research only: downloads the official monthly archives (data.binance.vision) once, in a background
thread, into data_store/research/epb20/<SYM>_5m.csv.gz (datetime UTC open time, open, high, low, close). The backtest itself runs in
MASTER_BACKTESTER (experiments/ema_pullback_early/), not here. Started / watched via regimeboard detail group "_epbdl".

From Oct 2023 so the 2-year test window (Nov 2024 - Oct 2026) has warm-up for EMA 200 and the 365-day volatility percentile.
"""
from __future__ import annotations

import io
import json
import os
import threading
import time
import urllib.request
import zipfile

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "research", "epb20")
START, END = "2023-10", "2026-10"
S: dict = {"busy": False, "done": {}, "err": {}, "started": None, "finished": None, "now": None}


def _symbols():
    try:
        st = json.load(open(os.path.join(ROOT, "data_store", "livedesk", "emapb", "state.json")))
        return [s for _, s in (st.get("universe") or {}).get("list") or []]
    except Exception:
        return []


def _month(sym, m):
    url = f"https://data.binance.vision/data/futures/um/monthly/klines/{sym}/5m/{sym}-5m-{m}.zip"
    raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read()
    z = zipfile.ZipFile(io.BytesIO(raw))
    with z.open(z.namelist()[0]) as f:
        d = pd.read_csv(f, header=None)
    if not str(d.iloc[0, 0]).isdigit():
        d = d.iloc[1:]
    d = d.iloc[:, :5].astype(float); d.columns = ["t", "open", "high", "low", "close"]
    ts = d.t.astype("int64").values; ts = np.where(ts > 1e14, ts // 1000, ts)
    d["datetime"] = pd.to_datetime(ts, unit="ms")
    return d[["datetime", "open", "high", "low", "close"]]


def _work(syms):
    os.makedirs(OUT, exist_ok=True)
    for sym in syms:
        p = os.path.join(OUT, f"{sym}_5m.csv.gz")
        if os.path.exists(p):
            S["done"][sym] = "cached"; continue
        S["now"] = sym; frames, miss = [], 0
        for m in pd.period_range(START, END, freq="M"):
            try:
                frames.append(_month(sym, str(m)))
            except Exception:
                miss += 1                                         # not listed yet that month
        if frames:
            D = pd.concat(frames).drop_duplicates("datetime").sort_values("datetime")
            D.to_csv(p, index=False, compression="gzip")
            S["done"][sym] = f"{len(D)} rows {D.datetime.iloc[0]:%Y-%m-%d} .. {D.datetime.iloc[-1]:%Y-%m-%d} (missing months {miss})"
        else:
            S["err"][sym] = "no data"
    S["busy"] = False; S["now"] = None; S["finished"] = time.strftime("%Y-%m-%d %H:%M")


def start():
    if S["busy"]:
        return False
    syms = _symbols()
    if not syms:
        S["err"]["universe"] = "emapb universe not found"; return False
    S.update(busy=True, started=time.strftime("%Y-%m-%d %H:%M"), finished=None)
    threading.Thread(target=_work, args=(syms,), name="epbdata", daemon=True).start()
    return True


def api(q=None):
    if q == "start":
        start()
    files = {}
    if os.path.isdir(OUT):
        files = {f: os.path.getsize(os.path.join(OUT, f)) for f in sorted(os.listdir(OUT))}
    return {"busy": S["busy"], "now": S["now"], "done": S["done"], "err": S["err"], "started": S["started"], "finished": S["finished"],
            "files": files, "dir": OUT}
