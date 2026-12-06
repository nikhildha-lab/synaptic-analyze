"""KAIROS MAP (16 Nov 2026, Nikhil: "can we make our Kairos UI something like this ... create a new tab, don't touch the old version").

One read-only picture of the whole Kairos system: 8 departments around the Kairos core, the live activity feed, the agents that
are always on, and the few things that need Nikhil. It only READS files the other parts already write - it changes nothing,
places no order and starts no agent. Served by livedesk.handle_get("/api/livedesk/kmap"); cached 8 s. Paper only, not advice."""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DS = os.path.join(ROOT, "data_store")
IST = timezone(timedelta(hours=5, minutes=30))
_C = {"t": 0.0, "v": None}

F = {
    "aidesk": os.path.join(DS, "livedesk", "aidesk", "state.json"),
    "books": os.path.join(DS, "livedesk", "aidesk", "books.json"),
    "lab": os.path.join(DS, "livedesk", "fwdlab", "summary.json"),
    "lab_hand": os.path.join(DS, "livedesk", "fwdlab", "for_researcher.json"),
    "lib": os.path.join(DS, "strategy_library", "library.json"),
    "regime": os.path.join(DS, "livedesk", "regimeboard", "latest.json"),
    "ofs": os.path.join(DS, "research", "ofstudy", "latest.json"),
    "health": os.path.join(DS, "reviews", "health", "latest.json"),
    "rlog": os.path.join(ROOT, "docs", "kairos", "researcher-log.md"),
    "registry": os.path.join(ROOT, "app", "agents", "registry.csv"),
    "scout": os.path.join(ROOT, "docs", "kairos", "scout"),
    "pm": os.path.join(ROOT, "docs", "kairos", "postmortem"),
}
REG_KEYS = [("BTC", "crypto|BTC"), ("ETH", "crypto|ETH"), ("SOL", "crypto|SOL"), ("Gold", "metals|Gold"), ("Silver", "metals|Silver"),
            ("Crude", "global|Crude (WTI)"), ("Nifty", "Nifty 50"), ("Bank Nifty", "Bank Nifty")]


def _j(k):
    try:
        return json.load(open(F[k]))
    except Exception:
        return None


def _age_min(path):
    try:
        return (time.time() - os.path.getmtime(path)) / 60
    except Exception:
        return None


def _now():
    return datetime.now(IST)


def _light(age, every):
    """green = on time, amber = late, red = stopped (age and every in minutes)."""
    if age is None:
        return "red"
    # 2026-11-23 (polish fix 3): on time = within one schedule + 10 min (was 2x - a daily job 45 h late still showed green)
    return "green" if age <= max(every * 1.5, every + 10) else "amber" if age <= every * 3 else "red"


def _ago(m):
    if m is None:
        return "never"
    m = int(m)
    return f"{m} min ago" if m < 90 else f"{m // 60} h ago" if m < 48 * 60 else f"{m // 1440} days ago"


# ------------------------------------------------------------------ departments
def _scout():
    files = sorted([f for f in os.listdir(F["scout"]) if f.endswith(".md") and not f.startswith("_")]) if os.path.isdir(F["scout"]) else []   # 21 Nov: skip _run_status.md
    ideas, titles, day = 0, [], None
    if files:
        day = files[-1][:-3]
        txt = open(os.path.join(F["scout"], files[-1]), errors="ignore").read()
        heads = re.findall(r"^#{2,3}\s+(.+)$", txt, re.M)
        titles = [h.strip()[:70] for h in heads][:5]
        ideas = len(set(re.findall(r"\bS\d{6}-\d+\b", txt))) or len(heads)
    age = _age_min(os.path.join(F["scout"], files[-1])) if files else None
    return {"title": "Scout", "sub": "finds new ideas daily (web, GitHub, TradingView)", "tab": "research",
            "kpis": [("Idea Files", len(files)), ("Latest Day", day or "none yet"), ("Ideas That Day", ideas)],
            "list": titles or ["No idea cards filed yet - the Scout runs daily at 05:43 IST"], "age": age, "light": _light(age, 1440)}


