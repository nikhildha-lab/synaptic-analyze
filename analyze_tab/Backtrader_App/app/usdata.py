"""
US DATA JOB (v1, 14 Nov 2026, Nikhil: "start getting data for US 5 major index to trade along with top 100 stocks with option
trading .. plan and gather data for kairos"). Plan: docs/kairos/research-queue-2026-11-14.md. Data only - nothing here trades.

Universe
  indices  ^GSPC ^NDX ^DJI ^RUT ^VIX (VIX = regime input)        futures  ES=F NQ=F YM=F RTY=F (micro MES / MNQ / MYM / M2K)
  ETFs     SPY QQQ DIA IWM                                        stocks   top 100 US by 90-day dollar volume
                                                                           (MASTER_BACKTESTER data/us_stocks/universe_top200.csv)
Bars (Yahoo chart API through app/updater.py's browser-like client; Yahoo keeps 5m / 15m for 60 days, 1h for 730 days, so the
job APPENDS every run and the history grows past those limits from today):
  core (indices, futures, ETFs): 5m, 15m, 1h every 15 min while the US market is open (and once after the close), 1d once a day
  stocks: 1d, 1h, 5m once a day after the US close (paced 1.2 s a call)
Options chains (Yahoo v7 options, cookie + crumb): there is no free history, so we record our own from 14 Nov 2026.
  SPY QQQ IWM: the nearest 4 expiries every 15 min in US hours.   DIA + the top 20 stocks: nearest 2 expiries once after the close.
  Row: ts, underlying, spot, expiry, type, strike, bid, ask, last, iv, oi, volume, itm.
Files: data_store/us/bars/<SYM>_<tf>.csv (ts_utc, open, high, low, close, volume - merged, no duplicates)
       data_store/us/options/<YYYY-MM-DD>/<SYM>.csv.gz (appended)          data_store/us/status.json (for the Data Steward)
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "us")
BARS = os.path.join(OUT, "bars")
OPTS = os.path.join(OUT, "options")
STATUS = os.path.join(OUT, "status.json")
UNIV_SRC = os.path.expanduser("~/Documents/MASTER_BACKTESTER/data/us_stocks/universe_top200.csv")
UNIV_COPY = os.path.join(OUT, "universe_top100.csv")
INDICES = ["^GSPC", "^NDX", "^DJI", "^RUT", "^VIX"]
FUTURES = ["ES=F", "NQ=F", "YM=F", "RTY=F"]
ETFS = ["SPY", "QQQ", "DIA", "IWM"]
CORE = INDICES + FUTURES + ETFS
OPT_FAST = ["SPY", "QQQ", "IWM"]            # every 15 min in US hours, 4 expiries
OPT_SLOW_N = 20                             # DIA + top 20 stocks after the close, 2 expiries
EVERY = 15 * 60
PACE = 1.2
S: dict = globals().get("S") or {"thread": None, "busy": False, "err": None, "last": {}, "crumb": None, "crumb_at": 0.0}
_LOCK = threading.Lock()


def _U():
    import updater
    return updater


def _now():
    return datetime.now(timezone.utc)


def us_open(now=None) -> bool:
    """Regular session 09:30-16:00 New York, Mon-Fri (holidays not checked - a closed day just returns no new bars)."""
    try:
        from zoneinfo import ZoneInfo
        ny = (now or _now()).astimezone(ZoneInfo("America/New_York"))
    except Exception:
        return False
    return ny.weekday() < 5 and (9 * 60 + 30) <= ny.hour * 60 + ny.minute <= 16 * 60 + 5


def universe(n=100) -> list:
    src = UNIV_SRC if os.path.exists(UNIV_SRC) else UNIV_COPY
    try:
        rows = list(csv.DictReader(open(src)))
        rows.sort(key=lambda r: int(r.get("rank") or 9999))
        syms = [r["symbol"].strip().replace(".", "-") for r in rows if r.get("symbol")][:n]
        if src == UNIV_SRC:
            os.makedirs(OUT, exist_ok=True)
            with open(UNIV_COPY, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows[:n])
        return syms
    except Exception as e:
        S["err"] = f"universe: {e}"[:160]
        return []


def _fname(sym, tf):
    return os.path.join(BARS, sym.replace("^", "IDX_").replace("=", "_") + f"_{tf}.csv")


def merge_bars(sym, tf, df) -> int:
    """Append new finished bars to the symbol's file; returns rows added."""
    os.makedirs(BARS, exist_ok=True)
    p = _fname(sym, tf)
    df = df[["ts", "open", "high", "low", "close", "volume"]].copy()
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    old = None
    if os.path.exists(p):
        old = pd.read_csv(p, parse_dates=["ts"])
        old["ts"] = pd.to_datetime(old["ts"], utc=True)
    n0 = 0 if old is None else len(old)
    allb = df if old is None else pd.concat([old, df])
    allb = allb.drop_duplicates("ts", keep="last").sort_values("ts")
    tmp = p + ".tmp"
    allb.to_csv(tmp, index=False, date_format="%Y-%m-%d %H:%M:%S%z"); os.replace(tmp, p)
    return len(allb) - n0


