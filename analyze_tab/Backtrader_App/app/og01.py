"""OG01 NIFTY ORB ON NEGATIVE-GEX DAYS - live paper rule og01 (29 Nov 2026, Nikhil: "can we add this strategy also" -> "build this").

Strategy OG01 (MASTER_BACKTESTER/data/idea_trades/OG01.json, Backtest PASSED on Nifty 29 Nov 2026; rules FROZEN 24 Nov 2026 in
MASTER_BACKTESTER/experiments/scout/2026-11-24/groww_orb_gex.py + nifty_orb_gex_strategy.py + orbgex_1030_strategy.py, report
FINDINGS_nifty_orb_gex_strategy.md / Nifty_ORB_GEX_Strategy.pdf). Same rules, same maths, nothing re-tuned:
  EVENING  NSE F&O bhavcopy (about 18:00-19:00 IST): every NIFTY option 1-90 days to expiry, strike within +-15 % of spot, OI > 0,
           price = close if traded else settle, above intrinsic; IV by Black-Scholes (r 6.5 %); GEX = sum(sign x gamma x OI x
           S^2 x 1 %), calls +, puts -. Spot = the bhavcopy's underlying close. GEX < 0 -> the NEXT session is a trade day.
  DAY      Nifty spot 1-minute bars (Dhan, IDX_I), signals on CLOSED bars, entry at the next minute's open:
             S1 60m Breakout  range 09:15-10:14, first close outside; range > 0.5 % of the day's open
             S2 30m Retest    range 09:15-09:44, first close outside, back inside, outside the SAME side again;
                              range <= 0.5 %, re-break within 60 min of the first break
             S3 5m Reversal   range 09:15-09:19, first close outside, later a close beyond the OPPOSITE side
           each setup's FIRST signal of the day only; the earliest filtered signal with entry before 10:30 is the trade
           (ties: S1, S2, S3); one trade a day.
  EXIT     a 1-minute close beyond the other side of that setup's range -> out at the next minute's open; else 15:29 close.
  MONEY    2 lots x 65 = 130 units: synthetic future (ATM call + ATM put, ATM = spot to the nearest 50) = Nifty points;
           hedge bought 350 points beyond the sold leg priced by Black-Scholes with India VIX (Dhan 1-min) at entry / exit;
           costs = the test's fee model (6 orders) + 0.25 point spread per leg per side; minus the Rs 364 hedge correction
           (48 real Dhan trades: the model's hedge was 2.8 points too cheap). Nearest weekly expiry (Tuesday). Rs 1.5 L account.
Only sessions from START count. PAPER ONLY - nothing is sent to any broker. Started from app/tradelog.tick (no restart).
State: data_store/livedesk/og01/state.json (gex by evening, day status, trades)."""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "og01")
STATE = os.path.join(OUT, "state.json")
RULE = "og01"
START = "2026-11-30"                   # first session that counts as a paper trade
GEX_FROM = "2026-11-17"                # evenings fetched on the first run (overlap with the backtest's file, which ends 19 Nov)
IST = timezone(timedelta(hours=5, minutes=30))
R = 0.065; LOT, LOTS = 65, 2; UNITS = LOT * LOTS; HEDGE = 350; SPREAD = 0.25; HEDGE_FIX = 364.0; ACCOUNT = 150000.0
CUT = 10 * 60 + 30                     # entries before 10:30 only
PRIORITY = ["S1 60m Breakout", "S2 30m Retest", "S3 5m Reversal"]
EVERY = 20
S: dict = {"t": 0.0, "busy": False, "err": None, "last_bars": None, "gex_try": {}}
_LOCK = threading.Lock()


# ------------------------------------------------------------------ maths (copied from the frozen test scripts)
def _N(x):
    x = np.asarray(x, float); z = np.abs(x) / math.sqrt(2); t = 1 / (1 + 0.3275911 * z)
    y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-z * z)
    return 0.5 * (1 + np.sign(x) * y)


def _n(x):
    return np.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def _bs_vec(Sx, K, T, v, call):
    d1 = (np.log(Sx / K) + (R + 0.5 * v * v) * T) / (v * np.sqrt(T)); d2 = d1 - v * np.sqrt(T)
    c = Sx * _N(d1) - K * np.exp(-R * T) * _N(d2)
    return np.where(call, c, c - Sx + K * np.exp(-R * T))


