"""QUANT LAB (2026-11-21, Nikhil: "add a feature to run simulations for all strategies like quant style and make predictions also ..
scan from existing sets where we can strengthen it .. add a new tab for more experimenting").

Read only. Uses the Strategy Library's saved backtest trades (data_store/strategy_library/trades/<id>.json) - the same trades
every library PDF is built from - so nothing here re-tunes or re-tests a strategy.
  list()      every strategy with trades: unit (R when the trades carry R, else % return per trade), trades a year, PF, win %,
              mean / spread per trade, total, worst fall, and Kairos's live R for its rules (data_store/livedesk/aidesk/state.json)
  trades(id)  the trade values in time order (the browser runs the Monte Carlo simulations from these)
  scan(id)    STRENGTHEN SCAN - groups of trades (market, side, exit reason, holding time, regime) that were weak (PF < 1) in BOTH the
              first 70 % and the last 30 % of the history, or strong in both. These are IDEAS seen on the full history: they must be
              confirmed on data not used (Kairos Lab forward, other markets, a later period) - queue() sends one to the Researcher.
  portfolio() the Qualified strategies together: monthly correlation and what each adds to total R and to the worst fall.
  queue(id, dim, val)  appends ONE "Strengthen" row to the Researcher's registry (shared lock, 9 fields checked), on Nikhil's click.
Served by livedesk at /api/livedesk/quantlab?op=list|trades|scan|portfolio|queue. Paper and research only, not advice."""
from __future__ import annotations

import csv
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LIB = os.path.join(ROOT, "data_store", "strategy_library")
TR = os.path.join(LIB, "trades")
DESK = os.path.join(ROOT, "data_store", "livedesk", "aidesk", "state.json")
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
LOCK = os.path.join(ROOT, "app", "agents", "registry.lock")
IST = timezone(timedelta(hours=5, minutes=30))
SPLIT = 0.70
MIN_N, MIN_EARLY, MIN_LATE = 30, 15, 8
_C: dict = {}


def _j(p, d):
    try:
        return json.load(open(p))
    except Exception:
        return d


def _ts(x):
    try:
        return datetime.strptime(str(x)[:16].replace("T", " "), "%Y-%m-%d %H:%M") if len(str(x)) > 10 else datetime.strptime(str(x)[:10], "%Y-%m-%d")
    except Exception:
        return None


def _lib():
    p = os.path.join(LIB, "library.json")
    mt = os.path.getmtime(p) if os.path.exists(p) else 0
    if _C.get("lib_mt") != mt:
        _C.update(lib=_j(p, {}), lib_mt=mt, trades={}, scan={}, port=None)
    return _C["lib"]


def _trades(sid):
    if sid in _C.get("trades", {}):
        return _C["trades"][sid]
    raw = _j(os.path.join(TR, os.path.basename(sid) + ".json"), [])
    useR = sum(1 for t in raw if t.get("R") is not None) >= 0.9 * max(1, len(raw))
    out = []
    for t in raw:
        v = t.get("R") if useR else t.get("ret_pct")
        e, x = _ts(t.get("entry_time")), _ts(t.get("exit_time"))
        if v is None or x is None:
            continue
        out.append({"v": float(v), "exit": x, "entry": e or x, "market": str(t.get("market") or "?"), "side": str(t.get("side") or "?"),
                    "why": str(t.get("why") or "?")})
    out.sort(key=lambda z: z["exit"])
    res = {"unit": "R" if useR else "% per trade", "t": out}
    _C.setdefault("trades", {})[sid] = res
    return res


def _pf(vals):
    g = sum(v for v in vals if v > 0)
    l = -sum(v for v in vals if v < 0)
    return round(g / l, 2) if l > 0 else (99.0 if g > 0 else None)


def _maxdd(vals):
    c = pk = dd = 0.0
    for v in vals:
        c += v
        pk = max(pk, c)
        dd = min(dd, c - pk)
    return dd


def _stats(T):
    v = [z["v"] for z in T]
    n = len(v)
    if not n:
        return {"n": 0}
    yrs = max((T[-1]["exit"] - T[0]["entry"]).days / 365.25, 0.25)
    m = sum(v) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / max(1, n - 1))
    return {"n": n, "first": T[0]["entry"].strftime("%Y-%m-%d"), "last": T[-1]["exit"].strftime("%Y-%m-%d"), "years": round(yrs, 1),
            "per_year": round(n / yrs, 1), "mean": round(m, 4), "sd": round(sd, 4), "win": round(100 * sum(1 for x in v if x > 0) / n, 1),
            "pf": _pf(v), "total": round(sum(v), 2), "max_dd": round(_maxdd(v), 2),
            "sharpe_like": round(m / sd * math.sqrt(n / yrs), 2) if sd > 0 else None, "markets": len({z["market"] for z in T})}


