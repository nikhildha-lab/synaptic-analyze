"""2026-11-24 (Nikhil: "pause wherever it makes sense"): which Kairos Lab forward tests to PAUSE, from the Backtest tab's
market-by-market results (MASTER_BACKTESTER/experiments/market_scorecard/scorecard.json). Read by app/fwdgate.py.

Paused (kept as history, nothing deleted; shown as "Paused" with the reason):
  - a TradingView tuned variant  - the idea is its author's own settings; tuning is not the idea
  - a TradingView market that FAILED the Backtest rules for that idea
  - an idea whose Backtest result is FAILED, or that is not a trading idea (discarded)
Never paused: Kairos Book rules and their Lab copies, dashboard paper rules (waiting for a backtest - their live record is the
only evidence), and markets the Backtest has not tested.
"""
import json, os, re, time

HERE = os.path.dirname(os.path.abspath(__file__))
CANDS = [os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER"), os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER"))]
NAME = {"BTCUSDT": "BTC", "ETHUSDT": "ETH", "SOLUSDT": "SOL", "PAXGUSDT": "GOLD (PAXG)", "US_GOLD_COMEX": "GOLD", "US_ES": "S&P FUT",
        "US_NQ": "NASDAQ FUT", "NIFTY": "NIFTY", "BANKNIFTY": "BANKNIFTY"}
KAIROS_KEYS = {"S02", "S04", "S07", "X188", "X191", "X192", "X232", "X243", "S261123-1"}
KAIROS_LAB = re.compile(r"^(QPH|RG7|RAS|EPB|emapb|ras|t55|n5m|qph)", re.I)
_C = globals().get("_C") or {"mt": None}


def _mb():
    for c in CANDS:
        if os.path.exists(os.path.join(c, "experiments", "market_scorecard", "scorecard.json")):
            return c
    return None


def _load():
    mb = _mb()
    if not mb:
        return None
    files = [os.path.join(mb, "experiments", "market_scorecard", "scorecard.json"), os.path.join(mb, "data", "idea_trades", "_tv_ideas.json"),
             os.path.join(mb, "data", "idea_trades", "_bt_ideas.json"), os.path.join(mb, "tradingview", "tuner", "forward.json"), __file__]
    mt = tuple(os.path.getmtime(f) if os.path.exists(f) else 0 for f in files)
    if _C.get("mt") == mt:
        return _C
    sc = json.load(open(files[0]))
    tvx = (json.load(open(files[1])) if os.path.exists(files[1]) else {}).get("ideas") or {}
    btx = (json.load(open(files[2])) if os.path.exists(files[2]) else {}).get("ideas") or {}
    fw = {v["strategy"] for v in (json.load(open(files[3])) if os.path.exists(files[3]) else {}).get("variants", [])}
    rows = {(r["idea"], r["market"]): r.get("result") for r in sc.get("rows") or []}
    mrow = {(r["idea"], r["market"]): {k: r.get(k) for k in ("result", "pf_backtest", "pf_unseen", "win_pct", "trades", "cagr_pct", "max_dd_pct")} for r in sc.get("rows") or []}
    nm = {(r["idea"], r["market"]) for r in sc.get("rows") or [] if near_miss_row(r)}
    _C.update(mt=mt, S=sc.get("summary") or {}, rows=rows, mrow=mrow, nm=nm, tvx=tvx, tvmap={v["strategy"]: k for k, v in tvx.items()},
              btmap={**{sid: k for sid, k in ((json.load(open(files[2])) if os.path.exists(files[2]) else {}).get("seq") or {}).items() if str(k).startswith("DR")},
                     **{v.get("kairos_lab_sid"): k for k, v in btx.items() if v.get("kairos_lab_sid")}}, fw=fw, at=time.time())
    return _C


NM_LO, NM_MIN_N = 0.90, 50
# 24 Nov (Nikhil: "I think v3 is good enough"): Watch strategies Nikhil lets into Forward Test by hand. They keep their Watch badge
# and graduate only by the normal rule. Key = Backtest page id.
APPROVED = {"rule:emapbv3_4h": "Nikhil 24 Nov: EMA PB v3 4H is good enough - Gold PF 1.88, unseen 2.05, 3x costs 1.43; Watch only because it beats 92.6 % of random entries (95 % needed) on 121 trades. Live rule limited to BTC, ETH, SOL, BNB and Gold (Nikhil 24 Nov)"}


