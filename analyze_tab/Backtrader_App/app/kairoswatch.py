"""
KAIROS WATCH - why the agent is not trading (2026-11-13, Nikhil: "Keep recording why trades are not getting triggered or ignored need
clear reasoning .. can create another parallel service").

A separate service beside the agent (app/aidesk.py). Every 60 s, for every rule in the agent book it records, in plain words:
  * Fires         when the rule can fire at all (session window, candle close, once a day, weekly, monthly)
  * Window        open now or not, and why
  * Signals Today and the last signal; what the agent did with each (TAKE / SKIP and the skip reason, from decisions.jsonl)
  * Engine        the rule engine's own error, if any (e.g. a data-feed rate limit)
  * Waiting For   what the rule itself saw and why nothing qualified (rule-specific: stock scans and near misses, stocks in play,
                  candle checks, the rule's own log), else a generic line
  * If It Fired Now  the agent's L0 / limits gate run on a pretend long and short signal right now: pass, or exactly what would block it
  * Why No Trade  one sentence built from the above, most important reason first
It also lists the record-only rules that fired today and why the agent leaves them out (Research Lane verdicts).

Log: data_store/livedesk/aidesk/watch/<date>.jsonl - a row whenever a rule's reason changes, plus a full snapshot every 30 minutes.
Read-only: nothing here changes the agent, the rules or any trade. Paper only. Not financial advice.
"""
from __future__ import annotations

import csv
import glob
import importlib
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LD = os.path.join(ROOT, "data_store", "livedesk")
OUT = os.path.join(LD, "aidesk", "watch")
IST = timezone(timedelta(hours=5, minutes=30))
EVERY = 60
S: dict = globals().get("S") or {"t": 0.0, "busy": False, "err": None, "at": None, "rows": [], "research": [], "last_why": {}, "snap_t": 0.0, "changes": []}

FIRES = {   # when each agent-book rule can produce a signal
    "dom_ix_break": "intraday, on a break of a DOM level (Nifty / Bank Nifty futures)",
    "svb": "intraday 5-min scans, top-10 F&O stocks breaking a key level", "svb_tr": "intraday 5-min scans (same signals as svb, trailing exit)",
    "sorb": "opening range break of stocks in play (gap + relative volume), morning only",
    "fsb2": "F&O short build-up scan", "bkf": "F&O break-fade scan",
    "emapbv3_4h": "each 4H candle close (UTC 00/04/08/12/16/20), no Sat / Sun entries", "emapb_cs": "each 4H candle close, shorts in calm markets only",
    "emapb_1h_cs": "each 1H candle close, shorts in calm markets only", "qph": "daily close, 30-day high break", "b4h_v4": "each 4H candle close",
    "cbcsol": "SOL daily close (CBC flip)", "stfa": "intraday, Supertrend + Fisher + ADX on Nifty",
    "istr_n": "weekly, about 15:15, only in positive-gamma weeks", "icon_s": "weekly, about 15:15, only in positive-gamma weeks",
    "vcy_day": "once a day at 10:30 (sell straddle)", "vcy_night": "once a day at about 15:25 (buy straddle)",
    "og01": "evening NSE F&O bhavcopy -> Nifty GEX; next session only if negative: 1-min Nifty opening ranges, entry 09:21-10:29",
    "s261123_1_bnf": "NSE end-of-day bhavcopy (about 19:00 IST): close 20 % below the 25-day average -> buy next open",
    "n5m": "monthly rebalance (first trading day)", "n5i": "monthly rebalance (first trading day)",
    "b4h": "each 4H candle close, ETH only (block break with taker volume)", "t55": "daily session close, 55-session high break (metals, longs only)",
    "ras": "each 4H candle close, EMA 8/21 cross above the 2-day SMA50 (longs only)",
    "s07": "each UTC daily close, stop orders at the 20-day high / low (both sides)",
    "s02": "each 4H candle close, expansion candle at a 20-close high / low (both sides)",
}
STATE_DIR = {"svb": "stockvb", "svb_tr": "stockvb", "sorb": "stockorb", "fsb2": "fnoshort", "bkf": "fnobreakfade", "dom_ix_break": "domcards",
             "emapbv3_4h": "emapbv3_4h", "emapb_cs": "emapb_cs", "emapb_1h_cs": "emapb_1h_cs", "qph": "qphigh", "b4h_v4": "break4h", "cbcsol": "cbcsol",
             "stfa": "stfisher", "istr_n": "idxstrangle", "icon_s": "idxstrangle", "vcy_day": "volcycle", "vcy_night": "volcycle", "n5m": "n500mom", "n5i": "n500ind", "b4h": "break4h", "t55": "trend55",
             "ras": "passbooks", "s07": "passbooks", "s02": "passbooks", "s261123_1_bnf": "bnfdip", "og01": "og01"}   # 15 Nov: passed strategies (app/passbooks.py)