def _rlog_rows():
    rows = []
    try:
        for ln in open(F["rlog"], errors="ignore"):
            if re.match(r"^\| 20\d\d-\d\d-\d\d \d\d:\d\d \|", ln):
                p = [x.strip() for x in ln.strip().strip("|").split("|")]
                if len(p) >= 6:
                    rows.append({"t": p[0], "item": p[1], "settings": p[2], "verdict": p[3], "pf": p[4], "count": p[5]})
    except Exception:
        pass
    return rows


def _researcher():
    rows = _rlog_rows()
    today = _now().strftime("%Y-%m-%d")
    td = [r for r in rows if r["t"].startswith(today)]
    v = {"PASS": 0, "PROVISIONAL": 0, "FAIL": 0}
    for r in td:
        for k in v:
            m = re.search(r"(\d+)\s*" + k, r["verdict"])
            if m:
                v[k] += int(m.group(1))
    queue = 0
    try:
        for r in csv.DictReader(open(F["registry"], newline="", errors="ignore")):
            if str(r.get("verdict", "")).startswith("QUEUED"):
                queue += 1
    except Exception:
        pass
    last = rows[-1] if rows else {}
    age = _age_min(F["rlog"])
    items = []
    for r in reversed(td[-4:]):
        txt = re.sub(r"\s+", " ", r["item"])
        m = re.search(r"(?:All FAIL|FAIL|PASS|PROVISIONAL)[^:]*:\s*(.+)", txt)
        items.append(f"{r['t'][11:]} · {r['verdict']} · " + (m.group(1) if m else txt)[:90])
    return {"title": "Researcher", "sub": "tests every idea hourly - the full gauntlet", "tab": "research",
            "kpis": [("Runs Today", len(td)), ("Pass / Prov / Fail", f"{v['PASS']} / {v['PROVISIONAL']} / {v['FAIL']}"),
                     ("Queue", queue), ("Settings Tested", last.get("count", "-"))],
            "list": items or ["No run logged today yet"], "age": age, "light": _light(age, 60), "_rows": rows}


def _lab():
    s = _j("lab") or {}
    c = s.get("counts") or {}
    h = _j("lab_hand") or {}
    reg = _reg_verdicts()
    grads = [f"{str(g.get('name', g.get('sid')))[:48]} · forward PF {((g.get('metrics') or {}).get('pf'))} on {((g.get('metrics') or {}).get('n'))} · Researcher: {_grad_status(g, reg)}"
             for g in (h.get("graduates") or [])][:3]
    age = _age_min(F["lab"])
    return {"title": "Kairos Lab", "sub": "forward-tests every setup that did not fail its backtest, 24 hours", "tab": "lab",
            "kpis": [("Running", c.get("running", c.get("strategies", 0))), ("Forward", c.get("Forward", 0)), ("Graduate", c.get("Graduate", 0)),
                     ("Retired", c.get("Retired", 0))],   # 2026-11-21 (Nikhil): failed backtests archived, not shown
            "list": (["Graduates: " + x for x in grads] or ["No graduates right now"]) + [f"Open forward trades: {len(s.get('open') or [])}"],
            "age": age, "light": _light(age, 5), "_hand": h}


def _truth():
    """app/truth.py - one source of truth for numbers shown on several pages (2026-11-23)."""
    try:
        T = sys.modules.get("truth")
        if T is None:
            import importlib
            sys.path.insert(0, os.path.dirname(__file__))
            T = importlib.import_module("truth")
        return T.facts()
    except Exception:
        return {}


def _book_kpis():
    f = _truth(); b = f.get("book") or {}; l = f.get("lab") or {}
    return [("In Kairos Book", b.get("rules", 0)), ("Qualified", b.get("qualified", 0)), ("Shortlist", b.get("shortlist", 0)),
            ("Lab Graduates", l.get("graduated", 0))]