def near_miss_row(r):
    """2026-11-24 (Nikhil: "best option to loosen up" -> "yes"): NEAR MISS = a Watch market whose ONLY failed check is the unseen
    line, with unseen PF 0.90-1.00 on 50+ unseen trades. It keeps its Watch badge but may forward-test (Forward Test is a fresh
    unseen check); it graduates only by the normal rule."""
    ck = r.get("checks") or {}
    bad = [c for c, ok in ck.items() if not ok]
    return (r.get("result") == "Watch" and bad == ["Unseen data not broken"] and (r.get("n_unseen") or 0) >= NM_MIN_N
            and NM_LO <= (r.get("pf_unseen") or 0) < 1.0)


def _full(strat, fw):
    if strat in fw:
        return strat
    c = [s for s in fw if s.startswith(strat + "_")]
    return c[0] if len(c) == 1 else strat


def _core(s):
    """Kairos core strategies and their Lab copies: always kept in Forward Test (Nikhil 24 Nov: "we keep them for forward test")."""
    if s.startswith("book:") or s in set(_lab_inv()):
        return True
    if s.startswith("dash:"):                       # dashboard copies of Kairos core rules and of Kairos Book lab_ rules
        rid = s[5:].split(" (")[0]
        if rid.startswith("lab_") or rid in set(_lab_inv().values()):
            return True
    eid = s.split("@")[0]
    if KAIROS_LAB.match(eid):
        return True
    m = re.match(r"^(S\d{6}-\d+|[A-Z]{1,3}\d{2,6})", eid)
    return bool(m and m.group(1) in KAIROS_KEYS)


def reason(sid):
    """-> a pause reason, or None to keep running.
    24 Nov (Nikhil: "if the backtest is not passed.. move back to backtest and run backtest and clean up forward test.. keep only
    which are eligible"): Forward Test keeps only setups whose Backtest result is Passed or Watch (Kairos core excepted); the rest
    wait in Backtest and come back by themselves when a Passed / Watch result appears."""
    r = _reason0(sid)
    if r:
        return r
    s = str(sid)
    try:
        if _core(s):
            return None
        b = backtest_stats(s)
    except Exception:
        return None
    if not b:
        return "no Backtest tab badge yet - back to Backtest (queued); comes back when its badge is Passed"
    if b.get("result") not in ("Passed", "Watch"):
        return f"Backtest result {b.get('result')} ({b.get('key')}) - only Passed / Watch are forward-tested"
    return None


def _reason0(sid):
    """-> a pause reason, or None to keep running."""
    try:
        D = _load()
    except Exception:
        return None
    if not D:
        return None
    s = str(sid)
    if s.startswith(("dash:", "ft:", "book:")):
        # 24 Nov (Nikhil: "whoever is in forward test has passed backtesting"): a dashboard / Freqtrade rule whose backtest FAILED is
        # paused; Kairos core rules stay (Nikhil: "we keep them for forward test")
        if s.startswith("book:") or s in set(_lab_inv()):
            return None
        hit = idea_of(s)
        if hit and (D["S"].get(hit[0]) or {}).get("status") == "Failed":
            return f"the idea failed the Backtest rules ({hit[0]})"
        return None
    S = D["S"]
    if s.startswith("tv:"):
        p = s.split(":")
        if len(p) < 5:
            return None
        strat, mk, tf, var = p[1], p[2], p[3], p[4]
        full = _full(strat, D["fw"])
        psl = full.startswith("psl_")
        iid = D["tvmap"].get(full[4:] if psl else full)
        if not iid:
            return None
        if (D["tvx"].get(iid) or {}).get("discarded"):
            return "not a trading idea - " + D["tvx"][iid]["discarded"].replace("not a trading idea - ", "")
        if var == "tuned":
            return "tuned variant - the idea is tested at its author's own settings"
        res = D["rows"].get((iid, f"{NAME.get(mk, mk)} · {tf}" + (" +stop" if psl else "")))
        if res == "Failed":
            return f"this market failed the Backtest rules ({iid})"
        if (S.get(iid) or {}).get("status") == "Failed":
            return f"the idea failed the Backtest rules ({iid})"
        return None
    if s.startswith(("r75:", "cls:", "leg:")):
        iid = _btid(D, s)
        if iid and (S.get(iid) or {}).get("status") == "Failed":
            return f"the idea failed the Backtest rules ({iid})"
        return None
    eid = s.split("@")[0]
    if KAIROS_LAB.match(eid):
        return None
    m = re.match(r"^(?:CX|SX|C)?(\d{2,4})", eid)
    key = ("X" + m.group(1)) if m else None
    if not key:
        m = re.match(r"^(S\d{6}-\d+|[A-Z]{1,3}\d{2,6})", eid)
        key = m.group(1) if m else None
    if not key or key in KAIROS_KEYS:
        return None
    if (S.get(key) or {}).get("status") == "Failed":
        return f"the idea failed the Backtest rules ({key})"
    return None