def _last_ts(sym, tf):
    p = _fname(sym, tf)
    if not os.path.exists(p):
        return None
    try:
        with open(p, "rb") as f:
            f.seek(0, 2); f.seek(max(0, f.tell() - 300)); tail = f.read().decode(errors="ignore").strip().splitlines()[-1]
        return pd.Timestamp(tail.split(",")[0]).tz_convert("UTC")
    except Exception:
        return None


def fetch_bars(sym, tf) -> int:
    U = _U()
    rng = U.yahoo_range(tf, _last_ts(sym, tf))
    df, _tz = U.yahoo_chart(sym, tf, rng)
    if tf != "1d":
        df = U.finished_only(df, tf)
    return merge_bars(sym, tf, df) if len(df) else 0


# ---------- options ----------
def _crumb():
    """Yahoo's options API wants a cookie and a crumb from the same browser-like session."""
    U = _U()
    sess = getattr(U, "_CSESSION", None)
    if S.get("crumb") and time.time() - S.get("crumb_at", 0) < 3600:
        return S["crumb"]
    crumb = ""
    if sess is not None:
        for u in ("https://fc.yahoo.com/", "https://finance.yahoo.com/"):
            try:
                sess.get(u, timeout=20)
            except Exception:
                pass
        for host in U.YAHOO_HOSTS:
            try:
                r = sess.get(host + "/v1/test/getcrumb", timeout=20)
                c = (r.text or "").strip()
                if r.status_code == 200 and c and "<" not in c and len(c) < 40:
                    crumb = c; break
            except Exception:
                pass
    else:
        crumb = U.yahoo_session(force=True) or ""
    S["crumb"], S["crumb_at"] = crumb, time.time()
    return crumb


def _opt_get(sym, date=None):
    U = _U()
    q = f"/v7/finance/options/{urllib.parse.quote(sym)}"
    params = {}
    if date:
        params["date"] = str(int(date))
    c = _crumb()
    if c:
        params["crumb"] = c
    if params:
        q += "?" + urllib.parse.urlencode(params)
    sess = getattr(U, "_CSESSION", None)
    last = None
    for host in U.YAHOO_HOSTS:
        try:
            if sess is not None:
                r = sess.get(host + q, timeout=30)
                if r.status_code == 401:
                    S["crumb"] = None; continue
                if r.status_code != 200:
                    last = f"HTTP {r.status_code}"; continue
                return json.loads(r.content)
            return json.loads(U.yahoo_get(host + q))
        except Exception as e:
            last = e
    raise RuntimeError(f"options {sym}: {last}")


def parse_chain(j, ts) -> list:
    res = ((j or {}).get("optionChain") or {}).get("result") or []
    if not res:
        return []
    x = res[0]
    spot = (x.get("quote") or {}).get("regularMarketPrice")
    out = []
    for blk in x.get("options") or []:
        exp = blk.get("expirationDate")
        for typ in ("calls", "puts"):
            for o in blk.get(typ) or []:
                out.append({"ts": ts, "underlying": x.get("underlyingSymbol"), "spot": spot,
                            "expiry": datetime.fromtimestamp(exp or o.get("expiration") or 0, timezone.utc).strftime("%Y-%m-%d"),
                            "type": "C" if typ == "calls" else "P", "strike": o.get("strike"), "bid": o.get("bid"), "ask": o.get("ask"),
                            "last": o.get("lastPrice"), "iv": o.get("impliedVolatility"), "oi": o.get("openInterest"),
                            "volume": o.get("volume"), "itm": o.get("inTheMoney")})
    return out