def _library():
    d = _j("lib") or {}
    st = list((d.get("strategies") or {}).values())
    q = [e for e in st if e.get("status") == "Qualified"]
    new = [e for e in st if e.get("new")]
    top = sorted(q, key=lambda e: -((e.get("kpi") or {}).get("pf") or 0))[:3]
    age = _age_min(F["lib"])
    return {"title": "Strategy Library", "sub": "every qualified strategy, with proof and PDF", "tab": "lib",
            "kpis": _book_kpis(),   # 2026-11-23 (polish fix 1): from app/truth.py - the live book and Lab, same numbers as the Kairos Book and Forward Test pages
            "list": [f"{e['name']} · PF {(e.get('kpi') or {}).get('pf', 0):.2f} · {(e.get('kpi') or {}).get('pos_years', '')} yrs +" for e in top]
                    or ["Library not built yet"], "age": age, "light": _light(age, 1440)}


def _desk(regime_rows):
    A = sys.modules.get("aidesk")
    api = None
    if A is not None:
        try:
            api = A.api()
        except Exception:
            api = None
    st = _j("aidesk") or {}
    opn = (api or st).get("open") or []
    closed = (api or st).get("closed") or []
    today = _now().strftime("%Y-%m-%d")
    ct = [t for t in closed if str(t.get("closed") or t.get("exit_t") or t.get("closed_at") or "").startswith(today)]
    pnl = {}
    for t in ct:
        cc = t.get("ccy") or "₹"
        pnl[cc] = pnl.get(cc, 0) + float(t.get("pnl") or 0)
    risk = (api or {}).get("risk") or {}
    btc = (regime_rows.get("crypto|BTC") or {})
    gate = "Trend longs blocked (BTC daily trend Down)" if btc.get("trend_state") == "Down" else "Open - BTC daily trend " + str(btc.get("trend_state") or "n/a")
    books = len((api or {}).get("rules") or [])
    age = _age_min(F["aidesk"])
    lst = [f"{t.get('market')} {t.get('side')} · {t.get('desk')} · {t.get('rule')}" for t in opn[:4]] or ["No open paper trades"]
    return {"title": "Kairos Desk", "sub": "the paper-trading agent (gate, limits, books)", "tab": "aidesk",
            "kpis": [("Open", len(opn)), ("Closed Today", len(ct)), ("P&L Today", " · ".join(f"{v:+,.0f} {k}" for k, v in pnl.items()) or "0"),
                     ("Books", books or "-")],
            "list": lst + [gate], "age": age, "light": _light(age, 1), "paused": st.get("paused") or {},
            "risk": {"used": risk.get("used"), "cap": risk.get("cap")}, "_alerts": st.get("alerts") or [], "_api": api}


# 2026-11-23 (polish fix 6): one regime vocabulary - the Regime Board's words (display only; Kairos's gate keeps its own)
TREND_W = {"Up": "Bullish", "Down": "Bearish", "Flat": "Sideways", "Sideways": "Sideways", "Range": "Sideways"}
VOL_W = {"Hot": "Very Volatile", "Busy": "Volatile", "Normal": "Normal", "Quiet": "Calm", "Calm": "Calm"}


def _regime(rows):
    out = []
    for nm, k in REG_KEYS:
        x = rows.get(k)
        if x:
            out.append({"market": nm, "trend": TREND_W.get(x.get("trend_state"), x.get("trend_state")), "vol": VOL_W.get(x.get("vol_state"), x.get("vol_state")),
                        "char": x.get("char"), "as_of": x.get("as_of")})
    age = _age_min(F["regime"])
    hot = sum(1 for r in out if r["char"] == "High Volatility")
    return {"title": "Regime Engine", "sub": "trend and volatility of every market, daily", "tab": "desk",
            "kpis": [("Markets", len(out)), ("High Volatility", hot), ("Bearish", sum(1 for r in out if r["trend"] == "Bearish"))],
            "regimes": out, "list": [], "age": age, "light": _light(age, 60)}