# 2026-11-24 (Nikhil: "Forward Test should show the same stats columns as Backtest"): which Backtest idea (and market) a setup is
LAB_RULE = {"qph": "rule:lab_qph", "ras": "rule:ras", "t55": "rule:t55"}


def _lab_inv():
    """Kairos rule -> Forward Test sid map from deskview, read once (deskview is big - never import it per row)."""
    if "lab_inv" in _C:
        return _C["lab_inv"]
    import sys
    dv = sys.modules.get("deskview") or sys.modules.get("app.deskview")
    if dv is None:
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("_fp_deskview_ids", os.path.join(HERE, "deskview.py"))
            src = open(spec.origin, encoding="utf-8").read()
            m = re.search(r"^LAB_SID = (\{.*?\})", src, re.S | re.M)
            import ast
            lab = ast.literal_eval(m.group(1)) if m else {}
        except Exception:
            lab = {}
    else:
        lab = getattr(dv, "LAB_SID", {}) or {}
    _C["lab_inv"] = {v: k for k, v in lab.items()}
    return _C["lab_inv"]


def _kairos_key(s, S):
    inv = _lab_inv()
    r = inv.get(s) or inv.get(s.split("@")[0])
    if r:
        for k in ("rule:" + r, r.upper(), r, {"s261123_1_bnf": "S261123-1", "n5m": "N5M"}.get(r, "")):
            if k and k in S:
                return k
        return None
    m = KAIROS_LAB.match(s.split("@")[0])
    if m:
        k = LAB_RULE.get(m.group(1).lower())
        return k if k in S else None
    return None


def _btid(D, s):
    """29 Nov: a live rule appears once per currency in the Lab ("dash:ofp_trapped_15 ($)" and "... (₹)"); both map to the rule's one DR id."""
    x = str(s).split("@")[0]
    return D["btmap"].get(x) or D["btmap"].get(re.sub(r"\s*\((\$|₹|USDT)\)$", "", x))


def idea_of(sid):
    """-> (idea key, scorecard market name or None, market row or None) or None when the setup has no Backtest result."""
    try:
        D = _load()
    except Exception:
        return None
    if not D:
        return None
    s, S = str(sid), D["S"]
    if s.startswith(("dash:", "ft:", "book:")):
        k = _kairos_key(s, S) or _btid(D, s)   # 24 Nov: dashboard / freqtrade rules backtested as DR / FT ideas
        return (k, None, None) if k and k in S else None
    if s.startswith("tv:"):
        p = s.split(":")
        if len(p) < 5:
            return None
        full = _full(p[1], D["fw"]); psl = full.startswith("psl_")
        iid = D["tvmap"].get(full[4:] if psl else full)
        if not iid or iid not in S:
            return None
        mk = f"{NAME.get(p[2], p[2])} · {p[3]}" + (" +stop" if psl else "")
        return (iid, mk, D["mrow"].get((iid, mk)))
    if s.startswith(("r75:", "cls:", "leg:")):
        iid = _btid(D, s)
        return (iid, None, None) if iid and iid in S else None
    k = _kairos_key(s, S)
    if k:
        return (k, None, None)
    eid = s.split("@")[0]
    m = re.match(r"^(?:CX|SX|C)?(\d{2,4})", eid)
    key = ("X" + m.group(1)) if m else None
    if not key:
        m = re.match(r"^(S\d{6}-\d+|[A-Z]{1,3}\d{2,6})", eid)
        key = m.group(1) if m else None
    return (key, None, None) if key and key in S else None


def backtest_stats(sid):
    """The Backtest numbers to show beside a forward test: that market's row when there is one, else the idea's pooled numbers."""
    hit = idea_of(sid)
    if not hit:
        return None
    key, mk, row = hit
    D = _C; s = D["S"].get(key) or {}
    if row:
        return {"key": key, "market": mk, "result": row.get("result"), "idea_result": s.get("status"), "pf": row.get("pf_backtest"), "upf": row.get("pf_unseen"),
                "win": row.get("win_pct"), "trades": row.get("trades"), "yearly": row.get("cagr_pct"), "dd": row.get("max_dd_pct")}
    po = s.get("pooled") or {}
    return {"key": key, "market": None, "result": s.get("status"), "idea_result": s.get("status"), "pf": po.get("pf_backtest"), "upf": po.get("pf_unseen"),
            "win": po.get("win_pct"), "trades": po.get("trades"), "yearly": po.get("cagr_pct"), "dd": po.get("max_dd_pct")}


