"""BACKTEST COVERAGE (2026-11-29, Nikhil: "how do I verify every strategy which gets shortlisted is in backtesting page").

Every idea in the research registry (app/agents/registry.csv, one idea per ID - same grouping and status as the Ideas tab)
is put in ONE bucket:
  on_page        on the Backtest page (a scorecard result, or the Order Flow tracking list)
  gap            should be on the page but is not: the researcher judged it PASS / PROVISIONAL, or it is queued with frozen
                 rules, or its code returned no trades - a real leak (Leak Audit L18 once it is 2+ days old)
  hidden_fail    failed the researcher's own test and its trade file exists, but the rulebook keeps plain failures off the page
                 (market_scorecard.py: researcher Failed and no market with PF 1.5+ on 30+ trades)
  fail_no_file   failed the researcher's own test before trade files were saved - nothing to score
  waiting        cannot be backtested yet: waiting for data, rules not complete, or no research code for it yet
  not_strategy   duplicate of another idea, or not a trading idea
Ideas with no ID in the registry (old rows) cannot be matched and are only counted. Read only."""
from __future__ import annotations

import csv
import re
import importlib
import json
import os
import sys
import time
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.join(HERE, "agents", "registry.csv")
GAP_DAYS = 2
ALIAS = {"N500": "n5m"}
ALIAS_Q = {"r75:#17": "RS017", "ft:CombinedBinHAndCluc": "FT001"}   # 1 Dec: the Freqtrade queue item IS FT001 (same strategy, on the page)   # Lab setup -> its research ID when the name / setup does not say it        # registry id -> its Backtest page key (N500 point-in-time check = the n5m Kairos rule)
LABEL = {"on_page": "On the Backtest page", "gap": "Missing - should be on the page",
         "hidden_fail": "Failed in research - kept off the page by the rulebook (plain failure)",
         "fail_no_file": "Failed in research - no trade file was saved", "waiting": "Waiting - cannot be backtested yet",
         "not_strategy": "Duplicate / not a trading idea"}
_C: dict = globals().get("_C") or {}


def _iv():
    m = sys.modules.get("ideasview")
    if m is None:
        sys.path.insert(0, HERE) if HERE not in sys.path else None
        m = importlib.import_module("ideasview")
    return m


def on_page_now(mb: str) -> set:
    """Backtest page keys straight from the scorecard file (+ Order Flow tracking ids) - for callers outside scoreview."""
    p = os.path.join(mb, "experiments", "market_scorecard", "scorecard.json")
    mt = os.path.getmtime(p) if os.path.exists(p) else None
    if _C.get("op_mt") != mt:
        keys = set()
        try:
            keys = set((json.load(open(p)).get("summary") or {}).keys())
        except Exception:
            pass
        try:
            bt = json.load(open(os.path.join(mb, "data", "idea_trades", "_bt_ideas.json")))
            keys |= {v for k, v in (bt.get("seq") or {}).items() if "ofp_" in k}
        except Exception:
            pass
        _C["op"], _C["op_mt"] = keys, mt
    return _C.get("op") or set()


def _files(mb: str) -> dict:
    """{ID: [trade files]} exactly as the Backtest builder finds them (market_scorecard.harvest), cached 15 min."""
    if time.time() - _C.get("h_t", 0) < 900 and "h" in _C:
        return _C["h"]
    try:
        sys.path.insert(0, os.path.join(mb, "tools")) if os.path.join(mb, "tools") not in sys.path else None
        M = sys.modules.get("market_scorecard") or importlib.import_module("market_scorecard")
        if getattr(M, "_BC_MT", None) != os.path.getmtime(M.__file__):
            M = importlib.reload(M); M._BC_MT = os.path.getmtime(M.__file__)
        _C["h"] = {k: [f for f, *_ in v] for k, v in M.harvest({}).items()}
        _C["M"] = M
    except Exception as e:
        _C["h"] = {}; _C["h_err"] = f"{type(e).__name__}: {e}"[:160]
    _C["h_t"] = time.time()
    return _C["h"]


