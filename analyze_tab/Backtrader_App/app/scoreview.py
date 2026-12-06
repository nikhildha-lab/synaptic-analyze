"""2026-11-24 (Nikhil): the Backtest tab. Reads MASTER_BACKTESTER/experiments/market_scorecard/scorecard.json, built by
MASTER_BACKTESTER/tools/market_scorecard.py (rules: MASTER_BACKTESTER/RULEBOOK.md). Rebuilds it in the background when new
trade files arrive (data/idea_trades, Library trades) or every 6 hours (new research runs). Read only otherwise."""
import glob, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
CANDS = [os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER"),
         os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER"))]
REL = os.path.join("experiments", "market_scorecard", "scorecard.json")
_C = globals().get("_C") or {"mt": None, "v": None, "chk": 0.0, "proc": None}
for _k, _v in (("mt", None), ("v", None), ("chk", 0.0), ("proc", None)):
    _C.setdefault(_k, _v)       # the server keeps _C across reloads


def _mb():
    for c in CANDS:
        if os.path.exists(os.path.join(c, "tools", "market_scorecard.py")):
            return c
    return None


def _maybe_rebuild(mb, p):
    """start a background rebuild when trades are newer than the scorecard (checked at most every 2 minutes)."""
    if time.time() - _C["chk"] < 120:
        return
    _C["chk"] = time.time()
    pr = _C.get("proc")
    if pr is not None and pr.poll() is None:
        return
    sc = os.path.getmtime(p) if os.path.exists(p) else 0
    newest = 0
    for g in (os.path.join(mb, "data", "idea_trades", "*.json"),
              os.path.join(HERE, "..", "data_store", "strategy_library", "trades", "*.json")):
        for f in glob.glob(g):
            newest = max(newest, os.path.getmtime(f))
    # 24 Nov: a request to convert the Backtester batch / dashboard rules into ideas runs here, on this machine (it needs the
    # live price feeds the research sandbox cannot reach). Requested by writing data/idea_trades/_run_bt_to_ideas.
    req = os.path.join(mb, "data", "idea_trades", "_run_bt_to_ideas"); done = os.path.join(mb, "data", "idea_trades", "_bt_done")
    if os.path.exists(req) and (not os.path.exists(done) or os.path.getmtime(done) < os.path.getmtime(req)):
        try:
            log = open(os.path.join(mb, "experiments", "market_scorecard", "bt_to_ideas.log"), "a")
            _C["proc"] = subprocess.Popen(["nice", "-n", "15", sys.executable, os.path.join(mb, "tools", "bt_to_ideas.py")],
                                          cwd=HERE, stdout=log, stderr=log)
            return
        except Exception:
            pass
    if newest > sc or time.time() - sc > 6 * 3600:
        try:
            log = open(os.path.join(mb, "experiments", "market_scorecard", "run.log"), "a")
            _C["proc"] = subprocess.Popen(["nice", "-n", "15", sys.executable, os.path.join(mb, "tools", "market_scorecard.py")],
                                          cwd=mb, stdout=log, stderr=log)
        except Exception:
            pass


LAB_SUM = os.path.join(os.path.dirname(HERE), "data_store", "livedesk", "fwdlab", "summary.json")
REG = os.path.join(HERE, "agents", "registry.csv")


def _shortlisted(mb, keys):
    """2026-11-29 (Nikhil: "add shortlist date for strategy on backtesting page"): the day each idea was shortlisted =
    1. its first row in the research registry (app/agents/registry.csv, same id rule as the Ideas tab), else
    2. the date in its id (S261124-13 -> 2026-11-24), else
    3. a "shortlisted" field in its drop-in file (data/idea_trades/<id>.json), else the day that file was created.
    -> {key: (YYYY-MM-DD, where it came from)}"""
    import csv, re
    from datetime import datetime
    IDRE = re.compile(r"\b([A-Z]{1,3}\d{2,6}(?:-\d{1,3})?)[A-Za-z]?\b"); BOOK = re.compile(r"\bB30-(S\d{2})\b")
    mt = os.path.getmtime(REG) if os.path.exists(REG) else None
    if _C.get("reg_mt") != mt:
        first = {}
        try:
            for r in csv.DictReader(open(REG, encoding="utf-8")):
                idea, d = r.get("idea") or "", (r.get("date") or "")[:10]
                if not re.match(r"\d{4}-\d{2}-\d{2}$", d):
                    continue
                b = BOOK.search(idea)
                ids = [b.group(1)] if b and idea.lstrip().startswith("B30-") else IDRE.findall(idea)[:1]
                for k in ids:
                    if d < first.get(k, "9999"):
                        first[k] = d
        except Exception:
            pass
        _C["reg_first"], _C["reg_mt"] = first, mt
    first = _C.get("reg_first") or {}
    out = {}
    for k in keys:
        if k in first:
            out[k] = (first[k], "first entry in the research registry"); continue
        m = re.match(r"^S(\d{2})(\d{2})(\d{2})-\d+", k)
        if m:
            out[k] = (f"20{m.group(1)}-{m.group(2)}-{m.group(3)}", "date in the strategy ID"); continue
        fp = os.path.join(mb, "data", "idea_trades", k + ".json")
        if os.path.exists(fp):
            try:
                sl = json.load(open(fp)).get("shortlisted") if os.path.getsize(fp) < 50e6 else None
            except Exception:
                sl = None
            if sl:
                out[k] = (str(sl)[:10], "set in its backtest file"); continue
            st = os.stat(fp)
            out[k] = (datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_mtime)).strftime("%Y-%m-%d"), "day its backtest file was created")
    rest = [k for k in keys if k not in out]
    cache = _C.setdefault("sl_cache", {})
    todo = [k for k in rest if k not in cache]
    if todo:
        # 4. research runs: the date in the folder of its earliest run (experiments/researcher_b_2026-11-25_1540/out/C20US_trades.csv)
        ids = {k for k in todo if not k.startswith("rule:")}
        if ids:
            pat = re.compile(r"^([A-Z]{1,3}\d{2,6}(?:-\d{1,3})?)[A-Za-z]?_?[A-Za-z0-9_]*_trades\.csv$")
            dre = re.compile(r"(20\d{2})[-_](\d{2})[-_](\d{2})")
            for f in glob.glob(os.path.join(mb, "experiments", "**", "*_trades.csv"), recursive=True):
                m = pat.match(os.path.basename(f))
                if not m or m.group(1) not in ids:
                    continue
                dm = dre.search(f)
                d = "-".join(dm.groups()) if dm else datetime.fromtimestamp(os.path.getmtime(f)).strftime("%Y-%m-%d")
                if d < (cache.get(m.group(1)) or ("9999", ""))[0]:
                    cache[m.group(1)] = (d, "date of its first research run" if dm else "day its first research file was written")
        # 5. Kairos rules (rule:<id>): first "add" in the Kairos Book log, else the "new <day> <month>" note of the paper rule
        try:
            bk = json.load(open(os.path.join(os.path.dirname(HERE), "data_store", "livedesk", "aidesk", "books.json")))
        except Exception:
            bk = {}
        PT = sys.modules.get("papertrades")
        mon = {"Oct": "10", "Nov": "11", "Dec": "12", "Sep": "09"}
        for k in [k for k in todo if k.startswith("rule:")]:
            r = k[5:]
            hit = next((x["at"][:10] for x in bk.get("log") or [] if x.get("what") == "add" and r in re.split(r"[ ,]+", str(x.get("rule") or ""))), None)
            if hit:
                cache[k] = (hit, "added to the Kairos Book"); continue
            m = re.search(r"new (\d{1,2}) (Sep|Oct|Nov|Dec)", str(((getattr(PT, "RULES", {}) or {}).get(r) or {}).get("edge") or ""))
            cache[k] = (f"2026-{mon[m.group(2)]}-{int(m.group(1)):02d}", "paper rule started (its note)") if m else None
        for k in todo:
            cache.setdefault(k, None)
    for k in rest:
        if cache.get(k):
            out[k] = cache[k]
    return out