def _orderflow():
    d = _j("ofs") or {}
    c = d.get("counts") or {}
    crypto = None
    try:
        CL = sys.modules.get("crypto_live")
        crypto = CL.status() if CL else None
    except Exception:
        crypto = None
    run = bool(crypto and (crypto.get("running") if isinstance(crypto, dict) else False))
    age = _age_min(F["ofs"])
    return {"title": "Order Flow", "sub": "footprint, CVD and scenario study", "tab": "ofdesk",
            "kpis": [("Strong", c.get("Strong", 0)), ("Promising", c.get("Promising", 0)), ("No Edge", c.get("No Edge", 0))],
            "list": [f"Live engine: {'running' if run else 'not running'} (crypto, gold, silver, copper, crude, natgas)",
                     f"Scenario study last run {_ago(age)} · {d.get('n_tests', '-')} tests"],
            "age": age, "light": _light(age, 180)}


def _risk(desk):
    h = _j("health") or {}
    r = desk.get("risk") or {}
    used, cap = r.get("used"), r.get("cap")
    probs = h.get("problems")
    if isinstance(probs, str):
        probs = [probs]
    age = _age_min(F["health"])
    return {"title": "Risk & Health", "sub": "risk budget, day stops, data feeds", "tab": "aidesk",
            "kpis": [("Risk Used", f"{used:.1f}R / {cap:.0f}R" if isinstance(used, (int, float)) and cap else "-"),
                     ("Health", h.get("status") or "-"), ("Paused Desks", len(desk.get("paused") or {}))],
            "list": [str(p)[:110] for p in (probs or [])][:3] or ["No problems reported"], "age": age, "light": _light(age, 1440)}


def _line_age(prefix):
    """minutes since the last researcher-log line starting with prefix ("B " = Researcher B, "PM " = Post-Mortem)."""
    last = None
    try:
        for ln in open(F["rlog"], errors="ignore"):
            m = re.match(re.escape(prefix) + r"(20\d\d-\d\d-\d\d \d\d:\d\d)", ln)
            if m:
                last = m.group(1)
    except Exception:
        pass
    if not last:
        return None
    return (_now() - datetime.strptime(last, "%Y-%m-%d %H:%M").replace(tzinfo=IST)).total_seconds() / 60


def _postmortem():
    """2026-11-21 (Nikhil: "improve Kairos with the six-stage loop"): the Kairos Post-Mortem agent (daily 21:17) -
    why live strategies win or lose. Reads docs/kairos/postmortem/ (day files, fixes.md, _index.json) - read only."""
    d = F["pm"]
    days = sorted(f for f in os.listdir(d) if re.match(r"\d{4}-\d\d-\d\d\.md$", f)) if os.path.isdir(d) else []
    reviews = []
    if days:
        txt = open(os.path.join(d, days[-1]), errors="ignore").read()
        for sec in re.split(r"(?m)^## ", txt)[1:]:
            head = sec.splitlines()[0].strip()
            m = re.search(r"TOP CAUSE\W*([A-Z][A-Z ]{3,20})", sec)
            reviews.append({"name": head[:80], "cause": (m.group(1).strip() if m else "-")})
    fixes = 0
    fp = os.path.join(d, "fixes.md")
    if os.path.exists(fp):
        ft = open(fp, errors="ignore").read()
        fixes = len(re.findall(r"(?m)^\s*[-*] \[ \]", ft)) or len(re.findall(r"(?m)^#{2,3} ", ft))
    try:
        idx = json.load(open(os.path.join(d, "_index.json")))
    except Exception:
        idx = {}
    age = _line_age("PM ")
    causes = {}
    for v in idx.values():
        c = (v or {}).get("cause") if isinstance(v, dict) else None
        if c:
            causes[c] = causes.get(c, 0) + 1
    return {"title": "Post-Mortem", "sub": "why live strategies win or lose - daily 21:17", "tab": "lab",
            "kpis": [("Last Report", days[-1][:-3] if days else "none yet"), ("Reviewed That Day", len(reviews)),
                     ("Strategies Reviewed", len(idx)), ("Fixes For You", fixes)],
            "reviews": reviews[:6], "causes": causes,
            "list": [f"{r['name']} · {r['cause']}" for r in reviews[:6]] or ["No post-mortem yet - first run tonight at 21:17 IST"],
            "age": age, "light": _light(age, 1440) if days or age is not None else "amber"}


