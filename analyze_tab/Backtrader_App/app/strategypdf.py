"""2026-11-24 (Nikhil: "on the Backtest page, for Passed and Watch strategies a PDF should be there to open and see the strategy
in our standard format"). Builds the Strategy Library's standard PDF (MASTER_BACKTESTER/tools/strategy_library/pdf_report.py)
for any screened idea, from its Passed + Watch markets in the Backtest scorecard. Built on request, cached until the
scorecard changes. Research only."""
import base64, json, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
CANDS = [os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER"), os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER"))]


def _mb():
    for c in CANDS:
        if os.path.exists(os.path.join(c, "tools", "market_scorecard.py")):
            return c
    return None


_INST = globals().get("_INST") or {"proc": None, "log": None}


def _install_msg(e):
    """2026-11-24 (Nikhil: "pdf button not working"): install matplotlib + reportlab into this Python (the ones in
    app/requirements.txt) in the background, once, instead of waiting for a dashboard restart."""
    import subprocess
    pr = _INST["proc"]
    if "requires 3.10" in str(e) and not _INST.get("pinned"):   # reportlab 5 came in - put the Python 3.9 version in its place
        _INST["proc"], _INST["pinned"], pr = None, True, None
    if pr is None:
        log = os.path.join(HERE, "..", "logs", "pdf_packages_install.log")
        try:
            _INST["log"] = log
            _INST["proc"] = subprocess.Popen([sys.executable, "-m", "pip", "install", "--quiet", "matplotlib", "reportlab<4.3"],   # 4.3+ needs Python 3.10
                                             stdout=open(log, "a"), stderr=subprocess.STDOUT)
        except Exception as x:
            return f"The PDF needs matplotlib + reportlab and they could not be installed automatically ({x}). Restart the dashboard with run_market_pulse.sh to install them."
        return "Installing the two PDF packages (matplotlib, reportlab) now - about a minute. Click PDF again shortly."
    if pr.poll() is None:
        return "Still installing the PDF packages - click PDF again in a few seconds."
    if pr.returncode != 0:
        _INST["proc"] = None
        return f"Installing the PDF packages failed (see logs/pdf_packages_install.log). Restart the dashboard with run_market_pulse.sh to try again. ({e})"
    return f"The PDF packages are installed but did not load ({e}) - restart the dashboard once."


def _mods(mb):
    for p in (mb, os.path.join(mb, "tools"), os.path.join(mb, "tools", "strategy_library"), HERE):
        if p not in sys.path:
            sys.path.insert(0, p)
    import importlib
    SC = importlib.import_module("market_scorecard")
    M = importlib.import_module("metrics")
    try:
        importlib.invalidate_caches()
        R = importlib.import_module("pdf_report")
        for _m in (R, SC):                                  # 24 Nov: pick up edits to the template / scorecard code
            if getattr(_m, "_MT", None) != os.path.getmtime(_m.__file__):
                importlib.reload(_m)
                _m._MT = os.path.getmtime(_m.__file__)
    except ImportError as e:   # 2026-11-24: the dashboard's Python needs matplotlib + reportlab (app/requirements.txt) - install them once
        raise RuntimeError(_install_msg(e))
    return SC, M, R


def _frames(SC, key):
    """the idea's trades per market, read the same way the scorecard reads them."""
    import pandas as pd
    frames = {}
    rule = key[5:] if key.startswith("rule:") else next((r for r, i in SC.KAIROS_ID.items() if i == key), None)
    drop = os.path.join(SC.DROP, key + ".json")
    if os.path.exists(drop):
        d = json.load(open(drop)); tmp = os.path.join(SC.OUTD, "_pdf_tmp.json"); json.dump(d.get("trades") if isinstance(d, dict) else d, open(tmp, "w"))
        t = SC.read_any(tmp)
    elif rule and rule in SC.KAIROS:
        t = SC.read_any(os.path.join(SC.LIB, SC.KAIROS[rule] + ".json"))
    else:
        t = None
        names, status = SC.registry()
        files = SC.harvest(status).get(key) or []
        parts = []
        for f, mt, hint in sorted(files, key=lambda x: x[1]):
            x = SC.read_any(f, hint)
            if x is not None:
                parts.append(x)
        if parts:
            by = {}
            for x in parts:
                for mk, g in x.groupby("mk"):
                    by[mk] = g
            t = pd.concat(by.values()) if by else None
    if t is None or not len(t):
        return {}
    for mk, g in t.groupby("mk"):
        frames[mk] = g
    return SC.collapse(frames)