def _lab_markets(sid):
    """markets of a Kairos Lab row (summary.json, re-read when it changes) in Backtest names (market_scorecard.canon)."""
    p = os.path.join(HERE, "..", "data_store", "livedesk", "fwdlab", "summary.json")
    try:
        mt = os.path.getmtime(p)
        if _C.get("lab_mt") != mt:
            _C["lab_mk"] = {x.get("sid"): x.get("markets") or [] for x in (json.load(open(p)).get("table") or [])}
            _C["lab_mt"] = mt
        if "canon" not in _C:
            import sys
            mb = _mb()
            if mb and os.path.join(mb, "tools") not in sys.path:
                sys.path.insert(0, os.path.join(mb, "tools"))
            import market_scorecard as M
            _C["canon"] = lambda m: M.base(M.canon(m))
        return {_C["canon"](m) for m in _C["lab_mk"].get(str(sid), [])}
    except Exception:
        return set()


def _n500():
    """today's Nifty 500 symbols (MASTER_BACKTESTER/data/nse_nifty500/ind_nifty500list.csv), upper case; cached."""
    if "n500" not in _C:
        try:
            import csv as _csv
            _C["n500"] = {r["Symbol"].strip().upper() for r in _csv.DictReader(open(os.path.join(_mb(), "data", "nse_nifty500", "ind_nifty500list.csv")))}
        except Exception:
            _C["n500"] = set()
    return _C["n500"]


def forward_ok(sid):
    """2026-11-24 (Nikhil: "backtest shows 77 passed and forward test 279.. not aligned"): a setup is forward-tested only when its
    STRATEGY's Backtest badge is Passed (the badge on the Backtest page) and its market passed too: a one-market row by its own
    result, a Lab setup by its markets (at least one of them among the strategy's Passed markets)."""
    b = backtest_stats(sid)
    if not b:
        return False
    if b.get("key") in APPROVED:
        return True                                  # approved by Nikhil (APPROVED above)
    if b.get("market") and (b["key"], b["market"]) in (_C.get("nm") or set()):
        return True                                  # near miss: this market's only weak check is the unseen line (0.90-1.00, 50+ trades)
    nmk = {m.split(" · ")[0].replace(" +stop", "").upper() for (k_, m) in (_C.get("nm") or set()) if k_ == b["key"]}
    if not b.get("market") and nmk and (_lab_markets(sid) & nmk):
        return True
    if not (b.get("idea_result") == "Passed" and b.get("result") == "Passed"):
        return False
    if b.get("market"):
        return True
    mk = _lab_markets(sid)
    if not mk:
        return True
    passed = {m.split(" · ")[0].replace(" +stop", "").upper() for m in ((_C["S"].get(b["key"]) or {}).get("passed") or [])}
    mk = {m.upper() for m in mk}
    if any(m.startswith(("BOOK_", "N500")) for m in mk) and any(("STOCK" in p or "BASKET" in p or "NIFTY 500" in p) for p in passed):
        return True                                  # stock baskets: the Lab names the book, the Backtest names the basket
    if any(("STOCK" in p or "BASKET" in p or "NIFTY 500" in p) for p in passed) and mk and mk <= _n500():
        return True                                  # 2 Dec (leak L5): per-stock setups on NSE stocks (KS01-KS10 on the 25 Lab stocks) = the basket
    return bool(mk & passed)


def approved(sid):
    b = backtest_stats(sid)
    return APPROVED.get((b or {}).get("key"))


def near_miss(sid):
    """True when this setup runs in Forward Test only as a near miss (not on a Passed market of a Passed strategy)."""
    b = backtest_stats(sid)
    if not b:
        return False
    if b.get("market"):
        return (b["key"], b["market"]) in (_C.get("nm") or set())
    nmk = {m.split(" · ")[0].replace(" +stop", "").upper() for (k_, m) in (_C.get("nm") or set()) if k_ == b["key"]}
    return bool(nmk and (_lab_markets(sid) & nmk)) and b.get("idea_result") != "Passed"


def in_line(sid, pf):
    """2026-11-24 (Nikhil): graduation needs the forward PF "In Line" with the Backtest: forward PF >= 70 % of the Backtest PF and above 1.
    -> True / False, or None when the setup has no Backtest result (then it cannot graduate)."""
    b = backtest_stats(sid)
    if not b or b.get("pf") is None or pf is None:
        return None
    if not forward_ok(sid):      # 24 Nov (Nikhil: "if backtest didn't have pass badge keep them in backtesting for watch"): only Backtest PASSED graduates
        return False
    return pf >= max(1.0, 0.7 * b["pf"])