# ------------------------------------------------------------------ bottom strip
def _activity(desk, res, lab, lib):
    ev = []
    for a in (desk.get("_alerts") or [])[-14:]:
        k = a.get("kind") or ""
        dept = "desk"
        ev.append({"t": str(a.get("t") or "")[:16], "dept": dept, "kind": k, "text": a.get("text", "")[:120]})
    for r in (res.get("_rows") or [])[-6:]:
        txt = re.sub(r"\s+", " ", r["item"])
        m = re.search(r"(?:All FAIL|FAIL|PASS|PROVISIONAL)[^:]*:\s*(.+)", txt)
        ev.append({"t": r["t"], "dept": "researcher", "kind": "test", "text": f"Researcher: {r['verdict']} · " + (m.group(1) if m else txt)[:100]})
    d = _j("lib") or {}
    if d.get("at"):
        ev.append({"t": str(d["at"])[:16], "dept": "library", "kind": "build", "text": f"Library rebuilt · {len(d.get('strategies') or {})} strategies"})
    s = _j("lab") or {}
    if s.get("at"):
        ev.append({"t": str(s["at"])[:16], "dept": "lab", "kind": "tick", "text": f"Lab pass · {(s.get('counts') or {}).get('Forward', 0)} forward, {len(s.get('open') or [])} open trades"})
    ev.sort(key=lambda e: e["t"], reverse=True)
    for i, e in enumerate(ev):
        e["id"] = f"{e['t']}|{e['dept']}|{e['text'][:30]}"
    return ev[:18]


def _agents(depts):
    rows = []
    every = {"scout": ("Strategy Scout", "daily 05:43", 1440), "researcher": ("Strategy Researcher", "hourly :10", 60),
             "lab": ("Kairos Lab", "every 5 min", 5), "desk": ("Kairos (paper agent)", "every minute", 1),
             "library": ("Strategy Library", "daily 06:17", 1440), "regime": ("Regime Engine", "hourly", 60),
             "orderflow": ("Order-Flow Study", "every 3 h", 180), "risk": ("Health Check", "daily", 1440)}
    for k, (nm, sch, ev) in every.items():
        d = depts.get(k) or {}
        rows.append({"key": k, "name": nm, "schedule": sch, "last": _ago(d.get("age")), "light": d.get("light", "red")})
    rb = _line_age("B ")                                         # 2026-11-21: Researcher B (:40) and the Post-Mortem (21:17)
    rows.insert(2, {"key": "researcher_b", "name": "Strategy Researcher B", "schedule": "hourly :40", "last": _ago(rb), "light": _light(rb, 60)})
    pm = depts.get("postmortem") or {}
    rows.append({"key": "postmortem", "name": "Post-Mortem", "schedule": "daily 21:17", "last": _ago(pm.get("age")), "light": pm.get("light", "amber")})
    return rows


def _reg_verdicts():
    """registry rows -> (idea text, verdict), to see what the Researcher already decided."""
    out = []
    try:
        for r in csv.DictReader(open(F["registry"], newline="", errors="ignore")):
            out.append((str(r.get("idea", "")), str(r.get("verdict", ""))))
    except Exception:
        pass
    return out


def _grad_status(g, reg):
    keys = [k for k in (g.get("sid"), g.get("id")) if k]
    hits = [v for idea, v in reg if any(k in idea for k in keys)]
    done = [v for v in hits if not v.startswith("QUEUED")]
    if done:
        v = done[-1]
        return "RE-TEST FAILED (no edge on full history)" if v.upper().startswith("BROKEN") else v   # 2026-11-23: say what BROKEN means
    return "QUEUED" if hits else "NOT QUEUED"