ERR_KEY = {"emapbv3_4h": "emapb_err", "emapb_cs": "emapb_err", "emapb_1h_cs": "emapb_err", "stfa": "stf_err", "cbcsol": "cbcsol_err"}
GROUP_KEY = {"india_ix": "NIFTY", "india_stk": "NIFTY", "india_opt": "NIFTY", "india_swing": "NIFTY", "crypto": "BTC", "metals": "GOLD"}


def _A():
    return sys.modules.get("aidesk") or importlib.import_module("aidesk")


def _now():
    return datetime.now(IST).replace(tzinfo=None)


def _jload(p):
    try:
        return json.load(open(p))
    except Exception:
        return None


def _short(x, n=200):
    s = " ".join(str(x).split())
    return s if len(s) <= n else s[: n - 1] + "…"


# ------------------------------------------------------------------ what the rule itself saw (rule-specific adapters, generic fallback)
def _stockvb(today):
    d = _jload(os.path.join(LD, "stockvb", f"day_{today}.json"))
    if not d:
        return "no scan file yet today"
    sig = d.get("signals") or []
    if not sig:
        return f"{d.get('scans', 0)} scans, no stock broke a key level yet"
    try:
        V = sys.modules.get("stockvb") or importlib.import_module("stockvb")
        SP, AD, RV = V.SPIKE, V.ADX_MIN, V.RVOL
    except Exception:
        SP, AD, RV = 6.0, 25.0, 2.0
    ok = [s for s in sig if s.get("pass")]
    fails = {"volume spike": 0, "relative volume": 0, "ADX": 0, "DI against": 0}
    for s in sig:
        if s.get("pass"):
            continue
        fails["volume spike"] += (s.get("spike") or 0) < SP
        fails["relative volume"] += (s.get("rvol") or 0) < RV
        fails["ADX"] += (s.get("adx") or 0) <= AD
        fails["DI against"] += not s.get("di_with")
    near = sorted((s for s in sig if not s.get("pass")), key=lambda s: -((s.get("spike") or 0) / SP + (s.get("rvol") or 0) / RV))[:2]
    nt = "; ".join(f"{s['sym']} {s.get('level')} at {s.get('at')}: spike {s.get('spike')}/{SP:g}, rvol {s.get('rvol')}/{RV:g}, ADX {s.get('adx')}/{AD:g}"
                   for s in near)
    return (f"{d.get('scans', 0)} scans, {len(sig)} level breaks, {len(ok)} passed. Missing: "
            + ", ".join(f"{k} ({v})" for k, v in fails.items() if v) + (f". Closest: {nt}" if nt else ""))


def _stockorb(today):
    d = _jload(os.path.join(LD, "stockorb", f"day_{today}.json"))
    if not d:
        return "no stocks-in-play scan yet today", None
    ip = d.get("in_play")
    if ip is None:
        return "stocks-in-play scan not run yet (needs the 09:15-09:30 opening range)", d.get("err")
    sk = {x["sym"]: x.get("why") or x.get("di") for x in d.get("skipped") or []}
    txt = (f"in play: " + ", ".join(f"{x['sym']} (gap {x.get('gap_pct'):+.1f} %, RV {x.get('rv')})" for x in ip[:4])) if ip else \
        "no stock met gap >= 0.5 % and relative volume >= 2 at the open"
    if sk:
        txt += " · skipped: " + "; ".join(f"{k} - {v}" for k, v in list(sk.items())[:3])
    if ip and not d.get("trades"):
        waiting = [x["sym"] for x in ip if x["sym"] not in sk]
        ok = d.get("read_ok") or {}
        if waiting:
            txt += " · waiting for a 5-min close beyond the opening range (entries until 11:30): " + \
                   ", ".join(f"{w} (bars read {ok[w]})" if w in ok else w for w in waiting)
    err = d.get("err")
    if err and d.get("err_at"):
        err = f"{err} (at {d['err_at']})"
    return txt, err