def _live(e):
    """Kairos Desk closed trades for this strategy's live rules (R)."""
    rules = set(e.get("live_rules") or [])
    if not rules:
        return []
    st = _j(DESK, {})
    out = []
    for t in st.get("closed") or []:
        if t.get("rule") in rules and t.get("r") is not None:
            out.append({"t": str(t.get("closed") or "")[:16], "r": float(t["r"]), "market": t.get("market")})
    return out


SHOW = ("Qualified", "Confirmed · Needs Live Rule", "Lab Graduate", "Shortlist")


def list_():
    L = (_lib().get("strategies") or {})
    rows = []
    for sid, e in L.items():
        if not os.path.exists(os.path.join(TR, sid + ".json")):
            continue
        d = _trades(sid)
        s = _stats(d["t"])
        if not s.get("n"):
            continue
        if e.get("status") not in SHOW:                       # 2026-11-23 (polish fix 1): only strategies that passed (no live-rule-only losers)
            continue
        lv = _live(e) if d["unit"] == "R" else []
        try:
            lib_pf = round(float((e.get("kpi") or {}).get("pf")), 2)   # the Library's headline PF (after costs) - same number on every page
        except Exception:
            lib_pf = None
        rows.append({"id": sid, "name": e.get("name"), "status": e.get("status"), "unit": d["unit"], "tf": e.get("timeframe"), "lib_pf": lib_pf,
                     "asset": e.get("asset"), **s, "live": lv, "live_n": len(lv), "live_R": round(sum(x["r"] for x in lv), 2)})
    order = {"Qualified": 0, "Confirmed · Needs Live Rule": 1, "Lab Graduate": 2, "Shortlist": 3, "Retired": 9}
    rows.sort(key=lambda r: (order.get(r["status"], 5), -(r["pf"] or 0)))
    return {"ok": True, "at": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), "strategies": rows,
            "how": "Simulations re-sample each strategy's own backtest trades (bootstrap). They show the range of outcomes the backtest "
                   "implies - not a forecast of the market, and only as good as the backtest."}


def trades(sid):
    d = _trades(sid)
    T = d["t"]
    return {"ok": True, "id": sid, "unit": d["unit"], "v": [round(z["v"], 4) for z in T], "d": [z["exit"].strftime("%Y-%m-%d") for z in T],
            "stats": _stats(T)}


