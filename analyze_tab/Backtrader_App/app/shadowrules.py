"""SHADOW RISK RULES for the Kairos Desk (2026-11-21, Nikhil: "run both in shadow mode and add that chart on Kairos to keep a watch").

WATCH ONLY - this never pauses, blocks or changes a trade. It replays the Desk's own paper trades and answers:
"if these two rules were switched on, which trades would Kairos have skipped, and would that have helped?"
  Rule A  drawdown pause : closed-trade equity (in R) falls 10R below its peak (= 5 % at 0.5 % risk a trade, the Grok guide's rule)
                           -> no new entries for 7 days, then resume with a fresh peak.
  Rule B  loss-streak pause: 2 losing exits in a row on the same day (IST) -> no new entries for the rest of that day.
Checked at each entry using only trades closed BEFORE that entry (no lookahead). Trades with no R recorded count 0R for Rule A
(sign of the P&L still counts for Rule B) - their number is shown.
Also serves the backtest comparison (MASTER_BACKTESTER/experiments/risk_rules_2026_11_21/result.json: the 7 Qualified strategies,
3,152 trades 2012-2026) so the Kairos tab shows both. Log: data_store/livedesk/aidesk/shadow_rules.json (read by the Post-Mortem)."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STATE = os.path.join(ROOT, "data_store", "livedesk", "aidesk", "state.json")
OUT = os.path.join(ROOT, "data_store", "livedesk", "aidesk", "shadow_rules.json")
MB = os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER")
BT = os.path.join(MB, "experiments", "risk_rules_2026_11_21", "result.json")
IST = timezone(timedelta(hours=5, minutes=30))
DD_R, PAUSE_D = 10.0, 7
START = "2026-11-21"                      # shadow mode switched on (earlier trades are replayed for context)
_C: dict = {"t": 0.0, "v": None}


def _ts(x):
    try:
        return datetime.strptime(str(x)[:16], "%Y-%m-%d %H:%M")
    except Exception:
        return None


def _num(x):
    try:
        return float(x)
    except Exception:
        return None


def replay(trades, now=None):
    tr = []
    for t in trades:
        e, x = _ts(t.get("taken_at") or t.get("opened_src")), _ts(t.get("closed"))
        if e is None:
            continue
        r, p = _num(t.get("r")), _num(t.get("pnl"))
        tr.append({"rule": t.get("rule"), "market": t.get("market"), "desk": t.get("desk"), "entry": e, "exit": x, "r": r, "pnl": p,
                   "loss": (r < 0) if r is not None else (p is not None and p < 0), "ccy": t.get("ccy"), "open": t.get("status") != "closed"})
    tr.sort(key=lambda z: z["entry"])
    eq = peak = 0.0
    pause_until = None
    blocked_day, streak_day, streak = None, None, 0
    pending, events, out = [], [], []

    def close_until(ts):
        nonlocal eq, peak, blocked_day, streak_day, streak
        pending.sort(key=lambda z: z["exit"])
        while pending and pending[0]["exit"] is not None and pending[0]["exit"] <= ts:
            z = pending.pop(0)
            eq += z["r"] or 0.0
            peak = max(peak, eq)
            d = z["exit"].date()
            if d != streak_day:
                streak_day, streak = d, 0
            streak = streak + 1 if z["loss"] else 0
            if streak >= 2 and blocked_day != d:
                blocked_day = d
                events.append({"t": z["exit"].strftime("%Y-%m-%d %H:%M"), "rule": "B", "text": f"2 losses in a row today - Rule B would pause new entries for the rest of {d}"})

    for z in tr:
        close_until(z["entry"])
        why = None
        if pause_until is not None and z["entry"] >= pause_until:
            pause_until = None
            peak = eq
        if pause_until is not None:
            why = "A"
        elif peak - eq >= DD_R:
            pause_until = z["entry"] + timedelta(days=PAUSE_D)
            events.append({"t": z["entry"].strftime("%Y-%m-%d %H:%M"), "rule": "A",
                           "text": f"Down {peak - eq:.1f}R from peak - Rule A would pause new entries until {pause_until:%Y-%m-%d %H:%M}"})
            why = "A"
        if why is None and blocked_day is not None and z["entry"].date() == blocked_day:
            why = "B"
        out.append({**z, "blocked": why})
        if not why:
            pending.append(z)
    now = now or datetime.now(IST).replace(tzinfo=None)
    close_until(now)
    status = "ACTIVE"
    if pause_until is not None and now < pause_until:
        status = f"WOULD BE PAUSED until {pause_until:%Y-%m-%d %H:%M} (Rule A)"
    elif peak - eq >= DD_R:
        status = "WOULD PAUSE at the next entry (Rule A)"
    elif blocked_day == now.date():
        status = "WOULD BE PAUSED for the rest of today (Rule B)"
    # curves in exit order: without = every trade, with = only trades the rules allow
    closed = sorted([z for z in out if z["exit"] is not None and not z["open"]], key=lambda z: z["exit"])
    cw = cwo = 0.0
    curve = []
    for z in closed:
        cwo += z["r"] or 0.0
        if not z["blocked"]:
            cw += z["r"] or 0.0
        curve.append({"t": z["exit"].strftime("%Y-%m-%d %H:%M"), "without": round(cwo, 2), "with": round(cw, 2)})
    blk = [z for z in out if z["blocked"]]
    money = {}                                                   # P&L in money per currency, with and without (closed trades)
    for z in closed:
        c = z["ccy"] or "?"
        m = money.setdefault(c, {"without": 0.0, "with": 0.0, "skipped": 0.0})
        m["without"] += z["pnl"] or 0.0
        if z["blocked"]:
            m["skipped"] += z["pnl"] or 0.0
        else:
            m["with"] += z["pnl"] or 0.0
    money = {c: {k: round(v, 2) for k, v in m.items()} for c, m in money.items()}
    return {"status": status, "dd_now_R": round(peak - eq, 2), "eq_with_R": round(cw, 2), "eq_without_R": round(cwo, 2),
            "trades": len(out), "closed": len(closed), "no_r": sum(1 for z in closed if z["r"] is None),
            "blocked": [{"t": z["entry"].strftime("%Y-%m-%d %H:%M"), "rule": z["rule"], "market": z["market"], "why": z["blocked"],
                         "r": z["r"], "pnl": z["pnl"], "ccy": z["ccy"], "open": z["open"]} for z in blk],
            "blocked_R": round(sum((z["r"] or 0.0) for z in blk if not z["open"]), 2), "money": money, "events": events[-30:], "curve": curve}


def _backtest():
    try:
        o = json.load(open(BT))
    except Exception:
        return None
    names = ("Without", "A: 5% drawdown pause", "B: 2 losses a day pause", "A + B")
    years = sorted({int(y) for n in names for y in (o.get(n) or {}).get("yearly", {})})
    series = {}
    for n in names:
        c, vals = 0.0, []
        for y in years:
            c += (o[n]["yearly"].get(str(y)) or 0.0)
            vals.append(round(c, 1))
        series[n] = vals
    keys = ("trades", "total_R", "max_dd_R", "pf", "years_neg", "years", "ret_over_dd", "skipped", "skipped_R")
    return {"years": years, "series": series, "table": {n: {k: o[n].get(k) for k in keys} for n in names},
            "n_all": o.get("n_all"), "first": o.get("first"), "last": o.get("last"), "file": "MASTER_BACKTESTER/experiments/risk_rules_2026_11_21/"}


def build():
    if _C["v"] is not None and time.time() - _C["t"] < 30:
        return _C["v"]
    try:
        st = json.load(open(STATE))
    except Exception as e:
        return {"ok": False, "error": f"Kairos state not readable: {e}"[:160]}
    live = replay((st.get("closed") or []) + (st.get("open") or []))
    since = [b for b in live["blocked"] if b["t"][:10] >= START]
    v = {"ok": True, "at": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), "mode": "SHADOW - watch only, Kairos is not paused by this",
         "rules": {"A": f"pause new entries {PAUSE_D} days after a {DD_R:.0f}R fall from the peak (5 % at 0.5 % risk a trade)",
                   "B": "pause new entries for the rest of the day after 2 losses in a row that day"},
         "shadow_since": START, "live": live, "would_have_skipped_since_start": len(since), "backtest": _backtest()}
    try:
        tmp = OUT + ".tmp"
        json.dump(v, open(tmp, "w"), indent=1, default=str)
        os.replace(tmp, OUT)
    except Exception:
        pass
    _C.update(t=time.time(), v=v)
    return v