def _iv(Sx, K, T, P, call):
    lo, hi = np.full(len(P), 0.01), np.full(len(P), 3.0)
    for _ in range(40):
        mid = (lo + hi) / 2; pm = _bs_vec(Sx, K, T, mid, call)
        hi = np.where(pm > P, mid, hi); lo = np.where(pm > P, lo, mid)
    iv = (lo + hi) / 2
    return np.where((iv > 0.02) & (iv < 2.9), iv, np.nan)


def _gamma(Sx, K, T, v):
    d1 = (np.log(Sx / K) + (R + 0.5 * v * v) * T) / (v * np.sqrt(T))
    return _n(d1) / (Sx * v * np.sqrt(T))


def gex(g: pd.DataFrame, Sx: float):
    """g: one evening's NIFTY options with date, expiry, strike, type (CE/PE), close, settle, volume, oi (gex_india.gex_day)."""
    T = (pd.to_datetime(g.expiry) - pd.to_datetime(g.date)).dt.days.values / 365.0
    K = g.strike.values.astype(float); call = (g.type.values == "CE"); oi = g.oi.values.astype(float)
    P = np.where(g.volume.values > 0, g.close.values, g.settle.values).astype(float)
    keep = (T >= 1 / 365) & (T <= 90 / 365) & (np.abs(K / Sx - 1) < 0.15) & (oi > 0) & (P > 0.05)
    intrinsic = np.where(call, np.maximum(Sx - K * np.exp(-R * T), 0), np.maximum(K * np.exp(-R * T) - Sx, 0))
    keep &= P > intrinsic + 0.01
    if keep.sum() < 10:
        return None
    T, K, call, oi, P = T[keep], K[keep], call[keep], oi[keep], P[keep]
    iv = _iv(Sx, K, T, P, call); ok = ~np.isnan(iv)
    if ok.sum() < 10:
        return None
    T, K, call, oi, iv = T[ok], K[ok], call[ok], oi[ok], iv[ok]
    sign = np.where(call, 1.0, -1.0)
    g0 = float(np.sum(sign * _gamma(Sx, K, T, iv) * oi * Sx * Sx * 0.01))
    gross = float(np.sum(np.abs(sign * _gamma(Sx, K, T, iv) * oi * Sx * Sx * 0.01)))
    return {"gex": g0, "gex_norm": g0 / gross if gross else None, "n_opts": int(len(K)), "spot": float(Sx)}


def _bs1(Sx, K, T, v, call):
    if T <= 0 or v <= 0:
        return max(0.0, (Sx - K) if call else (K - Sx))
    N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    d1 = (math.log(Sx / K) + (R + 0.5 * v * v) * T) / (v * math.sqrt(T)); d2 = d1 - v * math.sqrt(T)
    c = Sx * N(d1) - K * math.exp(-R * T) * N(d2)
    return max(c if call else c - Sx + K * math.exp(-R * T), 0.05)


def next_expiry(d: date) -> date:
    wd = 1 if d >= date(2025, 9, 1) else 3
    return d + timedelta(days=(wd - d.weekday()) % 7)


def _T(ts: datetime) -> float:
    e = next_expiry(ts.date()); close_e = datetime.combine(e, datetime.min.time()) + timedelta(hours=15, minutes=30)
    return max((close_e - ts.replace(tzinfo=None)).total_seconds() / (365 * 86400), 1 / (365 * 24 * 4))


def _fees(sell_pts, buy_pts, orders=6):
    sell, buy = sell_pts * UNITS, buy_pts * UNITS; turn = sell + buy; nse = 0.0003503 * turn; brk = 20 * orders
    return brk + 0.001 * sell + nse + 0.18 * (brk + nse) + 0.00003 * buy + turn * 1e-6


def money(side, e, x, t_in, t_out, vix_in, vix_out):
    """nifty_orb_gex_strategy.trade_legs (hedge 350) + the Rs 364 correction -> dict of the trade's money."""
    K = round(e / 50) * 50; Kh = K - HEDGE if side == 1 else K + HEDGE; call_h = side == -1
    Ti, To = _T(t_in), _T(t_out)
    h_in = _bs1(e, Kh, Ti, vix_in / 100, call_h); h_out = _bs1(x, Kh, To, vix_out / 100, call_h)
    atm_in = _bs1(e, K, Ti, vix_in / 100, True); atm_out_c = _bs1(x, K, To, vix_out / 100, True); atm_out_p = _bs1(x, K, To, vix_out / 100, False)
    syn = side * (x - e); hp = h_out - h_in
    sold_out = (atm_out_c if side == 1 else atm_out_p) + h_out
    bought = atm_in + h_in + (atm_out_p if side == 1 else atm_out_c)
    cost = _fees(atm_in + sold_out, bought) + SPREAD * 2 * 3 * UNITS
    net = (syn + hp) * UNITS - cost - HEDGE_FIX
    return {"atm": K, "hedge_strike": Kh, "hedge_in": round(h_in, 2), "hedge_out": round(h_out, 2), "syn_pts": round(syn, 2),
            "hedge_pts": round(hp, 2), "costs": round(cost + HEDGE_FIX, 0), "pnl": round(net, 0), "ret_pct": round(net / UNITS / e * 100, 5),
            "acct_pct": round(100 * net / ACCOUNT, 2)}


