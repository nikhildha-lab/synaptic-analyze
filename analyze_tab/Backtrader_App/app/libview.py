"""STRATEGY LIBRARY VIEW API (2026-11-22, Nikhil: "deep review and revamp UI for Library").
The Library file (data_store/strategy_library/library.json, built by MASTER_BACKTESTER/tools/strategy_library/build.py) is ~2 MB:
the old tab downloaded all of it on every visit. This serves a small list (one card per strategy) and one strategy's detail on demand.
Read only. regimeboard_detail?group=_library  -> list;  &sym=detail&name=<id> -> one strategy."""
from __future__ import annotations

import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LIB = os.path.join(ROOT, "data_store", "strategy_library", "library.json")
_C: dict = globals().get("_C") or {"mt": None, "d": None, "v": None}
STAGES = [("Qualified", "Trading In Kairos", "Passed the full test and an out-of-sample check, and Kairos trades it on paper."),
          ("Qualified · Forward Test", "Qualified · Back In Forward Test", "Passed and confirmed, but not in the Kairos Book now: since 24 Nov a strategy joins the book only after it graduates from Forward Test."),
          ("Confirmed · Needs Live Rule", "Ready For A Live Rule", "Confirmed out of sample. Needs its live paper rule to forward-test; Kairos trades it only after it graduates."),
          ("Lab Graduate", "Kairos Lab Graduates", "Graduated in Kairos Lab forward testing; waiting for the Researcher's confirmation."),
          ("Shortlist", "Shortlist · Waiting For Confirmation", "Passed every check on its first test. Not traded until it is confirmed out of sample."),
          ("Kairos Lab · Not Yet Qualified", "Live Paper Rules · Not Yet Qualified", "Dashboard rules forward-tested in Kairos Lab, with study numbers only."),
          ("Retired", "Retired", "Removed from Kairos's book or broken on re-test. Kept as a record.")]


def _book():
    """rules Kairos trades now (books.json add minus remove)."""
    try:
        b = json.load(open(os.path.join(ROOT, "data_store", "livedesk", "aidesk", "books.json")))
        return set(b.get("add") or {}) - set(b.get("remove") or {})
    except Exception:
        return set()


def _load():
    mt = os.path.getmtime(LIB) if os.path.exists(LIB) else None
    if _C["d"] is None or _C["mt"] != mt:
        try:
            _C["d"] = json.load(open(LIB))
        except Exception as e:
            _C["d"] = {"strategies": {}, "error": f"{type(e).__name__}: {e}"}
        _C["mt"] = mt; _C["v"] = None
    return _C["d"]


TLOG = os.path.join(ROOT, "data_store", "livedesk", "trade_log.csv")


def _tlog():
    """Paper trades per live rule from the trade log (the Library file's own 'kairos' field is empty - 22 Nov)."""
    mt = os.path.getmtime(TLOG) if os.path.exists(TLOG) else None
    if _C.get("tmt") == mt and _C.get("t") is not None:
        return _C["t"]
    import csv
    out = {}
    try:
        for r in csv.DictReader(open(TLOG, encoding="utf-8")):
            o = out.setdefault(r.get("rule"), {"closed": 0, "open": 0, "wins": 0, "net": 0.0, "gw": 0.0, "gl": 0.0, "ccy": r.get("ccy") or "", "last": ""})
            if r.get("status") == "open":
                o["open"] += 1; continue
            if r.get("status") != "closed":
                continue
            try:
                p = float(r.get("pnl") or 0)
            except Exception:
                continue
            o["closed"] += 1; o["net"] += p; o["wins"] += p > 0
            o["gw" if p > 0 else "gl"] += abs(p)
            o["last"] = max(o["last"], r.get("closed_ist") or "")
    except Exception:
        pass
    _C["t"] = out; _C["tmt"] = mt
    return out


def _kairos(e):
    T = _tlog(); rs = [T[r] for r in (e.get("live_rules") or []) if r in T]
    if not rs:
        return {"closed": 0, "wins": 0, "net": None, "pf": None, "open": 0, "ccy": "", "last": "", "rules": e.get("live_rules") or []}
    gw, gl = sum(x["gw"] for x in rs), sum(x["gl"] for x in rs)
    return {"closed": sum(x["closed"] for x in rs), "wins": sum(x["wins"] for x in rs), "net": round(sum(x["net"] for x in rs), 2),
            "pf": round(gw / gl, 2) if gl else (99.0 if gw else None), "open": sum(x["open"] for x in rs), "ccy": rs[0]["ccy"],
            "last": max(x["last"] for x in rs), "rules": e.get("live_rules") or []}