def _diagnose(mb: str, k: str, files: dict) -> tuple:
    """why an idea is not on the page, and what happens next -> (code, plain text)"""
    cf = os.path.join(mb, "experiments", "market_scorecard", "_ideas", k + ".json")
    sc = os.path.join(mb, "experiments", "market_scorecard", "scorecard.json")
    di = os.path.join(mb, "data", "idea_trades", k + ".json")
    if os.path.exists(di):
        try:
            d = json.load(open(di)); tr = (d.get("trades") if isinstance(d, dict) else d) or []
        except Exception:
            return "unreadable", "its backtest file data/idea_trades/%s.json cannot be read - fix the file" % k
        if not tr:
            return "no_trades", "its backtest file has 0 trades - the backtest ran but took no trade (rules or data to check)"
        per = {}
        for x in tr:
            per[x.get("market")] = per.get(x.get("market"), 0) + 1
        if max(per.values()) < 5:
            return "too_few", f"only {len(tr)} backtest trades (most on one market: {max(per.values())}; 5 needed) - needs a longer history or more markets"
        if os.path.exists(sc) and os.path.getmtime(di) > os.path.getmtime(sc):
            return "pending", "trades saved - appears after the next Backtest rebuild (runs within minutes while the app is open)"
        return "not_read", "trades saved but the Backtest builder did not read them - check the file format"
    fs = files.get(k) or []
    if fs:
        if os.path.exists(cf):
            try:
                if json.load(open(cf)).get("skip"):
                    return "plain_fail", "its research trades failed (no market PF 1.5+) - kept off the page as a plain failure"
            except Exception:
                pass
        M = _C.get("M")
        if M is not None and all(M.read_any(f) is None for f in fs[:6]):
            return "money_format", f"{len(fs)} trade file(s) found but they hold rupee option P&L, not % returns - needs a % basis (margin) to be scored"
        if os.path.exists(sc) and max(os.path.getmtime(f) for f in fs) > os.path.getmtime(sc):
            return "pending", f"{len(fs)} trade file(s) found - appears after the next Backtest rebuild"
        return "pending", f"{len(fs)} trade file(s) found - being scored (the builder works in chunks)"
    return "no_file", "no trades saved anywhere yet - the backtest still has to be run (in the Researcher's hand-off list)"