def _live(d):
    """2026-11-24 (Nikhil: "you can forward test in backtesting page if they have watch badge but don't move them forward"):
    the live paper record (Kairos Lab) of every running setup, pooled per idea and per market, shown on the Backtest page."""
    import importlib
    P = sys.modules.get("fwdpause") or importlib.import_module("fwdpause")
    T = (json.load(open(LAB_SUM)) if os.path.exists(LAB_SUM) else {}).get("table") or []
    agg = {}

    def add(k, x):
        m = x.get("metrics") or {}; n = m.get("n") or 0
        a = agg.setdefault(k, {"setups": 0, "u": {}})
        a["setups"] += 1
        pf, net = m.get("pf"), m.get("net")
        if not n or pf is None or net is None:
            return
        if pf >= 99:
            g, l = net, 0.0
        elif abs(pf - 1) < 1e-6:
            return
        else:
            l = net / (pf - 1); g = pf * l
            if l < 0:
                return
        u = a["u"].setdefault(x.get("unit") or "", [0, 0.0, 0.0, 0.0])
        u[0] += n; u[1] += g; u[2] += l; u[3] += n * (m.get("win") or 0) / 100

    for x in T:
        if x.get("status") not in ("Forward", "Watch", "Graduate"):
            continue
        try:
            hit = P.idea_of(x["sid"])
        except Exception:
            hit = None
        if not hit:
            continue
        add(hit[0], x)
        if hit[1]:
            add((hit[0], hit[1]), x)
    out = {}
    for k, a in agg.items():
        u = max(a["u"].values(), key=lambda v: v[0]) if a["u"] else [0, 0, 0, 0]
        out[k] = {"setups": a["setups"], "n": u[0], "pf": (round(u[1] / u[2], 2) if u[2] > 0 else (99.0 if u[1] > 0 else None)) if u[0] else None,
                  "win": round(100 * u[3] / u[0]) if u[0] else None}
    for k, x in (d.get("summary") or {}).items():
        x["live"] = out.get(k)
    for r in d.get("rows") or []:
        r["live"] = out.get((r.get("idea"), r.get("market")))
    return out