def record_chain(sym, n_exp) -> int:
    ts = _now().strftime("%Y-%m-%d %H:%M:%S")
    j = _opt_get(sym)
    rows = parse_chain(j, ts)
    exps = (((j.get("optionChain") or {}).get("result") or [{}])[0].get("expirationDates") or [])[:n_exp]
    for e in exps[1:]:
        time.sleep(PACE)
        rows += parse_chain(_opt_get(sym, e), ts)
    if not rows:
        return 0
    d = os.path.join(OPTS, _now().strftime("%Y-%m-%d"))
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, sym.replace("^", "IDX_") + ".csv.gz")
    new = not os.path.exists(p)
    with gzip.open(p, "at", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        if new:
            w.writeheader()
        w.writerows(rows)
    return len(rows)


# ---------- passes ----------
def _status(part, ok, err, extra=None):
    st = {}
    try:
        st = json.load(open(STATUS))
    except Exception:
        pass
    st.setdefault("parts", {})[part] = {"at": _now().strftime("%Y-%m-%d %H:%M:%S UTC"), "ok": ok, "errors": err[:20], **(extra or {})}
    st["updated"] = _now().strftime("%Y-%m-%d %H:%M:%S UTC")
    os.makedirs(OUT, exist_ok=True)
    tmp = STATUS + ".tmp"; json.dump(st, open(tmp, "w"), indent=1); os.replace(tmp, STATUS)


def core_pass():
    ok, err, added = 0, [], 0
    for sym in CORE:
        for tf in ("5m", "15m", "1h"):
            try:
                added += fetch_bars(sym, tf); ok += 1
            except Exception as e:
                err.append(f"{sym} {tf}: {e}"[:120])
            time.sleep(PACE)
    _status("core_bars", ok, err, {"rows_added": added})
    ok, err, n = 0, [], 0
    for sym in OPT_FAST:
        try:
            n += record_chain(sym, 4); ok += 1
        except Exception as e:
            err.append(f"{sym}: {e}"[:120])
        time.sleep(PACE)
    _status("options_fast", ok, err, {"rows": n})


def daily_pass():
    ok, err, added = 0, [], 0
    for sym in CORE:
        try:
            added += fetch_bars(sym, "1d"); ok += 1
        except Exception as e:
            err.append(f"{sym} 1d: {e}"[:120])
        time.sleep(PACE)
    stocks = universe(100)
    for sym in stocks:
        for tf in ("1d", "1h", "5m"):
            try:
                added += fetch_bars(sym, tf); ok += 1
            except Exception as e:
                err.append(f"{sym} {tf}: {e}"[:120])
            time.sleep(PACE)
    _status("daily_bars", ok, err, {"rows_added": added, "stocks": len(stocks)})
    ok, err, n = 0, [], 0
    for sym in ["DIA"] + stocks[:OPT_SLOW_N]:
        try:
            n += record_chain(sym, 2); ok += 1
        except Exception as e:
            err.append(f"{sym}: {e}"[:120])
        time.sleep(PACE)
    _status("options_slow", ok, err, {"rows": n})


def _loop():
    st = {}
    try:
        st = json.load(open(STATUS))
    except Exception:
        pass
    last_daily = (st.get("parts", {}).get("daily_bars") or {}).get("at", "")[:10]
    was_open = False
    first = True
    while True:
        try:
            with _LOCK:
                S["busy"] = True
                now = _now()
                opn = us_open(now)
                if first or opn or was_open:            # during the session, once at start-up, and once right after the close
                    core_pass()
                ny_day = now.strftime("%Y-%m-%d")
                if (not opn and was_open) or (first and last_daily != ny_day) or (not opn and now.hour >= 21 and last_daily != ny_day):
                    daily_pass(); last_daily = ny_day
                was_open, first = opn, False
                S["busy"], S["err"] = False, None
        except Exception as e:
            S["busy"], S["err"] = False, f"{type(e).__name__}: {e}"[:200]
        time.sleep(EVERY)


def start():
    if S.get("thread") and S["thread"].is_alive():
        return
    t = threading.Thread(target=_loop, name="usdata", daemon=True)
    S["thread"] = t
    t.start()


def status() -> dict:
    try:
        st = json.load(open(STATUS))
    except Exception:
        st = {}
    return {**st, "busy": S.get("busy"), "err": S.get("err"), "thread": bool(S.get("thread") and S["thread"].is_alive())}