def _num(x, d=2):
    try:
        return None if x is None else round(float(x), d)
    except Exception:
        return None


def _card(e):
    k, ch, ka = e.get("kpi") or {}, e.get("checks") or {}, _kairos(e)
    yr = [{"y": y.get("year"), "r": _num(y.get("port"), 1), "n": y.get("n")} for y in (e.get("yearly") or []) if y.get("year")]
    st = e.get("status")
    if st == "Qualified" and not (set(e.get("live_rules") or []) & _book()):
        st = "Qualified · Forward Test"           # 24 Nov (clean-up): the Library file says Qualified, but Kairos does not trade it now
    return {"id": e.get("id"), "name": e.get("name"), "status": st, "asset": e.get("asset"), "timeframe": e.get("timeframe"),
            "side": e.get("side"), "markets": e.get("live_markets") if e.get("live_markets") not in (None, "-") else e.get("markets"),
            "family": e.get("family"), "new": bool(e.get("new")), "added_at": e.get("added_at"), "lite": bool(e.get("lite")),
            "pf": _num(k.get("pf")), "n": k.get("n"), "win": _num(k.get("win"), 0), "ret": _num(k.get("ret_per_year"), 1),
            "dd": _num(k.get("max_dd"), 1), "sharpe": _num(k.get("sharpe")), "pos_years": k.get("pos_years"),
            "first": k.get("first"), "last": k.get("last"),
            "test_pf": _num(ch.get("pf_test")), "train_pf": _num(ch.get("pf_train")), "pf3x": _num(ch.get("pf_3x")),
            "best3": _num(ch.get("pf_best3_out")), "mk_pos": ch.get("markets_pos"),
            "yearly": yr[-12:], "kairos": ka, "live_since": e.get("live_since"),
            "next": (e.get("missing") or [None])[0], "confirm": e.get("confirm"), "verdict": (e.get("verdict") or "")[:400],
            "idea": (e.get("idea") or "")[:400], "pdf": bool(e.get("pdf"))}


def build():
    d = _load()
    bk = os.path.join(ROOT, "data_store", "livedesk", "aidesk", "books.json")
    key = (os.path.getmtime(TLOG) if os.path.exists(TLOG) else None, os.path.getmtime(bk) if os.path.exists(bk) else None, os.path.getmtime(__file__))
    if _C["v"] is not None and _C.get("v_tmt") == key:
        return _C["v"]
    _C["v_tmt"] = key
    S = d.get("strategies") or {}
    cards = [_card(e) for e in S.values()]
    cards.sort(key=lambda c: (-(c["pf"] or 0)))
    cnt = {}
    for c in cards:
        cnt[c["status"]] = cnt.get(c["status"], 0) + 1
    v = {"ok": True, "at": d.get("at"), "cards": cards, "counts": cnt,
         "stages": [{"status": s, "title": t, "desc": ds, "count": cnt.get(s, 0)} for s, t, ds in STAGES if cnt.get(s)],
         "pending": [{"id": p.get("id"), "sid": p.get("sid"), "why": (p.get("why") or "")[:200]} for p in d.get("pending") or []
                     if str(p.get("id") or "") in _book()],          # 24 Nov: only strategies in the Kairos Book need a write-up
         "errors": d.get("errors") or {}, "error": d.get("error")}
    _C["v"] = v
    return v


def detail(sid):
    e = (_load().get("strategies") or {}).get(sid)
    if not e:
        return {"ok": False, "error": "unknown strategy"}
    keep = ("id", "name", "status", "family", "asset", "markets", "live_markets", "timeframe", "side", "verdict", "idea", "rules", "proof",
            "strengths", "risks", "live_where", "live_since", "live_rules", "sources", "kpi", "checks", "by_market", "yearly", "kairos",
            "missing", "confirm", "n_trades", "added_at", "lite")
    out = {k: e.get(k) for k in keep}
    out["markets_detail"] = (e.get("markets_detail") or {}) if len(json.dumps(e.get("markets_detail") or {}, default=str)) < 150000 else {}
    return {"ok": True, "s": out}


def api(sym: str = "", name: str = "") -> dict:
    if sym == "detail" and name:
        return detail(name)
    return build()