# ------------------------------------------------------------------ the day's signal (groww_orb_gex.day_signals + filters + 10:30)
def _mins(t):
    return t.hour * 60 + t.minute


def decide(bars: list, final: bool):
    """bars: CLOSED 1-minute bars of one session from 09:15 ({ts, open, high, low, close}), oldest first.
    Returns {"state": waiting | none | open | closed, ...}. With final=True the session is over (15:29 bar is the last)."""
    if not bars:
        return {"state": "waiting", "note": "no 1-minute bars yet"}
    tm = np.array([_mins(b["ts"]) for b in bars]); o = np.array([b["open"] for b in bars], float)
    h = np.array([b["high"] for b in bars], float); l = np.array([b["low"] for b in bars], float); c = np.array([b["close"] for b in bars], float)
    n = len(bars); op = o[0]

    def rng(end):
        k = int(np.searchsorted(tm, end))
        return (h[:k].max(), l[:k].min(), k) if k and (k < n or tm[k - 1] == end - 1) else (None, None, k)   # range complete

    sig = {}
    hi, lo, k = rng(10 * 60 + 15)                      # S1
    if hi is not None:
        for i in range(k, n - 1):
            side = 1 if c[i] > hi else (-1 if c[i] < lo else 0)
            if side:
                sig["S1 60m Breakout"] = dict(side=side, i=i + 1, stop=lo if side == 1 else hi, range_pct=(hi - lo) / op * 100, wait=0, hi=hi, lo=lo); break
    hi, lo, k = rng(9 * 60 + 45); first, inside, t0 = None, False, None   # S2
    if hi is not None:
        for i in range(k, n - 1):
            if first is None:
                if c[i] > hi: first, t0 = 1, tm[i]
                elif c[i] < lo: first, t0 = -1, tm[i]
                continue
            if not inside:
                if lo <= c[i] <= hi: inside = True
                continue
            if (first == 1 and c[i] > hi) or (first == -1 and c[i] < lo):
                sig["S2 30m Retest"] = dict(side=first, i=i + 1, stop=lo if first == 1 else hi, range_pct=(hi - lo) / op * 100, wait=tm[i + 1] - t0, hi=hi, lo=lo); break
    hi, lo, k = rng(9 * 60 + 20); first = None          # S3
    if hi is not None:
        for i in range(k, n - 1):
            if first is None:
                if c[i] > hi: first = 1
                elif c[i] < lo: first = -1
                continue
            if (first == 1 and c[i] < lo) or (first == -1 and c[i] > hi):
                side = -first
                sig["S3 5m Reversal"] = dict(side=side, i=i + 1, stop=hi if side == -1 else lo, range_pct=(hi - lo) / op * 100, wait=0, hi=hi, lo=lo); break
    ok = {}
    for st, s in sig.items():
        em = tm[s["i"]]
        f = (s["range_pct"] > 0.5 and em < 720) if st.startswith("S1") else (s["range_pct"] <= 0.5 and s["wait"] <= 60) if st.startswith("S2") else (em < 720)
        if f and em < CUT:
            ok[st] = s
    if not ok:
        last_t = tm[-1]
        if last_t >= CUT - 1 or final:                  # every bar up to 10:29 seen: no trade today
            return {"state": "none", "note": "no valid signal before 10:30", "raw": {k: int(tm[v["i"]]) for k, v in sig.items()}}
        return {"state": "waiting", "note": f"watching ({len(bars)} bars, last {bars[-1]['ts']:%H:%M})"}
    st = min(ok, key=lambda k: (ok[k]["i"], PRIORITY.index(k))); s = ok[st]
    i, side, stop = s["i"], s["side"], s["stop"]
    out = {"state": "open", "setup": st, "side": side, "entry": float(o[i]), "entry_ts": bars[i]["ts"], "stop": float(stop),
           "range_hi": float(s["hi"]), "range_lo": float(s["lo"]), "range_pct": round(float(s["range_pct"]), 3), "now": float(c[-1]), "now_ts": bars[-1]["ts"]}
    for j in range(i, n):
        if (side == 1 and c[j] < stop) or (side == -1 and c[j] > stop):
            if j + 1 < n:
                return out | {"state": "closed", "exit": float(o[j + 1]), "exit_ts": bars[j + 1]["ts"], "why": "stop"}
            if final:
                return out | {"state": "closed", "exit": float(c[j]), "exit_ts": bars[j]["ts"], "why": "stop"}
            return out                                  # stop crossed on the newest bar: out at the next open (not here yet)
    if final or tm[-1] >= 15 * 60 + 29:
        return out | {"state": "closed", "exit": float(c[-1]), "exit_ts": bars[-1]["ts"], "why": "time"}
    return out