def _emapb(book):
    d = _jload(os.path.join(LD, book, "state.json"))
    if not d:
        return "no state file yet"
    lb = d.get("last_bar") or {}
    last = max(lb.values()) if lb else None
    logs = [x for x in (d.get("log") or []) if isinstance(x, str)][-3:]
    return (f"{len(lb)} markets checked, last candle {str(last)[:16]} UTC" if last else "no candle checked yet") + \
        (" · log: " + " | ".join(_short(x, 90) for x in logs) if logs else " · no setup logged")


def _generic(rule, today):
    folder = os.path.join(LD, STATE_DIR.get(rule, rule))
    files = sorted(glob.glob(os.path.join(folder, "*.json")), key=os.path.getmtime)
    if not files:
        return "no state file found", None
    p = next((f for f in files[::-1] if today in os.path.basename(f)), files[-1])
    d = _jload(p)
    age = (time.time() - os.path.getmtime(p)) / 60
    if not isinstance(d, dict):
        # 15 Nov (Nikhil: "update all tabs"): a list file is the trade log, not a heartbeat - it only changes when a trade
        # opens or closes, so its age is not a sign the rule stopped. Say what it is.
        if os.path.basename(p).startswith("trades"):
            n = len(d) if isinstance(d, list) else 0
            return f"no new trade - last trade record {age / 60:.0f} h ago ({n} logged); the rule keeps checking every candle", None
        return f"state updated {age:.0f} min ago", None
    bits = []
    for k in ("status", "state", "reason", "why", "note", "msg"):
        if isinstance(d.get(k), str) and d[k]:
            bits.append(f"{k}: {d[k]}")
    for k in ("skipped", "missed", "log"):
        v = d.get(k)
        if isinstance(v, list) and v:
            bits.append(f"{k}: " + _short(v[-1], 120))
    return (_short(" · ".join(bits), 220) if bits else "no setup recorded") + f" (state {age:.0f} min old)", d.get("err") if isinstance(d.get("err"), str) else None