def _needs(desk, lab, lib, risk, depts):
    out = []
    reg = _reg_verdicts()
    for g in ((lab.get("_hand") or {}).get("graduates") or [])[:3]:
        stt = _grad_status(g, reg)
        nm = str(g.get("name") or g.get("sid"))[:60]
        if stt in ("QUEUED", "NOT QUEUED"):
            out.append({"level": "info", "text": f"Lab graduate waiting for the Researcher ({stt.lower()}): {nm}", "tab": "lab"})
    for d, why in (desk.get("paused") or {}).items():
        out.append({"level": "warn", "text": f"{d} is paused: {str(why)[:80]}", "tab": "aidesk"})
    st = _j("aidesk") or {}
    if st.get("stale_alert"):
        out.append({"level": "bad", "text": "Kairos trade log is stale - no new trades until it refreshes", "tab": "aidesk"})
    for k, d in depts.items():
        if d.get("light") == "red":
            out.append({"level": "bad", "text": f"{d['title']} has not updated ({_ago(d.get('age'))})", "tab": d.get("tab")})
    for p in (lib.get("_pending") or []):
        out.append({"level": "info", "text": f"Library: waiting to document {p}", "tab": "lib"})
    return out[:8]


def build():
    if _C["v"] is not None and time.time() - _C["t"] < 8:
        return _C["v"]
    reg = (_j("regime") or {}).get("rows") or {}
    depts = {}
    for k, fn in (("scout", _scout), ("researcher", _researcher), ("lab", _lab), ("library", _library)):
        try:
            depts[k] = fn()
        except Exception as e:
            depts[k] = {"title": k.title(), "error": f"{type(e).__name__}: {e}"[:160], "light": "red", "kpis": [], "list": []}
    try:
        depts["desk"] = _desk(reg)
    except Exception as e:
        depts["desk"] = {"title": "Kairos Desk", "error": str(e)[:160], "light": "red", "kpis": [], "list": []}
    depts["regime"] = _regime(reg)
    depts["orderflow"] = _orderflow()
    depts["risk"] = _risk(depts["desk"])
    try:
        pmd = _postmortem()
    except Exception as e:
        pmd = {"title": "Post-Mortem", "error": f"{type(e).__name__}: {e}"[:160], "light": "red", "kpis": [], "list": []}
    act = _activity(depts["desk"], depts["researcher"], depts["lab"], depts["library"])
    agents = _agents({**depts, "postmortem": pmd})
    needs = _needs(depts["desk"], depts["lab"], depts["library"], depts["risk"], depts)
    _have = " ".join(str(n.get("text", "")) for n in needs)
    for a in agents:                                          # 2026-11-23 (polish fix 3): every late agent is listed, not only Risk & Health
        if a.get("light") != "green" and a.get("name", "") not in _have and not (a.get("key") == "risk" and "Risk & Health" in _have):
            needs.append({"level": "warn" if a.get("light") == "amber" else "bad", "text": f"{a['name']} is late - last ran {a.get('last')} ({a.get('schedule')})", "tab": "kmap"})
    if isinstance(pmd.get("age"), float):
        pmd["age"] = round(pmd["age"], 1)
    pmd["ago"] = _ago(pmd.get("age"))
    for d in depts.values():
        for k in [k for k in d if k.startswith("_")]:
            d.pop(k, None)
        if isinstance(d.get("age"), float):
            d["age"] = round(d["age"], 1)
        d["ago"] = _ago(d.get("age"))
    flow = [["scout", "researcher"], ["researcher", "lab"], ["lab", "library"], ["library", "desk"], ["regime", "desk"], ["orderflow", "desk"], ["risk", "desk"]]
    v = {"ok": True, "at": _now().strftime("%Y-%m-%d %H:%M:%S IST"), "departments": depts, "order": ["scout", "researcher", "lab", "library",
         "desk", "regime", "orderflow", "risk"], "flow": flow, "activity": act, "agents": agents, "needs": needs, "postmortem": pmd,
         "core": {"name": "KAIROS", "line": "paper only · research, not advice",
                  "counts": {"agents": sum(1 for a in agents if a["light"] == "green"), "total": len(agents)}}}
    _C.update(t=time.time(), v=v)
    return v