# ------------------------------------------------------------------ state
def _load():
    try:
        return json.load(open(STATE))
    except FileNotFoundError:
        return {"gex": {}, "days": {}, "trades": []}
    except Exception:
        raise                                       # unreadable: never overwrite it with an empty state (27-28 Nov lesson)


def _save(st):
    os.makedirs(OUT, exist_ok=True); tmp = STATE + f".{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1, default=str)
    os.replace(tmp, STATE)


def _now():
    return datetime.now(IST)


# ------------------------------------------------------------------ evening GEX from the NSE bhavcopy
def fetch_chain(d: date) -> pd.DataFrame | None:
    import updater as U
    raw = U.http_get(f"{U.NSE}/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", U.NSE_HEADERS, timeout=30, tries=2)
    df = U._unzip_csv(raw)
    cols = {c.upper().strip(): c for c in df.columns}
    sub = df[(df[cols["TCKRSYMB"]] == "NIFTY") & (df[cols["FININSTRMTP"]].astype(str).str.contains("IDO|OPT", na=False))]
    vol = cols.get("TTLTRADGVOL") or cols.get("TTLTRDGVOL")
    g = pd.DataFrame({"date": str(d), "expiry": pd.to_datetime(sub[cols["XPRYDT"]].astype(str), errors="coerce").dt.strftime("%Y-%m-%d"),
                      "strike": pd.to_numeric(sub[cols["STRKPRIC"]], errors="coerce"),
                      "type": sub[cols["OPTNTP"]].astype(str).str.upper().str[:2].replace({"CA": "CE", "PU": "PE"}),
                      "close": pd.to_numeric(sub[cols["CLSPRIC"]], errors="coerce"), "settle": pd.to_numeric(sub[cols["STTLMPRIC"]], errors="coerce"),
                      "volume": pd.to_numeric(sub[vol], errors="coerce").fillna(0) if vol else 0.0,
                      "oi": pd.to_numeric(sub[cols["OPNINTRST"]], errors="coerce").fillna(0),
                      "und": pd.to_numeric(sub[cols["UNDRLYGPRIC"]], errors="coerce") if "UNDRLYGPRIC" in cols else np.nan})
    return g.dropna(subset=["expiry", "strike", "close"])