# ------------------------------------------------------------------ the agent's own gate on a pretend signal now
def _gate_now(A, rule, desk, fam, group, mode, st, regs, now):
    out = {}
    key = GROUP_KEY.get(group, "NIFTY")
    rg = A._regime_of(regs, key, group)
    fl = A._flags(regs, group, rg)
    used, byg = A._risk_used(st.get("open") or [])
    today = now.strftime("%Y-%m-%d")
    dr = sum((c.get("r") or 0) for c in st.get("closed") or [] if c.get("desk") == desk and str(c.get("closed", ""))[:10] == today)
    n_e = sum(1 for t in (st.get("open") or []) + (st.get("closed") or []) if t.get("desk") == desk and str(t.get("taken_at", ""))[:10] == today)
    hm = now.strftime("%H:%M")
    for side in ("long", "short"):
        why = []
        if getattr(A, "NO_LEVERAGE", False) and ((side == "short" and mode != "mirror") or (mode == "futures" and group in ("india_ix", "india_stk"))):
            why.append("no leverage - " + ("shorts need margin" if side == "short" else "India futures need margin"))
        if desk in (st.get("paused") or {}):
            why.append(f"desk paused ({st['paused'][desk]})")
        if group in ("india_ix", "india_stk") and not (A._trading_day(now.date()) and "09:20" <= hm <= "15:00"):
            why.append("outside 09:20-15:00 on an NSE trading day")
        if group == "india_opt" and not (A._trading_day(now.date()) and "09:20" <= hm <= "15:25"):
            why.append("outside 09:20-15:25 on an NSE trading day")
        if fam == "trend" and mode == "futures" and side == "long" and rg.get("trend") == "Down":
            why.append(f"{key} daily trend is Down (trend longs skipped)")
        if fam == "trend" and mode == "futures" and fl.get("n", 0) >= 2 and not (side == "short" and rg.get("trend") == "Down"):   # 22 Nov: shorts in a Down trend pass at half size
            why.append(f"{fl['n']} stress flags: " + "; ".join(fl.get("notes") or []))
        if rule in (st.get("bench") or {}):
            why.append("rule benched: " + str(st["bench"][rule]))
        if dr <= A.LIMITS["day_stop_r"]:
            why.append(f"{desk} day stop hit ({dr:+.2f}R)")
        if used + 1 > A.LIMITS["risk_total_r"]:
            why.append(f"risk budget full ({used:.1f}R of {A.LIMITS['risk_total_r']:.0f}R)")
        if byg.get(group, 0.0) + 1 > A.LIMITS["risk_group_r"]:
            why.append(f"{group} budget full ({byg.get(group, 0.0):.1f}R)")
        same = sum(1 for t in st.get("open") or [] if t.get("group") == group and t.get("side") == side)
        if same >= A.LIMITS["max_same_dir"]:
            why.append(f"{same} {side}s already open in {group}")
        if n_e >= A.LIMITS["max_entries_desk_day"]:
            why.append(f"{n_e} entries today on {desk} (max {A.LIMITS['max_entries_desk_day']})")
        out[side] = why
    tm = getattr(A, "TESTED_MKTS", {}).get(rule)
    return out, rg, fl, (sorted(tm) if tm else None)


def _decisions_today(A, today):
    by = {}
    try:
        with open(A.DEC) as f:
            for line in f:
                if today not in line[:40]:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if str(d.get("t", ""))[:10] == today:
                    by.setdefault(d.get("rule"), []).append(d)
    except Exception:
        pass
    return by


