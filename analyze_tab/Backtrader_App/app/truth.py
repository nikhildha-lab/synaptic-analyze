"""ONE SOURCE OF TRUTH (23 Nov 2026, Nikhil: "fix one by one all of them" - polish review fix 1).

Numbers that appear on more than one page are computed HERE, once, and every page reads them from facts():
  book      what Kairos trades now: rules in its book, split Qualified / Shortlist (aidesk desks + deskview tiers)
  lab       Kairos Lab forward testing: running, forward, graduated, retired (fwdlab/summary.json)
  library   what the Strategy Library has documented, by stage (library.json), and how many book rules it has not documented yet
  pf(id)    a strategy's headline profit factor = the Library's figure (after costs). Other pages may show more, but label it.
Read only, cached 30 s. Paper only, not advice."""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DS = os.path.join(ROOT, "data_store")
LIB = os.path.join(DS, "strategy_library", "library.json")
LAB = os.path.join(DS, "livedesk", "fwdlab", "summary.json")
_C: dict = globals().get("_C") or {"t": 0.0, "v": None, "lib_mt": None, "lib": None}


def _j(p, d=None):
    try:
        return json.load(open(p))
    except Exception:
        return d


def _lib():
    mt = os.path.getmtime(LIB) if os.path.exists(LIB) else None
    if _C.get("lib") is None or _C.get("lib_mt") != mt:
        _C["lib"] = _j(LIB, {}) or {}
        _C["lib_mt"] = mt
    return _C["lib"]


def _book():
    """Rules in Kairos's book now, with their tier - the same list the Kairos Book page shows."""
    rules, tiers = [], {}
    A = sys.modules.get("aidesk")
    try:
        D = A.api() if A is not None else {}
    except Exception:
        D = {}
    for d in (D.get("desks") or []):
        for r in d.get("rules") or []:
            if r not in rules:
                rules.append(r)
    meta, TIER = {}, {}
    try:
        dv = sys.modules.get("deskview")
        if dv is None:
            import importlib
            sys.path.insert(0, os.path.dirname(__file__))
            dv = importlib.import_module("deskview")
        meta, TIER = dv._book_meta(), getattr(dv, "TIER", {})
    except Exception:
        pass
    for r in rules:
        tiers[r] = (meta.get(r) or {}).get("tier") or TIER.get(r) or "Qualified"
    q = sum(1 for t in tiers.values() if t == "Qualified")
    return {"rules": len(rules), "qualified": q, "shortlist": len(rules) - q, "tiers": tiers,
            "text": f"{len(rules)} rules: {q} Qualified, {len(rules) - q} Shortlist"}


def _labf():
    s = _j(LAB, {}) or {}
    c = s.get("counts") or {}
    return {"running": c.get("running", c.get("strategies", 0)), "forward": c.get("Forward", 0), "graduated": c.get("Graduate", 0),
            "watch": c.get("Watch", 0), "retired": c.get("Retired", 0), "open_trades": len(s.get("open") or [])}


def _libf(book):
    d = _lib()
    st = list((d.get("strategies") or {}).values())
    cnt = {}
    for e in st:
        cnt[e.get("status")] = cnt.get(e.get("status"), 0) + 1
    pend = d.get("pending") or []
    return {"documented": len(st), "by_stage": cnt, "not_documented": len(pend), "built": d.get("at")}


def pf(sid_or_name: str):
    """Headline profit factor for a strategy = the Library's (after costs). None if the Library does not have it."""
    S = (_lib().get("strategies") or {})
    e = S.get(sid_or_name) or next((x for x in S.values() if x.get("name") == sid_or_name), None)
    try:
        return round(float((e or {}).get("kpi", {}).get("pf")), 2)
    except Exception:
        return None


def facts(force: bool = False) -> dict:
    if not force and _C.get("v") is not None and time.time() - _C["t"] < 30:
        return _C["v"]
    book = _book()
    v = {"ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "book": book, "lab": _labf(), "library": _libf(book)}
    _C.update(v=v, t=time.time())
    return v


def api(q=None) -> dict:
    return facts(force=bool(q and q.get("force")))


# ------------------------------------------------------------------ 2026-11-24 (Nikhil: "0-Funnel tab ... moving visualization starting from ideas")
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
_SKIP = ("Confirm", "Re-test", "Retest", "Strengthen")


def funnel(force: bool = False) -> dict:
    """Strategy funnel, one count per STRATEGY (not per setting): ideas -> backtested -> passed -> forward-testing -> book -> Qualified."""
    if not force and _C.get("fn") is not None and time.time() - _C.get("fn_t", 0) < 60:
        return _C["fn"]
    import csv
    try:
        rows = list(csv.DictReader(open(REG, encoding="utf-8", errors="ignore")))
    except Exception:
        rows = []
    ideas = [r for r in rows if not str(r.get("idea") or "").startswith(_SKIP)]
    vv = [str(r.get("verdict") or "").strip().upper() for r in ideas]
    tested = sum(1 for v in vv if v and not v.startswith("QUEUED"))
    passed = sum(1 for v in vv if v.startswith(("PASS", "PROVISIONAL")))
    scout = sum(1 for r in ideas if str(r.get("source") or "").lower().startswith("scout"))
    fwd = None
    try:
        W = sys.modules.get("winnercheck")
        if W is None:
            import importlib
            sys.path.insert(0, os.path.dirname(__file__))
            W = importlib.import_module("winnercheck")
        fwd = (W.check(( _j(LAB, {}) or {}).get("table") or []).get("counts") or {}).get("running")
    except Exception:
        fwd = None
    f = facts(); b = f.get("book") or {}
    trades = {"closed": 0, "open": 0}
    try:
        A = sys.modules.get("aidesk"); D = A.api() if A else {}
        dv = sys.modules.get("deskview"); start = dv.book_start() if dv else "2026-11-18 09:05"
        rules = set((b.get("tiers") or {}).keys())
        trades["closed"] = sum(1 for c in D.get("closed") or [] if c.get("rule") in rules and str(c.get("closed") or "") >= start)
        trades["open"] = sum(1 for o in D.get("open") or [] if o.get("rule") in rules)
    except Exception:
        pass
    stages = [
        {"key": "ideas", "label": "Ideas", "n": len(ideas), "tab": "scout", "note": f"all logged ideas ({scout} from the Scout)"},
        {"key": "tested", "label": "Backtested", "n": tested, "tab": "scout", "note": "full gauntlet run on history"},
        {"key": "passed", "label": "Passed Backtest", "n": passed, "tab": "lab", "note": "Pass or Provisional on its first test"},
        {"key": "forward", "label": "Forward-Testing", "n": fwd if fwd is not None else 0, "tab": "lab", "note": "winners paper-traded in Kairos Lab"},
        {"key": "book", "label": "In Kairos Book", "n": b.get("rules", 0), "tab": "aidesk", "note": f"{b.get('shortlist', 0)} Shortlist + {b.get('qualified', 0)} Qualified"},
        {"key": "qualified", "label": "Qualified", "n": b.get("qualified", 0), "tab": "lib", "note": "passed again on unseen data"},
    ]
    v = {"ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "stages": stages, "trades": trades,
         "failed": sum(1 for x in vv if x.startswith(("FAIL", "BROKEN", "WEAKENED")))}
    _C.update(fn=v, fn_t=time.time())
    return v


def api(q=None) -> dict:
    if q and q.get("funnel"):
        return funnel(force=bool(q.get("force")))
    return facts(force=bool(q and q.get("force")))