def _evening(st, now):
    """fill st['gex'] for every weekday evening from GEX_FROM up to the latest published one (NSE posts it ~18:00-19:00 IST)."""
    d = max(date.fromisoformat(GEX_FROM), date.fromisoformat(max(st["gex"])) if st["gex"] else date.fromisoformat(GEX_FROM))
    changed = False
    while d <= now.date():
        k = str(d)
        if d.weekday() < 5 and k not in st["gex"] and not (d == now.date() and now.hour * 60 + now.minute < 18 * 60):
            last = S["gex_try"].get(k, 0)
            if time.time() - last > (1200 if d == now.date() else 3600):
                S["gex_try"][k] = time.time()
                try:
                    g = fetch_chain(d)
                    und = g.und.dropna()
                    official = float(und.median()) if len(und) else None
                    # 29 Nov check: GEX at spot is very sensitive to the spot used (19 Nov: +1.48e10 at 25,529 vs -1.27e10 at
                    # NSE's official 25,514). The test used the LAST 5-min bar's close of the session (data/clean NIFTY_5m),
                    # i.e. the price at 15:29:59 -> here the last 1-minute Nifty bar's close (Dhan); NSE's close only as a fallback.
                    # Checked 29 Nov on 2025: the test's spot (Upstox 1-min 15:29 close) is NSE's official close on only 1 % of days
                    # (median gap 10 points). Dhan's 1-min history ends on the official close, so the price is captured LIVE at
                    # 15:29:57 IST (capture_close, Dhan quote) and used first; then Dhan's last bar; NSE's close as the last resort.
                    try:
                        lb = _bars(d, "nifty")
                    except Exception:
                        lb = []
                    cap = (st.get("ltp_close") or {}).get(k)
                    bar = float(lb[-1]["close"]) if lb and _mins(lb[-1]["ts"]) >= 15 * 60 + 25 else None
                    Sx, how = (cap["ltp"], "live price at " + cap["at"]) if cap else (bar, "Dhan last 1-min bar") if bar else (official, "NSE official close")
                    r = gex(g, Sx) if Sx else None
                    if r:
                        st["gex"][k] = r | {"fetched": now.strftime("%Y-%m-%d %H:%M"), "source": "NSE F&O bhavcopy", "spot_used": how,
                                            "spot_last_bar": bar, "spot_official": official, "exact": bool(cap)}
                        changed = True
                except Exception as e:
                    S["err"] = f"bhavcopy {k}: {str(e)[:100]}"   # 404 = not published yet, or a holiday (no session)
        d += timedelta(days=1)
    return changed


def prev_gex(st, day: str):
    ks = sorted(k for k in st["gex"] if k < day)
    return (ks[-1], st["gex"][ks[-1]]) if ks else (None, None)


# ------------------------------------------------------------------ the session
def _bars(day: date, idx: str):
    import dhan_live as DL
    sid = DL.ids_index(idx)
    if not sid:
        return []
    raw = DL.intraday("IDX_I", sid, "INDEX", day, day, mins=1, oi=False)
    return [b for b in raw if b["ts"].date() == day and 9 * 60 + 15 <= _mins(b["ts"]) <= 15 * 60 + 29]


def _vix_at(vb, ts):
    v = [b["close"] for b in vb if b["ts"] <= ts]
    return v[-1] if v else (vb[0]["close"] if vb else None)


def _session(st, now):
    day = now.date(); k = str(day); m = _mins(now)
    if day.weekday() >= 5 or k < START or m < 9 * 60 + 16:
        return False
    D = st["days"].get(k) or {}
    if D.get("done"):
        return False
    gd, G = prev_gex(st, k)
    if G is None:
        st["days"][k] = {"status": "no GEX yet for the evening before - not judged", "done": m > 15 * 60 + 35}
        return True
    if G["gex"] >= 0:
        st["days"][k] = {"status": f"no trade day: GEX {G['gex']:.3g} on {gd} is not negative", "gex_date": gd, "gex": G["gex"], "trade_day": False, "done": True}
        return True
    if time.time() - S.get("t_bars", 0) < 55 and m <= 15 * 60 + 35:
        return False
    S["t_bars"] = time.time()
    bars = _bars(day, "nifty")
    final = m >= 15 * 60 + 31
    cut = now.replace(second=0, microsecond=0) - timedelta(minutes=1)           # a bar is closed once its minute is over
    closed = [b for b in bars if b["ts"] <= cut.replace(tzinfo=b["ts"].tzinfo)] if not final else bars
    S["last_bars"] = {"n": len(closed), "last": closed[-1]["ts"].strftime("%H:%M") if closed else None}
    r = decide(closed, final)
    D = {"gex_date": gd, "gex": G["gex"], "trade_day": True, "status": r.get("note") or r["state"], "state": r["state"], "checked": now.strftime("%H:%M:%S")}
    if r["state"] in ("open", "closed"):
        try:
            vb = _bars(day, "india vix")
        except Exception:
            vb = []
        t_in = r["entry_ts"]; vin = _vix_at(vb, t_in)
        tr = next((t for t in st["trades"] if t["day"] == k), None) or {"day": k}
        tr.update(rule=RULE, setup=r["setup"], side="long" if r["side"] == 1 else "short", entry=r["entry"], stop=r["stop"],
                  opened=t_in.strftime("%Y-%m-%d %H:%M"), range_hi=r["range_hi"], range_lo=r["range_lo"], range_pct=r["range_pct"],
                  gex_date=gd, gex=G["gex"], vix_in=vin, expiry=str(next_expiry(day)), status=r["state"])
        x = r.get("exit") if r["state"] == "closed" else r["now"]; t_out = r.get("exit_ts") if r["state"] == "closed" else r["now_ts"]
        vout = _vix_at(vb, t_out) or vin
        if vin:
            mny = money(r["side"], r["entry"], x, t_in.replace(tzinfo=None), t_out.replace(tzinfo=None), vin, vout)
            tr["legs"] = mny
        if r["state"] == "closed":
            tr.update(exit=x, closed=t_out.strftime("%Y-%m-%d %H:%M"), exit_reason=r["why"], pnl=(tr.get("legs") or {}).get("pnl"))
        else:
            tr.update(now=x, now_at=t_out.strftime("%H:%M"), pnl_open=(tr.get("legs") or {}).get("pnl"))
        if not any(t is tr for t in st["trades"]):
            st["trades"].append(tr)
        D["status"] = f"{r['setup']} {tr['side']} at {r['entry']:.2f} ({tr['opened'][11:]})" + (f" - closed {tr['exit_reason']} at {x:.2f}" if r["state"] == "closed" else "")
    D["done"] = r["state"] in ("closed", "none") or final
    st["days"][k] = D
    return True