def _hold_bucket(T):
    hs = sorted(((z["exit"] - z["entry"]).total_seconds() / 3600 for z in T))
    if len(hs) < 9:
        return lambda z: "all"
    a, b = hs[len(hs) // 3], hs[2 * len(hs) // 3]
    fmt = lambda h: f"{h:.0f}h" if h < 72 else f"{h / 24:.0f}d"
    return lambda z: (f"short hold (< {fmt(a)})" if (z["exit"] - z["entry"]).total_seconds() / 3600 <= a
                      else f"long hold (> {fmt(b)})" if (z["exit"] - z["entry"]).total_seconds() / 3600 > b else "middle hold")


def scan(sid):
    if sid in _C.get("scan", {}):
        return _C["scan"][sid]
    e = (_lib().get("strategies") or {}).get(sid) or {}
    d = _trades(sid)
    T = d["t"]
    if len(T) < MIN_N:
        return {"ok": True, "id": sid, "ideas": [], "checks": 0, "note": f"Only {len(T)} trades - too few to scan (needs {MIN_N})."}
    cut = T[int(len(T) * SPLIT)]["exit"]
    base = _stats(T)
    # only things KNOWN BEFORE the entry can become a rule: market, side, and (below) the regime of the day before.
    # Exit type and holding time are outcomes (a stop exit always loses) - they are shown as a description, never as an idea.
    dims = {"Market": lambda z: z["market"], "Side": lambda z: z["side"]}
    ideas, checks = [], 0
    for dim, f in dims.items():
        groups = {}
        for z in T:
            groups.setdefault(f(z), []).append(z)
        if len(groups) < 2:
            continue
        for val, g in groups.items():
            early = [z["v"] for z in g if z["exit"] < cut]
            late = [z["v"] for z in g if z["exit"] >= cut]
            if len(g) < MIN_N or len(early) < MIN_EARLY or len(late) < MIN_LATE:
                continue
            checks += 1
            pe, pl, pa = _pf(early), _pf(late), _pf([z["v"] for z in g])
            rest = [z["v"] for z in T if f(z) != val]
            kind = None
            if pe is not None and pl is not None and pe < 1 and pl < 1:
                kind = "Weak"
            elif pe is not None and pl is not None and pe > 1.3 and pl > 1.3 and (pa or 0) > (base.get("pf") or 0) * 1.15:
                kind = "Strong"
            if not kind:
                continue
            ideas.append({"kind": kind, "dim": dim, "val": val, "n": len(g), "n_early": len(early), "n_late": len(late),
                          "pf": pa, "pf_early": pe, "pf_late": pl, "total": round(sum(z["v"] for z in g), 2),
                          "without_pf": _pf(rest), "without_total": round(sum(rest), 2), "without_dd": round(_maxdd(rest), 2),
                          "idea": (f"Skip {dim.lower()} = {val}" if kind == "Weak" else f"Focus: {dim.lower()} = {val} carries the edge")})
    # regime (from the library's own regime tags, early / late already split there)
    rg = e.get("regime") or {}
    for dim, key, words in (("Volatility", "by_vol", {"Busy": "Volatile", "Hot": "Very Volatile"}), ("Trend", "by_trend", {"Up": "Bullish", "Flat": "Sideways", "Down": "Bearish"})):
        for val, c in (rg.get(key) or {}).items():
            if not isinstance(c, dict) or (c.get("n") or 0) < MIN_N or (c.get("n_early") or 0) < MIN_EARLY or (c.get("n_late") or 0) < MIN_LATE:
                continue
            checks += 1
            pe, pl = c.get("pf_early"), c.get("pf_late")
            kind = "Weak" if (pe is not None and pl is not None and pe < 1 and pl < 1) else \
                   "Strong" if (pe is not None and pl is not None and pe > 1.3 and pl > 1.3 and (c.get("pf") or 0) > (base.get("pf") or 0) * 1.15) else None
            if kind:
                w = words.get(val, val)
                ideas.append({"kind": kind, "dim": f"Regime ({dim.lower()})", "val": w, "n": c.get("n"), "n_early": c.get("n_early"), "n_late": c.get("n_late"),
                              "pf": round(c.get("pf") or 0, 2), "pf_early": round(pe, 2), "pf_late": round(pl, 2), "total": None,
                              "without_pf": None, "without_total": None, "without_dd": None,
                              "idea": f"Skip {w} days (regime known the day before entry)" if kind == "Weak" else f"Focus: {w} days carry the edge"})
    ideas.sort(key=lambda x: (x["kind"] != "Weak", -(x["n"] or 0)))
    hb = _hold_bucket(T)                                         # description only: where the result comes from
    desc = {}
    for dim, f in (("Exit", lambda z: z["why"]), ("Holding", hb)):
        g = {}
        for z in T:
            g.setdefault(f(z), []).append(z["v"])
        desc[dim] = sorted([{"val": k, "n": len(v), "total": round(sum(v), 2), "share": round(100 * len(v) / len(T), 1), "pf": _pf(v)} for k, v in g.items()],
                           key=lambda x: -x["n"])[:8]
    v = {"ok": True, "id": sid, "name": e.get("name"), "unit": d["unit"], "split": cut.strftime("%Y-%m-%d"), "checks": checks,
         "base": base, "ideas": ideas, "describe": desc,
         "note": f"{checks} groups checked; by luck alone about {max(1, round(checks * 0.05))} could look weak or strong in both halves. "
                 "Every idea here was SEEN on this history, so it can only be confirmed on data not used (Kairos Lab forward, other markets, a later period)."}
    _C.setdefault("scan", {})[sid] = v
    return v


def portfolio():
    if _C.get("port"):
        return _C["port"]
    L = (_lib().get("strategies") or {})
    ids = [k for k, e in L.items() if e.get("status") == "Qualified" and os.path.exists(os.path.join(TR, k + ".json")) and _trades(k)["unit"] == "R"]
    monthly = {}
    for k in ids:
        for z in _trades(k)["t"]:
            m = z["exit"].strftime("%Y-%m")
            monthly.setdefault(m, {}).setdefault(k, 0.0)
            monthly[m][k] += z["v"]
    months = sorted(monthly)
    first = {k: min(z["exit"] for z in _trades(k)["t"]).strftime("%Y-%m") for k in ids}
    ser = {k: [monthly[m].get(k, 0.0) if m >= first[k] else None for m in months] for k in ids}

    def corr(a, b):
        p = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
        if len(p) < 24:
            return None
        ma, mb = sum(x for x, _ in p) / len(p), sum(y for _, y in p) / len(p)
        sa = math.sqrt(sum((x - ma) ** 2 for x, _ in p)); sb = math.sqrt(sum((y - mb) ** 2 for _, y in p))
        return round(sum((x - ma) * (y - mb) for x, y in p) / (sa * sb), 2) if sa and sb else None

    C = {a: {b: corr(ser[a], ser[b]) for b in ids} for a in ids}
    tot = [sum(v for v in (monthly[m].values())) for m in months]
    all_total, all_dd = round(sum(tot), 1), round(_maxdd(tot), 1)
    contrib = []
    for k in ids:
        wo = [sum(v for kk, v in monthly[m].items() if kk != k) for m in months]
        contrib.append({"id": k, "name": L[k].get("name"), "total": round(sum(x for x in ser[k] if x is not None), 1),
                        "without_total": round(sum(wo), 1), "without_dd": round(_maxdd(wo), 1),
                        "adds_R": round(all_total - sum(wo), 1), "dd_change": round(all_dd - _maxdd(wo), 1)})
    v = {"ok": True, "ids": ids, "names": {k: L[k].get("name") for k in ids}, "corr": C, "months": months,
         "monthly_total": [round(x, 2) for x in tot], "total": all_total, "max_dd": all_dd, "contrib": contrib,
         "monthly": {k: [None if x is None else round(x, 3) for x in ser[k]] for k in ids},
         "note": "Monthly R of each Qualified strategy (1R per trade). Correlation needs 24+ shared months. 'Adds' = portfolio total minus the total without it."}
    _C["port"] = v
    return v


def queue(sid, dim, val):
    s = scan(sid)
    it = next((x for x in s.get("ideas") or [] if x["dim"] == dim and str(x["val"]) == str(val)), None)
    if not it:
        return {"ok": False, "error": "idea not found in the current scan"}
    name = s.get("name") or sid
    idea = f"Strengthen {name}: {it['idea']}"
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    rows = list(csv.reader(open(REG, newline="")))
    if any(len(r) > 1 and r[1] == idea for r in rows):
        return {"ok": True, "already": True, "idea": idea}
    for _ in range(18):
        t = open(LOCK).read() if os.path.exists(LOCK) else "free"
        if t.startswith("held") and time.time() - os.path.getmtime(LOCK) < 300:
            time.sleep(10)
            continue
        break
    else:
        return {"ok": False, "error": "registry is busy (another agent is writing) - try again in a minute"}
    open(LOCK, "w").write(f"held by Quant Lab {now}")
    try:
        rows = list(csv.reader(open(REG, newline="")))
        notes = (f"PRIORITY - Nikhil queued from the Quant Lab {now}. {it['kind']} group in the {s['unit']} backtest trades of {sid}: "
                 f"{it['dim']} = {it['val']}, PF {it['pf']} on {it['n']} (first 70 % {it['pf_early']} on {it['n_early']}, last 30 % {it['pf_late']} on {it['n_late']}, split {s['split']}). "
                 f"Seen on the full history ({s['checks']} groups checked) - confirm ONLY on data not used: Kairos Lab forward record, other markets, or a later period. "
                 f"One change only; fix the rule and the rejection test before looking at results.")
        rows.append([datetime.now(IST).strftime("%Y-%m-%d"), idea, "Quant Lab strengthen scan (Nikhil)", name, "yes", "QUEUED (explore)", "", notes, "data_store/strategy_library/trades/" + sid + ".json"])
        tmp = REG + ".tmp"
        csv.writer(open(tmp, "w", newline="")).writerows(rows)
        os.replace(tmp, REG)
        bad = [i for i, r in enumerate(csv.reader(open(REG, newline=""))) if len(r) != 9]
    finally:
        open(LOCK, "w").write(f"free {now}")
    return {"ok": not bad, "idea": idea, "bad_rows": bad[:3]}


def api(q):
    op = q.get("op", "list")
    try:
        if op == "list":
            return list_()
        if op == "trades":
            return trades(q.get("id", ""))
        if op == "scan":
            return scan(q.get("id", ""))
        if op == "portfolio":
            return portfolio()
        if op == "queue":
            return queue(q.get("id", ""), q.get("dim", ""), q.get("val", ""))
        if op == "failed":                              # 2026-11-21 (Nikhil): Monte Carlo second look at every failed backtest (app/qlfailed.py)
            import importlib as _il, sys as _sys
            _sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))) if os.path.dirname(os.path.abspath(__file__)) not in _sys.path else None
            m = _il.import_module("qlfailed")
            mt = os.path.getmtime(m.__file__)
            if getattr(m, "_MT", None) != mt:
                m = _il.reload(m); m._MT = mt
            return m.api(q)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
    return {"ok": False, "error": "unknown op"}
