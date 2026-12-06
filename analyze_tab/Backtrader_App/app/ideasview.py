"""2026-11-24 (Nikhil: "revamp the Ideas tab"): every idea in the research registry, one row per idea, with its status under
MASTER_BACKTESTER/RULEBOOK.md - New / Needs Rules / Duplicate / No Data / Ready / Passed / Watch / Failed. Checks and
variants (Confirm, Re-test, Strengthen, Regime Rescue ...) are grouped under the parent idea. Test numbers live in the
Backtest tab; this page only says where each idea stands. Read only."""
import csv, glob, json, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REG = os.path.join(HERE, "agents", "registry.csv")
_C = globals().get("_C") or {"mt": None, "v": None}

IDRE = re.compile(r"\b([A-Z]{1,3}\d{2,6}(?:-\d{1,3})?)[A-Za-z]?\b")   # X192E / X191e -> grouped under X192 / X191
BOOK = re.compile(r"\bB30-(S\d{2})\b")
VARIANT = re.compile(r"(?i)^\s*(confirm|re-?test|retest|strengthen|regime|out[- ]of[- ]sample|oos|robust|stress|recheck|re-check|cross[- ]market|walk[- ]forward)")


def _mt():
    try:
        return os.path.getmtime(REG)
    except Exception:
        return None


def _key(idea, i):
    b = BOOK.search(idea or "")
    if b and (idea or "").lstrip().startswith("B30-"):
        return b.group(1)                              # book strategies B30-S04 -> S04
    ids = IDRE.findall(idea or "")
    return ids[0] if ids else "row%d" % i


def _status(verdict, frozen, notes):
    """2026-11-24 (Nikhil: "too many confusing status"): 4 statuses - Waiting / Passed / Watch / Failed, reason in small text."""
    v = (verdict or "").strip().upper(); n = (notes or "").upper()
    if "DUPLICATE" in v or "DUPLICATE OF" in n:
        return "Failed", "duplicate of an earlier idea"
    if v.startswith("NO DATA") or "NO DATA" in v[:40] or "SYNTHETIC ONLY" in v:
        return "Waiting", "waiting for data"
    if not v:
        return ("Waiting", "queued for its backtest") if str(frozen).lower().startswith("y") else ("Waiting", "rules not complete yet")
    if v.startswith("DISCARDED"):
        return "Failed", (verdict.split("-", 1)[1].strip() if "-" in verdict else "not a trading idea")
    if v.startswith("QUEUED"):
        m = re.search(r"\(([^)]*)\)", verdict or "")
        why = (m.group(1) if m else "").strip()
        return "Waiting", (why if why and why.lower() not in ("explore", "confirm", "queued") else "queued for its backtest")
    if v.startswith(("FAIL", "BROKEN", "WEAKENED", "NOT")):
        return "Failed", "old test"
    # 24 Nov (Nikhil: strict funnel): Passed / Watch come only from the Backtest tab - a researcher PASS / PROVISIONAL without a
    # Backtest tab result is still waiting for it
    return "Waiting", ("researcher " + ("PASS" if v.startswith("PASS") else "PROVISIONAL") + " - waiting for its Backtest tab result")


def _source(s):
    s = (s or "").lower()
    if s.startswith("scout"): return "Scout"
    if s.startswith("book"): return "Book"
    if s.startswith("tradingview"): return "TradingView"
    if s.startswith("backtester"): return "Backtester"
    if s.startswith("dashboard"): return "Dashboard"
    if s.startswith("freqtrade"): return "Freqtrade"
    if "quant lab" in s: return "Quant Lab"
    if "kairos lab" in s or s.startswith("kairos"): return "Kairos Lab"
    if s.startswith("nikhil") or "nikhil" in s[:20]: return "Nikhil"
    if "kuber" in s: return "Kuber AI"
    if "research" in s or "explore" in s: return "Researcher"
    return "Other"


def _mtype(m):
    m = (m or "").lower()
    if any(k in m for k in ("option", "straddle", "strangle", "condor")): return "Options"
    if any(k in m for k in ("btc", "eth", "sol", "usdt", "crypto", "coin", "perp")): return "Crypto"
    if any(k in m for k in ("gold", "silver", "copper", "crude", "natgas", "metal", "paxg", "xau", "commodit")): return "Metals & Energy"
    if any(k in m for k in ("nifty", "nse", "india", "bank nifty", "banknifty", "sensex", "mcx")): return "India"
    if any(k in m for k in ("us ", "us_", "spx", "s&p", "nasdaq", "es ", "nq", "russell", "etf", "spy", "qqq", "us stocks")): return "US"
    if "fx" in m or "eur" in m: return "FX"
    return "Other"