def capture_close():
    """15:29:57 IST on a weekday: Nifty's last traded price from the Dhan quote = the test's 15:29 close (see _evening)."""
    now = _now(); k = str(now.date())
    tgt = now.replace(hour=15, minute=29, second=57, microsecond=0)
    if (tgt - now).total_seconds() > 0:
        time.sleep((tgt - now).total_seconds())
    try:
        import dhan_live as DL
        sid = DL.ids_index("nifty")
        row = ((DL.quote({"IDX_I": [sid]}).get("IDX_I") or {}).get(str(sid))) or {}
        ltp = row.get("last_price")
        if ltp:
            with _LOCK:
                st = _load(); st.setdefault("ltp_close", {})[k] = {"ltp": float(ltp), "at": _now().strftime("%H:%M:%S")}
                _save(st)
    except Exception as e:
        S["err"] = f"close capture: {type(e).__name__}: {str(e)[:120]}"


def _work():
    with _LOCK:
        st = _load(); now = _now()
        ch = _evening(st, now)
        ch = _session(st, now) or ch
        if ch:
            _save(st)


def tick():
    n = _now(); m = n.hour * 60 + n.minute
    if n.weekday() < 5 and 15 * 60 + 24 <= m <= 15 * 60 + 29 and S.get("cap_day") != str(n.date()) and \
            not getattr(threading, "_og01_cap", None) == str(n.date()):
        S["cap_day"] = str(n.date()); threading._og01_cap = str(n.date())          # one capture a day, even across reloads
        threading.Thread(target=capture_close, name="og01-close", daemon=True).start()
    if S["busy"] or time.time() - S["t"] < EVERY:
        return
    S["t"] = time.time(); S["busy"] = True

    def run():
        try:
            _work(); S["err"] = S["err"] if S["err"] and S["err"].startswith("bhavcopy") else None
        except Exception as e:
            S["err"] = f"{type(e).__name__}: {str(e)[:160]}"
        finally:
            S["busy"] = False
            try:                                        # heartbeat for the Kairos watch / checks (the state file only changes on news)
                os.makedirs(OUT, exist_ok=True)
                with open(os.path.join(OUT, "heartbeat.json.tmp"), "w") as f:
                    json.dump({"at": _now().strftime("%Y-%m-%d %H:%M:%S"), "err": S["err"], "last_bars": S["last_bars"]}, f)
                os.replace(os.path.join(OUT, "heartbeat.json.tmp"), os.path.join(OUT, "heartbeat.json"))
            except Exception:
                pass
    threading.Thread(target=run, name="og01", daemon=True).start()


def trades():
    try:
        return _load().get("trades", [])
    except Exception:
        return []


def status():
    try:
        st = _load()
    except Exception as e:
        return {"error": str(e)[:160]}
    today = str(_now().date())
    nk = sorted(st["gex"])[-1] if st["gex"] else None
    return {"rule": RULE, "start": START, "err": S["err"], "last_bars": S["last_bars"],
            "latest_gex": {"date": nk, **(st["gex"].get(nk) or {})} if nk else None,
            "next_session_trade_day": (st["gex"][nk]["gex"] < 0) if nk else None,
            "today": st["days"].get(today), "gex": st["gex"], "days": st["days"], "trades": st["trades"]}