# ------------------------------------------------------------------ v2 rich fields for the polished map (16 Nov 2026 23:40)
def _num(x):
    try:
        return float(re.sub(r"[^0-9.\-]", "", str(x)))
    except Exception:
        return None


def _rich(v):
    D = v["departments"]
    today = _now().strftime("%Y-%m-%d")
    # researcher: today's runs (settings and verdict mix) + the latest tests by id
    rows = [r for r in _rlog_rows() if r["t"].startswith(today)]
    runs, tests = [], []
    for r in rows:
        vv = {k: 0 for k in ("PASS", "PROVISIONAL", "FAIL")}
        for k in vv:
            m = re.search(r"(\d+)\s*" + k, r["verdict"])
            if m:
                vv[k] = int(m.group(1))
        runs.append({"t": r["t"][11:16], "settings": int(_num(r["settings"]) or 0), **{k.lower(): n for k, n in vv.items()}})
        for m in re.finditer(r"\b(X\d+[A-Z]?|C\d+|Q\d+|U\d+)\s+([A-Z][^();]{4,70}?)\s*\(", r["item"]):
            tests.append({"t": r["t"][11:16], "id": m.group(1), "name": m.group(2).strip(), "verdict": "FAIL" if vv["FAIL"] and not (vv["PASS"] or vv["PROVISIONAL"]) else r["verdict"]})
    D["researcher"]["runs"] = runs[-24:]
    D["researcher"]["tests"] = list(reversed(tests))[:6]
    # lab: every count + source mix
    lab = _j("lab") or {}
    c = lab.get("counts") or {}
    D["lab"]["counts"] = c
    D["lab"]["sources"] = [[k, c.get(k, 0)] for k in ("lab", "tradingview", "backtester", "dashboard", "book30", "freqtrade") if c.get(k)]
    D["lab"]["open_n"] = len(lab.get("open") or [])
    # library: every strategy
    lib = _j("lib") or {}
    D["library"]["items"] = sorted([{"name": e.get("name"), "status": e.get("status"), "pf": (e.get("kpi") or {}).get("pf"), "win": (e.get("kpi") or {}).get("win"),
                                     "pos": (e.get("kpi") or {}).get("pos_years"), "asset": e.get("asset"), "tf": e.get("timeframe"), "new": e.get("new")}
                                    for e in (lib.get("strategies") or {}).values()], key=lambda x: (x["status"] != "Qualified", x["status"] != "Lab Graduate", -(x["pf"] or 0)))
    # desk: open / closed today with P&L, funnel, risk
    st = _j("aidesk") or {}
    D["desk"]["open_list"] = [{"market": t.get("market"), "side": t.get("side"), "desk": t.get("desk"), "rule": t.get("rule"),
                               "pnl": t.get("pnl_open"), "ccy": t.get("ccy") or "₹"} for t in (st.get("open") or [])][:5]
    D["desk"]["closed_list"] = [{"market": t.get("market"), "side": t.get("side"), "rule": t.get("rule"), "pnl": t.get("pnl"), "r": t.get("r"),
                                 "ccy": t.get("ccy") or "₹", "t": str(t.get("closed") or "")[11:16]}
                                for t in (st.get("closed") or []) if str(t.get("closed") or "").startswith(today)][-5:]
    D["desk"]["funnel"] = (st.get("funnel") or {}).get(today) or {}
    # regime: add day change and volatility percentile
    rows_r = (_j("regime") or {}).get("rows") or {}
    for r in D["regime"].get("regimes") or []:
        x = rows_r.get(dict(REG_KEYS).get(r["market"], ""), {}) or {}
        r["chg"] = x.get("chg_1d"); r["vp"] = x.get("vol_pct"); r["px"] = x.get("px")
    # order flow: every count
    ofs = _j("ofs") or {}
    D["orderflow"]["counts"] = ofs.get("counts") or {}
    # header strip
    v["stats"] = [["Departments", len(D)], ["Agents", len(v["agents"])], ["Forward-Testing", (_truth().get("lab") or {}).get("running", 0)],
                  ["Settings Tested", (D["researcher"].get("kpis") or [[0, 0]] * 4)[3][1]], ["In Kairos Book", (_truth().get("book") or {}).get("rules", 0)]]   # 2026-11-23: the live book, not the Library's documented count
    return v