def api(sym="", name=""):
    mb = _mb()
    if not mb:
        return {"ok": False, "error": "MASTER_BACKTESTER not found"}
    p = os.path.join(mb, REL)
    _maybe_rebuild(mb, p)
    if not os.path.exists(p):
        return {"ok": False, "error": "first build running - check back in a few minutes"}
    mt = (os.path.getmtime(p), os.path.getmtime(__file__), os.path.getmtime(os.path.join(HERE, "stratnames.py")),
          os.path.getmtime(LAB_SUM) if os.path.exists(LAB_SUM) else None,   # 24 Nov: + the live paper record
          os.path.getmtime(REG) if os.path.exists(REG) else None)            # 29 Nov: + the research registry (coverage)
    if _C["v"] is not None and _C["mt"] == mt:
        v = _C["v"]
    else:
        d = json.load(open(p))
        try:
            from datetime import datetime, timedelta
            d["at"] = (datetime.strptime(d["at"], "%Y-%m-%d %H:%M") + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d %H:%M") + " IST"
        except Exception:
            pass
        try:                                               # 24 Nov: short clean names + strategy ID (app/stratnames.py)
            import importlib
            N = sys.modules.get("stratnames") or importlib.import_module("stratnames")
            if getattr(N, "_MT", None) != os.path.getmtime(N.__file__):
                N = importlib.reload(N); N._MT = os.path.getmtime(N.__file__)
            for k, x in (d.get("summary") or {}).items():
                x["sid"] = N.display_id(k); x["short"] = N.short(x.get("label"), k)
        except Exception:
            pass
        pm = {k_: set((x.get("pooled") or {}).get("markets") or []) for k_, x in (d.get("summary") or {}).items()}
        unbel = {r.get("idea") for r in d.get("rows") or [] if (r.get("checks") or {}).get("Believable (not PF above 5 on 100+ trades)") is False
                 and r.get("market") in pm.get(r.get("idea"), set())}   # only the markets its numbers come from
        for k_, x in (d.get("summary") or {}).items():   # 24 Nov: too good to be true (usually a port bug) - the rulebook's Believable check
            po = x.get("pooled") or {}
            if k_ in unbel or ((po.get("cagr_pct") or 0) > 100 and (po.get("max_dd_pct") or -100) > -10):
                x["suspect"] = "Too good to be true - PF above 5 on 100+ trades or 100 %+ a year with almost no drawdown. Usually the strategy's code sees future prices; do not trust these numbers."
        try:                                               # 24 Nov: near misses (fwdpause.near_miss_row) - Watch, forward-tested
            import importlib as _il
            FPm = sys.modules.get("fwdpause") or _il.import_module("fwdpause")
            nmi = {}
            for r in d.get("rows") or []:
                r["near_miss"] = bool(FPm.near_miss_row(r))
                if r["near_miss"]:
                    nmi.setdefault(r["idea"], []).append(r["market"])
            for k_, x in (d.get("summary") or {}).items():
                x["near_miss_markets"] = nmi.get(k_, [])
        except Exception:
            pass
        try:                                               # 24 Nov (clean-up): KAIROS tag = in the Kairos Book now
            bk = json.load(open(os.path.join(os.path.dirname(HERE), "data_store", "livedesk", "aidesk", "books.json")))
            act = set(bk.get("add") or {}) - set(bk.get("remove") or {})
            for x in (d.get("summary") or {}).values():
                x["in_kairos"] = bool(x.get("rule") and x["rule"] in act)
        except Exception:
            pass
        LV = {}
        try:
            LV = _live(d) or {}
        except Exception as e:
            d["live_err"] = f"{type(e).__name__}: {e}"[:160]
        try:                                               # 29 Nov (Nikhil: "all of them into backtesting and to track them, can I have a label"):
            bt = json.load(open(os.path.join(mb, "data", "idea_trades", "_bt_ideas.json")))     # ORDER FLOW tag + a tracking list for
            of = {v_ for k_, v_ in (bt.get("seq") or {}).items() if "ofp_" in k_}                # combos with too few backtest trades
            S_ = d.get("summary") or {}
            for k_ in of & set(S_):
                S_[k_]["tags"] = sorted(set(S_[k_].get("tags") or []) | {"Order Flow"})
            trk = []
            for iid in sorted(of - set(S_)):
                info = (bt.get("ideas") or {}).get(iid) or {}
                fp = os.path.join(mb, "data", "idea_trades", iid + ".json")
                tr = (json.load(open(fp)).get("trades") or []) if os.path.exists(fp) else []
                lab = info.get("name") or iid
                try:
                    sid, short = N.display_id(iid), N.short(lab, iid)
                except Exception:
                    sid, short = iid, lab
                trk.append({"key": iid, "sid": sid, "short": short, "label": lab, "trades": len(tr), "markets": sorted({x.get("market") for x in tr}),
                            "live": LV.get(iid), "why": ("fewer than 5 backtest trades on every market - judged once more trades are stored" if tr else
                                                          "no backtest yet - India only (its 1-min footprint is not replayed)")})
            d["tracking"] = trk
        except Exception as e:
            d["tracking_err"] = f"{type(e).__name__}: {e}"[:160]
        try:                                               # 29 Nov (Nikhil): Shortlisted date column
            SL = _shortlisted(mb, list((d.get("summary") or {}).keys()) + [x["key"] for x in d.get("tracking") or []])
            for k_, x in list((d.get("summary") or {}).items()) + [(x["key"], x) for x in d.get("tracking") or []]:
                if k_ in SL:
                    x["shortlisted"], x["shortlisted_src"] = SL[k_]
        except Exception as e:
            d["shortlist_err"] = f"{type(e).__name__}: {e}"[:160]
        try:                                               # 29 Nov (Nikhil: "how do I verify every strategy which gets shortlisted is in
            import importlib as _il2                       # backtesting page"): coverage of the research registry (app/btcoverage.py)
            BC = sys.modules.get("btcoverage") or _il2.import_module("btcoverage")
            if getattr(BC, "_MT", None) != os.path.getmtime(BC.__file__):
                BC = _il2.reload(BC); BC._MT = os.path.getmtime(BC.__file__)
            d["coverage"] = BC.coverage(mb, set(d.get("summary") or {}) | {x["key"] for x in d.get("tracking") or []})
        except Exception as e:
            d["coverage_err"] = f"{type(e).__name__}: {e}"[:160]
        v = {"ok": True, **d, "code": "2026-11-24 suspect + live"}
        _C["v"], _C["mt"] = v, mt
    pr = _C.get("proc")
    return {**v, "rebuilding": bool(pr is not None and pr.poll() is None)}