def _in_book():
    """rules Kairos trades NOW (books.json add, minus remove) - 24 Nov: the Kairos Book holds only Forward Test graduates."""
    try:
        b = json.load(open(os.path.join(HERE, "..", "data_store", "livedesk", "aidesk", "books.json")))
        return set(b.get("add") or {}) - set(b.get("remove") or {})
    except Exception:
        return set()


def _rule_key(r):
    """a Kairos rule name -> its registry id (lab_x188 -> X188, s261123_1 -> S261123-1, s04 -> S04)."""
    x = re.match(r"(?:lab_)?x(\d+)", r)
    if x: return "X" + x.group(1)
    x = re.match(r"s(\d{6})_(\d+)", r)
    if x: return f"S{x.group(1)}-{x.group(2)}"
    x = re.match(r"s(\d{1,2})$", r)
    if x: return "S%02d" % int(x.group(1))
    return None


def _kairos():
    """Kairos Book rules -> registry IDs (X188, S261123-1, S04 ...) - only rules in the Kairos Book now."""
    out = {}
    active = _in_book()
    try:
        dv = sys.modules.get("deskview")
        if dv is None:
            import importlib
            sys.path.insert(0, HERE); dv = importlib.import_module("deskview")
        m = dv._book_meta(); rules = set(dv.LAB_SID) | set(m)
        for r in rules:
            lab = (dv.LABEL.get(r) or (m.get(r) or {}).get("label") or r)
            k = None
            x = re.match(r"(?:lab_)?x(\d+)", r)
            if x: k = "X" + x.group(1)
            x = re.match(r"s(\d{6})_(\d+)", r)
            if x: k = f"S{x.group(1)}-{x.group(2)}"
            x = re.match(r"s(\d{1,2})$", r)
            if x: k = "S%02d" % int(x.group(1))
            if k and r in active: out[k] = {"rule": r, "label": lab, "tier": (m.get(r) or {}).get("tier") or "Qualified"}
    except Exception:
        pass
    return out


def _scorecard_mt():
    for c in (os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER"), os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER"))):
        p = os.path.join(c, "experiments", "market_scorecard", "scorecard.json")
        if os.path.exists(p):
            return os.path.getmtime(p)
    return 0


def _kk(rule):
    x = re.match(r"(?:lab_)?x(\d+)", rule)
    if x: return "X" + x.group(1)
    x = re.match(r"s(\d{6})_(\d+)", rule)
    if x: return f"S{x.group(1)}-{x.group(2)}"
    x = re.match(r"s(\d{1,2})$", rule)
    if x: return "S%02d" % int(x.group(1))
    return None


def _docs():
    try:
        d = sys.modules.get("ideadocs")
        if d is None:
            import importlib
            sys.path.insert(0, HERE); d = importlib.import_module("ideadocs")
        elif getattr(d, "_MT", None) != os.path.getmtime(d.__file__):
            import importlib
            d = importlib.reload(d)
        d._MT = os.path.getmtime(d.__file__)
        return d
    except Exception:
        return None


def _plain(t):
    t = re.sub(r"^\s*\([^)]{0,120}\)\s*-?\s*", "", t or "")
    t = re.sub(r"(?i)^(reason|idea|why it might work|logic)\s*:\s*", "", t)
    return t[:1].upper() + t[1:] if t else t


_LIB = {}
def _library():
    p = os.path.join(ROOT, "data_store", "strategy_library", "library.json")
    try:
        mt = os.path.getmtime(p)
        if _LIB.get("mt") != mt:
            st = (json.load(open(p)) or {}).get("strategies") or {}
            _LIB.update(mt=mt, v={k: {"idea": (v.get("idea") or ""), "rules": v.get("rules"), "name": v.get("name")} for k, v in st.items()})
        return _LIB.get("v") or {}
    except Exception:
        return {}


def _cards():
    try:
        import scoutview
        return {c["id"]: c for c in scoutview.build().get("cards", []) if c.get("id")}
    except Exception:
        return {}


_IX = {}
def _imported():
    """TradingView ports and Backtester strategies brought in from Kairos Lab (24 Nov): titles, authors, links, rules."""
    out = {}
    for c in (os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER"), os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER"))):
        for f in ("_tv_ideas.json", "_bt_ideas.json"):
            p = os.path.join(c, "data", "idea_trades", f)
            if not os.path.exists(p):
                continue
            mt = os.path.getmtime(p)
            if _IX.get(p, (None,))[0] != mt:
                try:
                    _IX[p] = (mt, (json.load(open(p)) or {}).get("ideas") or {})
                except Exception:
                    _IX[p] = (mt, {})
            out.update(_IX[p][1])
        if out:
            break
    return out