def coverage(mb: str, on_page: set) -> dict:
    IV = _iv()
    rows = list(csv.DictReader(open(REG, encoding="utf-8")))
    G: dict = {}
    for i, r in enumerate(rows):
        G.setdefault(IV._key(r.get("idea"), i), []).append(r)
    cache = os.path.join(mb, "experiments", "market_scorecard", "_ideas")
    today = date.today()
    files = _files(mb)
    out = {k: [] for k in LABEL}
    no_id = 0
    for k, g in G.items():
        if k.startswith("row"):
            no_id += 1
            continue
        first, last = g[0], g[-1]
        if re.fullmatch(r"S\d{6}", k):                 # "...:S261123-5_MAIN_s..." -> the Ideas tab id stops at S261123
            m = re.search(k + r"-(\d{1,3})", first.get("idea") or "")
            if m and (k + "-" + m.group(1)) in on_page:
                k2 = k + "-" + m.group(1)
                out["on_page"].append({"key": k, "name": (first.get("idea") or "")[:90], "date": (first.get("date") or "")[:10],
                                       "status": "", "why": f"same idea as {k2}", "verdict": ""})
                continue
        name = (first.get("idea") or "")[:90]
        d0 = (first.get("date") or "")[:10]
        st, why = IV._status(last.get("verdict"), last.get("spec_frozen"), last.get("notes"))
        item = {"key": k, "name": name, "date": d0, "status": st, "why": why, "verdict": (last.get("verdict") or "")[:60]}
        if k in on_page or ALIAS.get(k) in on_page or (k == "B30" and any(re.fullmatch(r"S\d{2}", x or "") for x in on_page)):
            b = "on_page"
        elif why.startswith(("duplicate", "not a trading idea")):
            b = "not_strategy"
        elif st == "Failed":
            cf = os.path.join(cache, k + ".json")
            skip = False
            if os.path.exists(cf):
                try:
                    skip = bool(json.load(open(cf)).get("skip"))
                except Exception:
                    pass
            b = "hidden_fail" if skip else "fail_no_file"
        elif any(w in why for w in ("waiting for data", "more data", "rules not complete", "needs tick", "no full-history backtest code",
                                    "record only")) or why == "data":
            b = "waiting"
        else:
            b = "gap"                                   # PASS / PROVISIONAL waiting, queued with frozen rules, code gave no trades
        if b == "gap":
            try:
                item["age_days"] = (today - date.fromisoformat(d0)).days
            except Exception:
                item["age_days"] = None
            item["code"], item["diagnosis"] = _diagnose(mb, k, files)
        out[b].append(item)
    # Kairos Lab setups that have no backtest yet (data/idea_trades/_backtest_queue.json) are shortlisted too
    try:
        q = json.load(open(os.path.join(mb, "data", "idea_trades", "_backtest_queue.json"))).get("items") or []
    except Exception:
        q = []
    seen = {x["key"] for v in out.values() for x in v}
    try:
        seq = (json.load(open(os.path.join(mb, "data", "idea_trades", "_bt_ideas.json"))).get("seq") or {})
    except Exception:
        seq = {}
    IDRE = re.compile(r"\b([A-Z]{1,3}\d{2,6}(?:-\d{1,3})?)")
    known = set(on_page) | seen | set(files)

    def cands(x):
        """29 Nov: a Lab setup is often backtested under another ID - order-flow combos as DR..., legs as LG..., researcher
        setups as the research ID (X648GC -> X648, CX246XLF -> CX246, S261124-9BTC -> S261124-9) or the ID in its name."""
        c = []
        k = str(x.get("key") or "")
        if k in seq: c.append(seq[k])
        for s_ in x.get("setups") or []:
            b_ = str(s_).split(" (")[0]
            if b_ in seq: c.append(seq[b_])
            base = b_.split("@")[0]
            for kk in sorted((y for y in known if y and base.startswith(y) and len(y) >= 3 and re.fullmatch(r"[A-Z]{0,4}", base[len(y):] or "")), key=len, reverse=True)[:1]:
                c.append(kk)
        c += IDRE.findall(str(x.get("name") or ""))
        c += [ALIAS_Q[k]] if k in ALIAS_Q else []
        return list(dict.fromkeys(i for i in c if i and i != k))
    for x in q:
        k = str(x.get("key") or "")
        if not k or k in seen:
            continue
        seen.add(k)
        cc = cands(x)
        hit = next((i for i in cc if i in on_page), None)
        if hit:
            out["on_page"].append({"key": k, "name": (x.get("name") or k)[:90], "date": "", "status": "", "why": f"backtested as {hit}", "verdict": ""}); continue
        twin = next((i for i in cc if i in seen and i != k), None)
        if twin:
            continue                                    # counted once, under its own registry ID (twin)
        item = {"key": k, "name": (x.get("name") or k)[:90], "date": (x.get("since") or "2026-11-24")[:10], "status": "Waiting",
                "why": "Kairos Lab setup with no backtest (backtest queue)", "verdict": "", "source": "backtest queue"}
        if k in on_page:
            out["on_page"].append(item); continue
        item["age_days"] = (today - date.fromisoformat(item["date"])).days
        tgt = next((i for i in cc if i in files or os.path.exists(os.path.join(mb, "data", "idea_trades", i + ".json"))), k)
        item["code"], item["diagnosis"] = _diagnose(mb, tgt, files)
        if tgt != k:
            item["diagnosis"] = f"(as {tgt}) " + item["diagnosis"]
        out["gap"].append(item)
    for b in out:
        out[b].sort(key=lambda x: x.get("date") or "", reverse=True)
    n = sum(len(v) for v in out.values())
    return {"at": time.strftime("%Y-%m-%d %H:%M"), "ideas_with_id": n, "ideas_without_id": no_id,
            "counts": {b: len(v) for b, v in out.items()}, "labels": LABEL, "gap_days": GAP_DAYS, "files_err": _C.get("h_err"),
            "groups": {b: v if b != "on_page" else [] for b, v in out.items()}}   # on_page list = the page itself


def gaps(mb: str, on_page: set) -> list:
    """Leak Audit L18: gap ideas older than GAP_DAYS."""
    c = coverage(mb, on_page)
    return [x for x in c["groups"]["gap"] if (x.get("age_days") or 0) >= GAP_DAYS]