def _signals_today(A, today):
    by, research = {}, {}
    try:
        with open(A.TLOG, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if not str(r.get("opened_ist") or "").startswith(today):
                    continue
                if r.get("rule") in A.SOURCES:
                    by.setdefault(r["rule"], []).append(r)
                else:
                    research.setdefault(r.get("rule"), []).append(r)
    except Exception:
        pass
    return by, research


def run_pass():
    A = _A()
    now = _now(); today = now.strftime("%Y-%m-%d"); hm = now.strftime("%H:%M")
    st = A._load_state()
    regs, _ = A._regimes()
    decs = _decisions_today(A, today)
    sig, research = _signals_today(A, today)
    rb = sys.modules.get("regimeboard")
    errs = getattr(rb, "_OFP", {}) if rb else {}
    rows = []
    for rule, (desk, fam, group, mode) in A.SOURCES.items():
        gate, rg, fl, tm = _gate_now(A, rule, desk, fam, group, mode, st, regs, now)
        eng = errs.get(ERR_KEY.get(rule, "")) if ERR_KEY.get(rule) else None
        if rule in ("svb", "svb_tr"):
            wait = _stockvb(today)
        elif rule == "sorb":
            wait, e2 = _stockorb(today); eng = eng or e2
        elif rule.startswith("emapb"):
            wait = _emapb(rule)
        else:
            wait, e2 = _generic(rule, today); eng = eng or e2
        s_ = sig.get(rule) or []
        dd = decs.get(rule) or []
        last = max((str(r.get("opened_ist") or "") for r in s_), default=None)
        took = [d for d in dd if d.get("verdict") == "TAKE"]
        skipped = [d for d in dd if d.get("verdict") == "SKIP"]
        # the window, in words
        if group in ("india_ix", "india_stk", "india_opt"):
            end = "15:25" if group == "india_opt" else "15:00"
            if not A._trading_day(now.date()):
                win = "closed - not an NSE trading day"
            elif hm < "09:20":
                win = "not open yet (entries from 09:20)"
            elif hm > end:
                win = f"closed for today (no new entries after {end})"
            else:
                win = "open"
        elif group == "india_swing":
            win = "open only at the monthly rebalance"
        else:
            win = "open 24/7 at candle closes" + (" (no new EMA PB entries on Sat / Sun UTC)" if rule.startswith("emapb") and datetime.utcnow().weekday() >= 5 else "")
        # one sentence, most important reason first
        if took:
            why = f"Traded today: {len(took)} taken ({', '.join(d.get('market', '') for d in took[:3])})."
        elif skipped:
            why = f"Signal{'s' if len(skipped) > 1 else ''} came but the agent skipped: " + "; ".join(
                f"{d.get('market')} {d.get('side')} - {d.get('reason')}" for d in skipped[:2])
        elif s_ and not dd:
            why = f"{len(s_)} signal(s) logged by the rule but not seen by the agent yet (it reads the log every 60 s)."
        elif eng:
            why = f"Rule engine error: {_short(eng, 140)}"
        elif win != "open" and not win.startswith("open 24/7"):
            why = f"Window {win}."
        else:
            why = "The rule has not fired yet: " + _short(wait, 220)
        block = {k: v for k, v in gate.items() if v}
        gate_txt = "would pass" if not block else " · ".join(f"{k}s blocked: {', '.join(v)}" for k, v in block.items())
        if tm:
            gate_txt += f" · agent takes only {', '.join(tm)}"
        rows.append({"rule": rule, "desk": desk, "group": group, "fires": FIRES.get(rule, ""), "window": win, "signals_today": len(s_),
                     "last_signal": last, "taken": len(took), "skipped": len(skipped), "engine_err": _short(eng, 160) if eng else None,
                     "waiting_for": _short(wait, 300), "gate_now": gate, "gate_txt": gate_txt, "why": why,
                     "regime": {"trend": rg.get("trend"), "vol": rg.get("vol")}, "flags": fl.get("n", 0)})
    lane = []
    q = getattr(A, "RESEARCH_Q", {})
    for rule, rs in sorted(research.items(), key=lambda kv: -len(kv[1])):
        base = rule
        for suf in ("_5", "_15", "_30", "_60", "_240"):
            if rule.startswith("ofp_") and rule.endswith(suf):
                base = rule[: -len(suf)]
        v = q.get(rule) or q.get(base) or ("Queued", "waiting for its backtest")
        lane.append({"rule": rule, "signals_today": len(rs), "verdict": v[0], "why_out": f"record only - backtest verdict: {v[0]}. {v[1]}"})
    # change log
    now_s = now.strftime("%Y-%m-%d %H:%M:%S")
    changed = []
    for r in rows:
        key = r["why"] + "|" + r["gate_txt"]
        if S["last_why"].get(r["rule"]) != key:
            S["last_why"][r["rule"]] = key
            changed.append({"t": now_s, "rule": r["rule"], "why": r["why"], "gate": r["gate_txt"]})
    S["changes"] = (S["changes"] + changed)[-200:]
    try:
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, f"{today}.jsonl"), "a") as f:
            for c in changed:
                f.write(json.dumps(dict(c, kind="change")) + "\n")
            if time.time() - S["snap_t"] >= 1800:
                S["snap_t"] = time.time()
                f.write(json.dumps({"t": now_s, "kind": "snapshot", "rows": rows, "research": lane}, default=str) + "\n")
    except Exception as e:
        S["err"] = "log: " + str(e)[:120]
    S.update(rows=rows, research=lane, at=now_s)


def _work():
    try:
        run_pass(); S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {e}"[:200]
    finally:
        S["busy"] = False


def tick(force=False):
    if S["busy"] or (not force and time.time() - S["t"] < EVERY):
        return False
    S["t"], S["busy"] = time.time(), True
    threading.Thread(target=_work, name="kairoswatch", daemon=True).start()
    return True


def api():
    tick()
    return {"at": S["at"], "err": S["err"], "rows": S["rows"], "research": S["research"], "changes": S["changes"][-30:][::-1], "every": EVERY}