def _scorecard():
    try:
        sv = sys.modules.get("scoreview")
        if sv is None:
            import importlib
            sys.path.insert(0, HERE); sv = importlib.import_module("scoreview")
        d = sv.api()
        return (d.get("summary") or {}) if d.get("ok") else {}
    except Exception:
        return {}


def build():
    mt = (_mt(), os.path.getmtime(__file__), os.path.getmtime(os.path.join(HERE, "stratnames.py")), str(len(_scorecard())) + str((_scorecard_mt())), len(_imported()))
    if _C["v"] is not None and _C["mt"] == mt:
        return _C["v"]
    rows = list(csv.DictReader(open(REG, encoding="utf-8")))
    groups, order = {}, []
    for i, r in enumerate(rows):
        key = _key(r.get("idea"), i)
        if key not in groups:
            groups[key] = []; order.append(key)
        groups[key].append(dict(r, _i=i))
    kai, sc = _kairos(), _scorecard()
    D, cards = _docs(), _cards()
    IMP = _imported()
    try:
        import importlib
        NM = sys.modules.get("stratnames") or importlib.import_module("stratnames")
    except Exception:
        NM = None
    out = []
    for key in order:
        g = groups[key]
        parent = next((x for x in g if not VARIANT.match(x.get("idea") or "")), g[0])
        checks = [x for x in g if x is not parent]
        lat = [x for x in g if (x.get("verdict") or "").strip()]
        dec = [x for x in lat if not (x.get("verdict") or "").strip().upper().startswith("QUEUED")]
        if dec:
            lat = dec                                   # a queued re-check does not undo an earlier decision
        last = lat[-1] if lat else parent
        st, why = _status(last.get("verdict"), parent.get("spec_frozen"), parent.get("notes"))
        scs = sc.get(key)
        if scs:                                           # the new market-by-market backtest decides
            st = scs.get("status") or st
            pm = sorted({m.split(" · ")[0] for m in scs.get("passed") or []})
            if scs.get("status") == "Passed":
                why = "passed on " + ", ".join(scs.get("passed") or [])
            elif pm:
                why = f"passed only on {', '.join(pm)} - needs {scs.get('need') or 2} different markets"
            elif scs.get("watch"):
                why = "watch on " + ", ".join((scs.get("watch") or [])[:6])
            else:
                why = "failed on every market"
        name = re.sub(r"^\s*" + re.escape(key) + r"\s*[-:·]*\s*", "", parent.get("idea") or "") if not key.startswith("row") else (parent.get("idea") or "")
        k = kai.get(key)
        line = ("In Kairos · " if k else "") + (("Backtest: " + why) if scs else why)
        dsc = ""
        if key in cards:
            c = cards[key]; dsc = c.get("claims") or (c.get("rules") or {}).get("Idea") or (c.get("rules") or {}).get("Signal") or ""
        if not dsc and D:
            dsc = D.desc(key)
        imp = IMP.get(key)
        if not dsc and imp:
            if imp.get("strategy"):                         # TradingView port
                dsc = f"{imp.get('family') or 'Trading'} strategy published on TradingView" + (f" by {imp['author']}" if imp.get("author") else "") + \
                      f" - the author's own rules, ported unchanged and tested on {', '.join(sorted({m.split(' · ')[0] for m in imp.get('markets') or []}))}"
            else:
                dsc = (imp.get("name") or "") + (" - " + imp["waiting"] if imp.get("waiting") else "")
        out.append({"id": key if not key.startswith("row") else "", "key": key, "name": NM.short(parent.get("idea") or name, key) if NM else name[:140], "full": name[:200], "desc": _plain(dsc)[:200], "date": parent.get("date"),
                    "last_date": g[-1].get("date"), "source": _source(parent.get("source")), "source_full": (parent.get("source") or "")[:160],
                    "market": (parent.get("market") or "")[:120], "mtype": _mtype(parent.get("market") or parent.get("idea")),
                    "status": st, "line": line, "kairos": bool(k), "backtest": bool(scs), "rule": k["rule"] if k else None,
                    "checks": len(checks), "frozen": str(parent.get("spec_frozen") or "").lower().startswith("y")})
    have = {x["key"] for x in out}
    extras = []
    try:                                              # Kairos rules with no research record (older dashboard rules)
        import importlib
        dv = sys.modules.get("deskview") or importlib.import_module("deskview")
        m = dv._book_meta()
        rules = set(dv.LAB_SID) | set(m) | {k[5:] for k in sc if k.startswith("rule:")}   # 24 Nov: + every Kairos rule on the Backtest page
        for r in sorted(rules):
            if _rule_key(r) in have or (r == "s261123_1_bnf" and "S261123-1" in have):
                continue                                  # already listed under its research id (S02, S04, S07, BNF ...)
            s = sc.get("rule:" + r) or sc.get(r) or sc.get(r.upper()) or (sc.get("S261123-1") if r == "s261123_1_bnf" else None)
            lab = dv.LABEL.get(r) or (m.get(r) or {}).get("label") or r
            lib = _library().get(r) or {}
            extras.append({"id": NM.display_id("rule:" + r) if NM else "", "key": "rule:" + r, "name": NM.short(lab, "rule:" + r) if NM else lab, "full": lab, "desc": _plain(re.split(r"(?<=[.!?])\s+", lib.get("idea") or "")[0])[:200], "date": None, "last_date": None, "source": "Kairos (older research)",
                           "source_full": "Kairos Book rule " + r + " - tested before the research record started", "market": ", ".join((s or {}).get("passed") or []),
                           "mtype": "Crypto" if r not in ("t55", "lab_x243_m", "n5m", "s261123_1_bnf") else ("India" if r in ("n5m", "s261123_1_bnf") else "Metals & Energy"),
                           "status": (s or {}).get("status") or "Waiting",
                           "line": ("In Kairos · " if r in _in_book() else "") + (("Backtest: passed on " + ", ".join(s["passed"])) if s and s.get("passed") else ("Backtest: watch on " + ", ".join((s.get("watch") or [])[:6])) if s and s.get("watch") else "Backtest: failed on every market" if s else "not backtested yet"),
                           "kairos": r in _in_book(), "backtest": bool(s), "rule": r, "checks": 0, "frozen": True})
    except Exception:
        pass
    out.reverse()                                     # newest first
    out = extras + out                                # Kairos rules without a research record on top
    cnt = {}
    for x in out:
        cnt[x["status"]] = cnt.get(x["status"], 0) + 1
    v = {"ok": True, "at": time.strftime("%Y-%m-%d %H:%M"), "ideas": out, "counts": cnt, "total": len(out), "rows": len(rows),
         "rulebook": "MASTER_BACKTESTER/RULEBOOK.md"}
    _C["v"], _C["mt"] = v, mt
    return v