_build_v1 = build


def build():
    if _C.get("v2") is not None and time.time() - _C.get("t2", 0) < 8:
        return _C["v2"]
    _C["v"] = None
    v = _build_v1()
    try:
        v = _rich(v)
    except Exception as e:
        v["rich_error"] = f"{type(e).__name__}: {e}"[:200]
    try:
        v = _polish(v)                                        # 2026-11-23 (polish fix 7): Command home numbers + clean feed
    except Exception as e:
        v["polish_error"] = f"{type(e).__name__}: {e}"[:200]
    _C["v2"], _C["t2"] = v, time.time()
    return v


def _label_of(rule):
    try:
        dv = sys.modules.get("deskview")
        if dv is None:
            import importlib
            sys.path.insert(0, os.path.dirname(__file__))
            dv = importlib.import_module("deskview")
        return (dv._book_meta().get(rule) or {}).get("label") or getattr(dv, "LABEL", {}).get(rule) or rule
    except Exception:
        return rule


def _polish(v):
    D = v.get("departments") or {}
    dk = dict((D.get("desk") or {}).get("kpis") or [])
    rk = dict((D.get("risk") or {}).get("kpis") or [])
    fn = (D.get("desk") or {}).get("funnel") or {}
    ag = v.get("agents") or []
    on = sum(1 for a in ag if a.get("light") == "green")
    pnl = str(dk.get("P&L Today", "0")).strip()
    m = re.match(r"^([+-]?)([\d.,]+)\s*([$₹])$", pnl)
    if m:
        pnl = ("−" if m.group(1) == "-" else "+" if float(m.group(2).replace(",", "") or 0) else "") + m.group(3) + m.group(2)
    v["stats"] = [["Kairos P&L Today", pnl], ["Open Risk", str(rk.get("Risk Used", "0R / 8R")).replace(" ", "")],
                  ["Signals Today", fn.get("seen", 0)], ["Agents On Time", f"{on} / {len(ag)}"],
                  ["In Kairos Book", (_truth().get("book") or {}).get("rules", 0)]]
    # activity: one line per repeated event (latest kept, count shown), rule IDs -> names, Researcher lines short
    out, seen = [], {}
    for e in v.get("activity") or []:
        txt = str(e.get("text") or "")
        if e.get("dept") == "researcher":
            mm = re.match(r"Researcher:\s*(.*?)\s*·", txt)
            if mm:
                txt = "Researcher tested: " + mm.group(1).replace("FAIL", "failed").replace("PASS", "passed").replace("PROVISIONAL", "provisional")
        txt = re.sub(r"\b(lab_x\d+\w*|lab_qph|s0\d|ras|emapb\w*|t55|n5m|s261123_\w+)\b", lambda z: _label_of(z.group(1)), txt)
        txt = re.sub(r"(-?\d+(?:\.\d+)?)\s*\$", lambda z: ("−$" + z.group(1)[1:]) if z.group(1).startswith("-") else "$" + z.group(1), txt)
        key = (e.get("dept"), re.sub(r"\d", "#", txt) if e.get("dept") in ("lab",) else txt)
        if key in seen:
            seen[key]["n"] = seen[key].get("n", 1) + 1
            continue
        e = dict(e, text=txt, n=1)
        seen[key] = e
        out.append(e)
    for e in out:
        if e.get("n", 1) > 1:
            e["text"] += f" (×{e['n']})"
    v["activity"] = out
    return v