def build(key):
    mb = _mb()
    if not mb:
        return {"ok": False, "error": "MASTER_BACKTESTER not found"}
    scp = os.path.join(mb, "experiments", "market_scorecard", "scorecard.json")
    out_dir = os.path.join(mb, "experiments", "market_scorecard", "pdf"); os.makedirs(out_dir, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key)
    pdf = os.path.join(out_dir, safe + ".pdf")
    import stratnames as N
    d = json.load(open(scp)); s = (d.get("summary") or {}).get(key)
    if s and os.path.exists(pdf) and os.path.getmtime(pdf) >= os.path.getmtime(scp) and os.path.getmtime(pdf) >= os.path.getmtime(__file__) \
            and os.path.getmtime(pdf) >= os.path.getmtime(os.path.join(HERE, "stratlogic.py")):   # 30 Nov: + the logic extractor
        return {"ok": True, "name": f"{N.display_id(key)} {N.short(s.get('label'), key)} - Strategy.pdf", "b64": base64.b64encode(open(pdf, "rb").read()).decode()}
    try:
        SC, M, R = _mods(mb)
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    R.STATUS_C.setdefault("Passed", R.GOOD); R.STATUS_C.setdefault("Watch", R.colors.HexColor("#b26b00"))
    import numpy as np, pandas as pd
    if not s:
        return {"ok": False, "error": "not in the Backtest results"}
    if s.get("status") not in ("Passed", "Watch"):
        return {"ok": False, "error": "PDFs are made for Passed and Watch strategies only"}
    rows = [r for r in d.get("rows") or [] if r.get("idea") == key]
    use = list((s.get("pooled") or {}).get("markets") or []) or [r["market"] for r in rows if r.get("result") in ("Passed", "Watch")]   # 24 Nov: same markets as the Backtest page
    fr = _frames(SC, key)
    parts, split = [], []
    for mk in use:
        g = fr.get(mk)
        if g is None or not len(g):
            continue
        k = SC.slots(g)                                   # positions open together (baskets): each gets 1/k of the account
        if k > 1.05:
            split.append(f"{mk}: {k:.0f}")
        parts.append(pd.DataFrame({"entry_time": pd.to_datetime(g.d.values), "exit_time": pd.to_datetime(g.x.values), "market": mk,
                                   "side": np.where(g.long.values, 1, -1), "ret": g.ret.values / 100.0 / max(k, 1.0), "R": np.nan, "why": "",
                                   "entry": np.nan, "exit": np.nan}))
    if not parts:
        return {"ok": False, "error": "trades not found for this strategy"}
    t = pd.concat(parts).sort_values("entry_time").reset_index(drop=True)
    m = M.full(t, 0.001)
    # 24 Nov (Nikhil: "check thoroughly column values"): the money numbers are the Backtest page's (app/scoreview - market_scorecard
    # slot_equity: each open position gets its share of the account when it opens, compounded), not the Library's summed returns
    try:
        po = s.get("pooled") or {}
        pm = [x for x in (po.get("markets") or []) if fr.get(x) is not None and len(fr[x])]
        pool = pd.concat([fr[x] for x in pm]).sort_values("d").reset_index(drop=True)
        eqv, yr = SC.slot_equity(pool, SC.slots(pool))
        m["equity"] = pd.Series((eqv - 1) * 100, index=pd.to_datetime(np.sort(pool.x.values)[:len(eqv)]))
        m["max_dd"] = float(po.get("max_dd_pct") if po.get("max_dd_pct") is not None else SC.maxdd(eqv) * 100)
        m["ret_per_year"] = float(po.get("cagr_pct") or 0.0)
        for y in m["yearly"]:
            y["port"] = float(yr.get(y["year"], y["port"]))
        m["pos_years"] = f"{sum(1 for v in yr.values() if v > 0)}/{len(yr)}"
        m["recovery"] = (m["ret_per_year"] / -m["max_dd"]) if m["max_dd"] < 0 else np.nan
        m["eq_title"] = "Equity (% of the account, compounded; each open position gets its share of the account, no leverage) - red = drawdown"
        m["basis"] = ("Same numbers as the Backtest page: markets " + ", ".join(pm) + "; each open position gets its share of the account "
                      "when it opens; results compound; no leverage.")
        m["pf_label"] = "Profit Factor (all trades)"
    except Exception:
        pass
    # ---- the words, from the Ideas page and the scorecard
    info = {}
    try:
        import ideasview as IV
        info = IV.detail(key) if not key.startswith("rule:") else IV.api("detail", key)
    except Exception:
        info = {}
    item = {}
    try:
        import ideasview as IV
        item = next((x for x in IV.build().get("ideas", []) if x.get("key") == key), {}) or {}
    except Exception:
        pass
    name = N.short(s.get("label"), key); sid = N.display_id(key)
    desc = item.get("desc") or (info.get("idea") or s.get("label") or "")
    rules = []
    cd, doc, imp = info.get("card"), info.get("doc"), info.get("imported")
    if cd and cd.get("rules"):
        rules = [[k, v] for k, v in cd["rules"].items() if k not in ("Code",)]
    elif doc and doc.get("table"):
        rules = [[k, v] for k, v in doc["table"].items()]
    elif doc and doc.get("text"):
        txt = re.sub(r"\*\*|`", "", doc["text"])
        rules = [["Rules", x.strip("-* ").strip()] for x in txt.split("\n") if x.strip() and not x.strip().startswith("|")][:14]
    elif imp:
        rules = []                                       # 2026-12-02: the fixed headings below carry the rules (no source wording)
    elif info.get("library_rules"):
        rules = [[a, b] for a, b in info["library_rules"]]
    if not rules:                                         # a Kairos rule documented in the Strategy Library
        try:
            lib = json.load(open(os.path.join(HERE, "..", "data_store", "strategy_library", "library.json"))).get("strategies") or {}
            rk = key[5:] if key.startswith("rule:") else next((r for r, i in SC.KAIROS_ID.items() if i == key), None)
            for c in ([rk, SC.KAIROS.get(rk)] if rk else []):
                e = lib.get(c) or {}
                if e.get("rules"):
                    rules = [list(x) for x in e["rules"]] if isinstance(e["rules"], list) else [[k, v] for k, v in e["rules"].items()]
                    desc = desc or e.get("idea") or ""
                    break
        except Exception:
            pass
    # 2026-11-30 (Nikhil: "pdf ... should include strategy logic with entry, exit, sl, trailing sl, target whatever is available"):
    # fixed headings filled from every description we hold (app/stratlogic.py); the idea's own rules table follows as "Details".
    try:
        import importlib
        SL_ = sys.modules.get("stratlogic") or importlib.import_module("stratlogic")
        if getattr(SL_, "_MT", None) != os.path.getmtime(SL_.__file__):
            SL_ = importlib.reload(SL_); SL_._MT = os.path.getmtime(SL_.__file__)
        lg = SL_.logic(key, s, info if isinstance(info, dict) else {})
        # 2026-12-02 (Nikhil: "pdf should be very clear in defining .. should not mention it's in TradingView code"): the eight
        # fixed headings only - no "Rule sources" row, no raw code-parameter list
        rules = [[a, b] for a, b in lg["rows"]]
    except Exception as e:
        rules = (rules or []) + [["Strategy logic", f"could not be assembled ({type(e).__name__}: {str(e)[:100]})"]]
    if not rules:
        rules = [["Rules", "See the idea's frozen rules on the Ideas page."]]
    p = s.get("pooled") or {}
    passed = sorted({x.split(" · ")[0] for x in s.get("passed") or []}); watch = s.get("watch") or []
    fmt = lambda x, dd=2: "–" if x is None else (f"{x:.{dd}f}" if isinstance(x, (int, float)) else str(x))
    proof = [["Test method", "Each market judged on its own: first 70 % of history = backtest, last 30 % = unseen check"]]
    for r in rows:
        if r["market"] not in use:
            continue
        proof.append([r["market"], f"{r['result']} · {r['trades']} trades · win {fmt(r.get('win_pct'), 0)} % · risk:reward 1 : {fmt(r.get('rr'))} · backtest PF {fmt(r.get('pf_backtest'))} · "
                                    f"unseen PF {fmt(r.get('pf_unseen'))} · 3x costs {fmt(r.get('pf_3x_costs'))} · beats random "
                                    f"{fmt(r.get('random_beat_pct'), 0)} % · yearly {fmt(r.get('cagr_pct'), 1)} % · max DD {fmt(r.get('max_dd_pct'), 1)} %"])
    sides = sorted(set(np.where(t.side > 0, "Long", "Short")))
    tfs = sorted({x.split(" · ")[1].split(" ")[0] for x in use if " · " in x})
    if not tfs:
        mt = re.findall(r"(?i)\b(1d|4h|1h|15m|5m|daily|weekly|monthly)\b", " ".join([s.get("label") or "", info.get("idea") or "", desc or ""]))
        tfs = sorted({x.upper() if x[0].isdigit() else x.lower() for x in mt}) or ["as tested"]
    strengths = []
    if passed: strengths.append(f"Passed every check on {', '.join(passed)} - more markets than luck alone would give ({s.get('need', 1)} needed).")
    if (p.get("random_beat_pct") or 0) >= 95: strengths.append(f"Beats {p['random_beat_pct']:.0f} % of random-entry runs on its weakest passed market.")
    if (p.get("pf_unseen") or 0) > 1: strengths.append(f"Still profitable on the unseen last 30 % of history (PF {p['pf_unseen']:.2f}).")
    risks = []
    if p.get("max_dd_pct") is not None: risks.append(f"Worst drawdown {p['max_dd_pct']:.1f} % (account split across positions open at the same time, no leverage).")
    whys = sorted({r.get("why") for r in rows if r["market"] in use and r.get("result") == "Watch" and r.get("why")})
    if whys: risks.append("Watch markets fail: " + "; ".join(whys)[:300] + ".")
    risks.append("Not run yet: settings shake and price noise (need a re-run of the strategy's code).")
    if split:
        risks.append("Many positions open at once - returns here are on the account, each position 1/k of it (" + ", ".join(split) + " positions in busy periods).")
    if s.get("status") == "Watch": risks.append("Status Watch: forward-test only until it passes on enough markets.")
    _cl = getattr(sys.modules.get("stratlogic"), "clean", None) or (lambda x: x)
    desc = _cl(desc) or name; name = _cl(name) or name
    meta = {"name": f"{sid} · {name}", "status": s.get("status"), "asset": ", ".join(passed or sorted({x.split(' · ')[0] for x in use}))[:80],
            "timeframe": ", ".join(tfs), "side": " & ".join(sides), "family": _cl((imp or {}).get("family") or item.get("source") or "") or "–",
            "verdict": (f"PASSED on {', '.join(passed)}." if s.get("status") == "Passed" else f"WATCH - good backtest on {', '.join(sorted({x.split(' · ')[0] for x in use})[:8])}, not enough proof yet.")
                       + f" Backtest PF {fmt(p.get('pf_backtest'))}, unseen PF {fmt(p.get('pf_unseen'))}, win {fmt(p.get('win_pct'), 0)} %, risk:reward 1 : {fmt(p.get('rr'))}, "
                       f"yearly {fmt(p.get('cagr_pct'), 1)} %, max drawdown {fmt(p.get('max_dd_pct'), 1)} %. Paper research, not advice.",
            "markets": ", ".join(use)[:300], "live_markets": "In the Kairos Book" if s.get("rule") or item.get("kairos") else "Not traded by Kairos",
            "live": {"where": "Kairos Lab forward test" , "since": "14 Nov 2026"}, "idea": desc or name, "rules": rules, "proof": proof,
            "strengths": strengths or ["–"], "risks": risks, "sources": [x for x in [f"Strategy ID {sid}", _cl(info.get("source") or s.get("source") or "")[:200],
                                                                       "Backtest: Synaptic research backtester - the same fills, costs and checks for every idea"] if x]}
    live = {"text": "Forward-test record: see the Forward Test tab (Kairos Lab).", "rows": []}
    built = time.strftime("%Y-%m-%d %H:%M")
    R.build(pdf + ".tmp", sid, meta, m, live, built, None)
    os.replace(pdf + ".tmp", pdf)
    return {"ok": True, "name": f"{sid} {name} - Strategy.pdf", "b64": base64.b64encode(open(pdf, "rb").read()).decode()}