def detail(key):
    rows = list(csv.DictReader(open(REG, encoding="utf-8")))
    g = []
    for i, r in enumerate(rows):
        if _key(r.get("idea"), i) == key:
            g.append(r)
    if not g:
        return {"ok": False, "error": "unknown idea"}
    parent = next((x for x in g if not VARIANT.match(x.get("idea") or "")), g[0])
    card = None
    try:
        import scoutview
        card = next((c for c in scoutview.build().get("cards", []) if c.get("id") == key), None)
    except Exception:
        card = None
    D = _docs()
    dd = D.doc(key) if D else None
    fnd = D.findings(key, list(dict.fromkeys(x.get("findings") for x in g if x.get("findings")))) if D else []
    s = _scorecard().get(key)
    score = None
    if s:
        p = s.get("pooled") or {}
        score = {"status": s.get("status"), "passed": s.get("passed"), "watch": s.get("watch"), "tested": s.get("tested"), **p}
    imp = _imported().get(key)
    hist = [{"date": x.get("date"), "idea": (x.get("idea") or "")[:200], "verdict": (x.get("verdict") or "")[:200], "pf": (x.get("pf_or_sharpe") or "")[:160],
             "findings": x.get("findings"), "notes": (x.get("notes") or "")[:700], "is_parent": x is parent} for x in g]
    return {"ok": True, "key": key, "idea": parent.get("idea"), "source": parent.get("source"), "market": parent.get("market"),
            "frozen": parent.get("spec_frozen"), "history": hist, "doc": dd, "findings": fnd, "score": score, "imported": imp,
            "card": {k: card.get(k) for k in ("title", "claims", "markets", "data", "rules", "links", "topic")} if card else None}


def rule_detail(r):
    lib = _library().get(r) or {}
    s = _scorecard().get("rule:" + r) or _scorecard().get(r)
    score = None
    if s:
        p = s.get("pooled") or {}
        score = {"status": s.get("status"), "passed": s.get("passed"), "watch": s.get("watch"), "tested": s.get("tested"), **p}
    rules = lib.get("rules")
    if isinstance(rules, dict):
        rules = [[k, v] for k, v in rules.items()]
    return {"ok": True, "key": "rule:" + r, "idea": lib.get("idea") or lib.get("name") or r, "source": "Kairos Book rule " + r,
            "library_rules": rules, "score": score, "history": [], "findings": []}


def api(sym="", name=""):
    if sym == "detail" and name and name.startswith("rule:"):
        return rule_detail(name[5:])
    if sym == "detail" and name:
        return detail(name)
    return build()
