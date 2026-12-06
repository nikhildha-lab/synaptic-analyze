"""STRATEGY LOGIC for the Backtest-page PDF (2026-11-30, Nikhil: "pdf generation on backtesting page should include strategy logic with
entry, exit, sl, trailing sl, target whatever is available").

Collects every written description of a strategy we hold, then sorts its sentences into fixed headings:
  Entry · Stop Loss · Trailing Stop · Target · Exit · Filters · Position Size · Costs
Sources, best first: the idea's frozen rules (Scout card / research doc / TradingView defaults / Strategy Library), the code that
produced its backtest trades (the docstring of the research script, the leg's backtest_swing.py, the live paper module), the
backtest file's own label / source, and the research-registry notes. A heading with nothing found says so - nothing is invented.
Read only."""
from __future__ import annotations

import ast
import csv
import glob
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIELDS = ["Entry", "Stop Loss", "Trailing Stop", "Target", "Exit", "Filters", "Position Size", "Costs"]
NONE = "Not stated in the strategy's records."
# a sentence goes to the FIRST heading whose pattern matches (trailing before stop; target before exit)
PAT = [("Exit", r"time[- ]stop|\bflat (at|by)\b|square[- ]off"),
       ("Trailing Stop", r"\btrail|\bbreak-?even|\bBE\b|chandelier|move(s|d)? the stop|stop to entry|ratchet"),
       ("Stop Loss", r"\bstop[- ]?loss|\bSL\b|(?<!buy-)(?<!sell-)(?<!buy )(?<!sell )\bstop\b(?! entry| order (is|at) (placed|the))|stopped|\bATR stop|disaster stop|invalidat|loss limit"),
       ("Target", r"\btarget|take[- ]?profit|\bTP\d?\b|profit target|\b\d(\.\d+)? ?R\b|R:R|reward|half (off|at)|book(ed)? \d+ ?%|partial (close|exit|profit)|scale[sd]? out|limit exit"),
       # 2026-12-02: TradingView-port wording ("close all when ...", "exit long when ...") is an exit, even when it names a cross
       ("Exit", r"\bclose[s]? all\b|close_all|\bclose[sd]? (the )?(long|short|position|trade)s?\b|\bexit[s]? (long |short )?(when|on|at|if)\b|\bflatten"),
       ("Entry", r"\b(short|long|buy) (at|on) (the |bar |next )|\bentr(y|ies)|\benter|\bbuy\b|\bbuys\b|\bgo long|\bgo short|\blong when|\bshort when|signal|trigger|breakout|cross(es|ed)? (above|below|over|under)|crossover|crossunder|\((')?(LE|SE|L|S|Long|Short)(')?\)|\blong\b[^.;]{0,60}\bwhen\b|\bshort\b[^.;]{0,60}\bwhen\b|\b(long|short|buy|sell)s? (while|on|if|after|at the)\b|(->|=>|→)\s*(long|short|buy)\b|\b(buy|sell)[- ]stop\b|\bfill(ed)? at"),
       ("Exit", r"\bexit|\bclose(s|d)? (the|all|at)|time[- ]stop|\bheld?\b|\bhold\b|flat at|out at|\bsell\b|square|after \d+ (bars|days|sessions)|opposite signal|reverse"),
       ("Filters", r"\bonly (when|if|on|in)|\bfilter|regime|session|\bskip|\bunless|above (its|the) \d+|below (its|the) \d+|trend|volatility|ADX|RSI|universe|in play"),
       ("Position Size", r"\bsize|\bsizing|\brisk \d|\d+(\.\d+)? ?% risk|\blots?\b|notional|leverage|\bRs ?[\d,]+|\$[\d,]+|equal weight|per trade|capital|margin"),
       ("Costs", r"\bcosts?\b|\bfees?\b|\bslippage|commission|\bSTT\b|brokerage|round[- ]trip|bps|% a side|per side")]
_C: dict = {}
# 2026-12-02 (Nikhil: "we need to have at least entry and exit"): rules that exist ONLY as code, written out line by line from that
# code (nothing added) and cited. Used when no written rules are found.
CODE_RULES = {
    "S04": ("MASTER_BACKTESTER/experiments/book30/strats30.py s04() + engine30.py", [
        "Filters: EMA50 above EMA200 (long) / below (short), with no EMA50/EMA200 cross in the last 10 bars",
        "Filters: squeeze - the 20-bar high-low range as a share of price is in the lowest 25 % of its last 200 values, for 3 to 20 bars in a row",
        "Entry: close above the 20-bar midpoint (long) / below (short), then a buy-stop at the 20-bar high (sell-stop at the 20-bar low), valid for the next bar only",
        "Stop Loss: the 20-bar low (long) / high (short), capped at 8 % of price; the stop wins when stop and target share a bar",
        "Target: 2R",
        "Exit: target, stop, or a time stop at the close of the 15th bar held",
        "Costs: 0.05 % a side on notional + funding 0.01 % per 8 h on longs (engine30.py)",
        "Position Size: 1 % account risk per trade (results in R)"]),
}
CARVER = ("MASTER_BACKTESTER/engine/carver_base.py", [
    "Entry: a position is held whenever the forecast is non-zero; its sign is the forecast's sign, its size (capped forecast / 10) x base size, re-sized only when the change exceeds the buffer",
    "Exit: the position is closed or flipped when the forecast changes sign (each same-sign run is one trade)",
    "Stop Loss: none - the size follows the forecast; there is no price stop",
    "Costs: 0.05 % of traded notional on every adjustment",
    "Position Size: risk-based base size (crypto / gold) or fixed lots (indices), notional capped"])


# 2026-12-02 (Nikhil: "complete the rules for entry and exit at least .. understand SL and trailing SL is required or not .. pdf should
# be very clear .. it should not mention it's in TradingView code"): hand-checked plain-English rules for ideas whose records were
# incomplete (data_store/strategy_rules/rules.json), explicit "None - ..." lines for stops a strategy does not use, and no source /
# code / platform wording in what the PDF shows.
RULES_FILE = os.path.join(ROOT, "data_store", "strategy_rules", "rules.json")


def curated() -> dict:
    try:
        mt = os.path.getmtime(RULES_FILE)
        if _C.get("cur_mt") != mt:
            _C["cur"] = json.load(open(RULES_FILE)).get("rules") or {}; _C["cur_mt"] = mt
        return _C["cur"]
    except Exception:
        return {}


_BAD = re.compile(r"(?i)trading ?view|\bpine\b|pyne|\bport(ed|er)?\b|strategy\(\)|https?://|\S+\.py\b|MASTER_BACKTESTER|\btools/|"
                  r"\bTV\b|author's (quirk|own commission)|\bdocstring|line by line|re-?generated|gauntlet's|faithful|\('?(LE|SE)'?\)")


def clean(text) -> str:
    """Drop every mention of where a rule came from (platform, scripts, files, links); keep the rule itself."""
    out = []
    for piece in re.split(r"\s+·\s+", str(text or "")):
        x = re.sub(r"https?://\S+", "", piece)
        x = re.sub(r"\([^()]*\)", lambda m: "" if _BAD.search(m.group(0)) else m.group(0), x)   # bracketed source notes
        if _BAD.search(x):                                   # a clause still naming a source: keep only the clean clauses
            parts = [c for c in re.split(r"(?<=[.;])\s+|,\s+(?=[a-z])", x) if c.strip() and not _BAD.search(c)]
            x = ", ".join(c.strip().rstrip(";,") for c in parts)
        x = re.sub(r"(?i)^(entry|exit|stop loss|stop|target|filters?|costs?|position size|rules|signal)\s*:\s*", "", x.strip())
        if _NOTE.search(x):
            x = ", ".join(c.strip() for c in re.split(r"(?<=[.;])\s+|,\s+", x) if c.strip() and not _NOTE.search(c))
        x = re.sub(r"\s{2,}", " ", x).strip(" ,;:-")
        if len(x) > 3:
            out.append(x)
    return " · ".join(out)


# research-note wording that is not a trading rule (test results, method notes, names of files / authors / parameters)
_NOTE = re.compile(r"(?i)\bPF \d|random (test|entr)|entry-cut|\blookahead|\bgauntlet|\blimitation|kept to watch|\bfound\b.*\b(losing|PF)|"
                   r"\bpublished\b|\bauthor\b|\bdefaults?:|\btwin\b|^\s*(name|settings?)\s*:|\b[a-z]\d{3}_[a-z0-9_]+|\bpyramiding\b|"
                   r"\bno costs\b|next-bar-open fills|commission|\bstrategy\.|bar_index|entryBar|process_orders|calc_on|\bqty\b|plain markets use|"
                   r"\bregime: best|not in Lab|\b\w+_len\s*:|\bcapital\.com|\bversion\b|\bv\d\b")
_KIND = {"Stop Loss": r"(?i)(?<!buy-)(?<!sell-)(?<!buy )(?<!sell )\bstop\b(?! order| entry)|stop[- ]loss|\bSL\b",
         "Trailing Stop": r"(?i)\btrail|break-?even|chandelier",
         "Target": r"(?i)\btarget|take[- ]?profit|\b\d(\.\d+)? ?R\b|\btake \d+ ?%|\bretrace"}


def _find(kind: str, sentences: list) -> str:
    """the clean sentence(s) that state this kind of exit, wherever they were filed"""
    cl = [c for x in sentences for c in re.split(r"(?<=[.;])\s+|,\s+(?=[a-z])|\s+·\s+", str(x))]
    hits = [clean(x) for x in cl if re.search(_KIND[kind], x) and not _NOTE.search(x)
            and not re.search(r"(?i)\bno (price )?(stop|target)|\bnone\b", x)]
    hits = [h for h in hits if h]
    return " · ".join(dict.fromkeys(h[:260] for h in hits[:2]))


DEFAULT_NONE = {
    "Stop Loss": "None - the rules set no price stop; the trade closes only by its Exit rule",
    "Trailing Stop": "None - the rules set no trailing stop",
    "Target": "None - no profit target; the trade closes by its Exit rule",
}


def _mb():
    for c in (os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER"), os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER"))):
        if os.path.isdir(c):
            return c
    return None


def _doc(path):
    try:
        src = open(path, encoding="utf-8", errors="ignore").read()
        d = ast.get_docstring(ast.parse(src)) or ""
        return d
    except Exception:
        try:
            m = re.search(r'^\s*"""(.*?)"""', open(path, encoding="utf-8", errors="ignore").read(), re.S)
            return m.group(1) if m else ""
        except Exception:
            return ""


_CL = re.compile(r"(?i),\s+(?=(stop|target|time stop|trail|size|exit|close|else close|costs?|no stop|no target)\b)")


def _sentences(text):
    text = _unwrap(re.sub(r"\*\*|`|#+ ", "", str(text or "")))
    out = []
    for line in re.split(r"\n+", text):
        line = line.strip(" -*•\t|")
        if not line or len(line) < 6:
            continue
        if _label(line):                                  # "Entry: ..." lines stay whole
            out.append(line); continue
        for sen in re.split(r"(?<=[.])\s+(?=[A-Z(])|(?<=;)\s+", line):     # 2026-12-02: always split at ';' (rule lists)   # prose -> sentences -> clauses ("Stop 2 ATR, target 1.5R, ...")
            out += [c.strip(" ,.") for c in _CL.split(sen) if c and len(c.strip()) >= 6 and not re.fullmatch(r"(?i)stop|target|time stop|trail|size|exit|costs?|no stop|no target", c.strip())]
    return out


LABEL = [(r"trail|break-?even", "Trailing Stop"), (r"time ?stop", "Exit"), (r"\bstop\b|\bsl\b|stop ?loss", "Stop Loss"),
         (r"target|take ?profit|\btp\d?\b", "Target"), (r"\bexits?\b|\bhold\b|\bclose\b", "Exit"),
         (r"entry|entries|enter|signal|trigger|setups?|\blong\b|\bshort\b", "Entry"),
         (r"filters?|regime|universe|session|day filter|in play|markets?", "Filters"),
         (r"\bsize\b|sizing|position|money|capital|\blots?\b", "Position Size"), (r"costs?|fees?|slippage|charges", "Costs")]


def _label(s):
    m = re.match(r"^\s*([A-Za-z][A-Za-z /&-]{1,24}?)\s*[:=]\s+\S", s)
    if not m:
        return None
    lab = m.group(1).strip().lower()
    for p, f in LABEL:
        if re.search(p, lab):
            return f
    return None


def _unwrap(text):
    """docstrings wrap sentences over lines - join them back into items (a new item starts at a blank line, a bullet, a
    "Label:" line, or after a line that ends a sentence)."""
    items, cur = [], ""
    for raw in str(text or "").split("\n"):
        ln = raw.strip()
        new = (not ln) or re.match(r"^([-*•]|\d+[.)]|[A-Za-z][\w /&+-]{0,28}\s*[:=]\s)", ln) or (cur and re.search(r"[.:;)]$", cur) and ln[:1].isupper())
        if new:
            if cur:
                items.append(cur)
            cur = ln
        else:
            cur = (cur + " " + ln).strip()
    if cur:
        items.append(cur)
    return "\n".join(i for i in items if i)


def _classify(sentences):
    got = {f: [] for f in FIELDS}
    for s in sentences:
        low = s.lower()
        if re.search(r"(?i)^(verdict|result|pf |profit factor|win %|trades:|backtest:|caveat|why|limits?|note|research only|paper only|not advice|usage|pass|fail|checks?|gauntlet|grid)", s):
            continue
        lf = _label(s)
        if lf:
            key = re.sub(r"\W+", " ", low)[:90]
            if not any(re.sub(r"\W+", " ", x.lower())[:90] == key for x in got[lf]):
                got[lf].insert(sum(1 for x in got[lf] if _label(x)), s)        # labelled lines before guessed ones
            # a labelled line can also hold other facts ("Exit: ... ATR disaster stop"; "Exits: (1) trailing stop ..; (2) profit ..")
            body = s.split(":", 1)[1] if ":" in s else s
            for part in re.split(r"(?<=[.;])\s+|\s(?=\(\d\)\s)", body):
                part = part.strip(" .;")
                if len(part) < 8:
                    continue
                for f, p in PAT:
                    if re.search(p, part, re.I):
                        if f not in (lf, "Entry") and not any(part in x for x in got[f]):
                            got[f].append(part)
                        break
            continue
        # 2026-12-02: the opening words decide when they are unambiguous ("Long while ... after a stop-out" is an ENTRY rule,
        # "Close the long when ..." an EXIT rule) - a later keyword in the same sentence must not steal it
        lead = None
        for f, p in LEAD:
            if re.match(p, s, re.I):
                lead = f; break
        for f, p in ([(lead, None)] if lead else PAT):
            if lead or re.search(p, s, re.I):
                key = re.sub(r"\W+", " ", low)[:90]
                if not any(re.sub(r"\W+", " ", x.lower())[:90] == key for x in got[f]):
                    got[f].append(s)
                break
    return got


LEAD = [("Trailing Stop", r"\s*(trail(ing)?( stop)?|break-?even)\b"),
        ("Stop Loss", r"\s*(stop[- ]?loss|stop|sl)\b(?! ?-?out)"),
        ("Target", r"\s*(take[- ]?profit|target|tp\d?)\b"),
        ("Exit", r"\s*(close|exit|exits|flat|flatten|cover|sell to close)\b"),
        ("Entry", r"\s*((go )?(long|short)s?|buy|sell short|enter|entry|entries|signal)\b")]


def _paths(mb, text):
    out = []
    for p in re.findall(r"([\w./&-]+\.py)\b", str(text or "")):
        p = p.lstrip("./")
        for base in (mb, ROOT, os.path.dirname(mb), os.path.join(mb, "experiments")):
            c = os.path.join(base, p)
            if os.path.isfile(c):
                out.append(c); break
    return out


def _code_files(mb, key, extra_text=""):
    """research scripts / modules that produced this idea's backtest (their docstrings hold the frozen rules) - exact paths only."""
    files = []
    meta = {}
    di = os.path.join(mb, "data", "idea_trades", key + ".json")
    if os.path.exists(di) and os.path.getsize(di) < 50e6:
        try:
            meta = json.load(open(di))
        except Exception:
            meta = {}
    files += _paths(mb, str(meta.get("source") or "") + " " + str(meta.get("label") or "") + " " + extra_text)
    try:                                              # legs / order-flow / dashboard rules
        bt = json.load(open(os.path.join(mb, "data", "idea_trades", "_bt_ideas.json")))
        info = (bt.get("ideas") or {}).get(key) or {}
        sid = str(info.get("kairos_lab_sid") or ""); src = str(info.get("source") or "") + " " + str(meta.get("source") or "")
        m = re.search(r"strategies/(\w+)", src)
        if m and os.path.isfile(os.path.join(mb, "strategies", m.group(1), "backtest_swing.py")):
            files.append(os.path.join(mb, "strategies", m.group(1), "backtest_swing.py"))
        if sid.startswith("dash:"):
            rule = sid[5:].split(" ")[0]; mod = "ofpatterns" if rule.startswith("ofp_") else None
            if not mod:
                try:
                    import kairoswatch as KW
                    mod = (getattr(KW, "STATE_DIR", {}) or {}).get(rule)
                except Exception:
                    mod = None
            for nm in (mod, rule):
                if nm and os.path.isfile(os.path.join(HERE, nm + ".py")):
                    files.append(os.path.join(HERE, nm + ".py")); break
    except Exception:
        pass
    if key.startswith(("S2", "X", "C", "CX", "LG", "RS", "CL")):   # the Scout's own script for the idea
        files += glob.glob(os.path.join(mb, "experiments", "scout", "*", key + ".py"))
    seen, out = set(), []
    for f in files:
        if "lab_queue_backtests" in f or f.endswith(("dash_rules.py", "orbgex_1030_strategy.py")):
            continue                                       # converters (they describe the copying, not the rules)
        if f not in seen:
            seen.add(f); out.append(f)
    return out[:4]


def logic(key: str, summary: dict | None = None, info: dict | None = None) -> dict:
    mb = _mb() or ""
    texts, texts2, used = [], [], []          # texts = written rules (first); texts2 = code / notes (fill gaps only)
    info = info or {}
    cd, doc, imp = info.get("card"), info.get("doc"), info.get("imported")
    imp = imp if isinstance(imp, dict) and (imp.get("defaults") or imp.get("url")) else None
    di = os.path.join(mb, "data", "idea_trades", key + ".json")
    if os.path.exists(di) and os.path.getsize(di) < 50e6:          # a backtest file may carry its own structured rules
        try:
            rr = json.load(open(di)).get("rules") or {}
            if rr:
                texts += [f"{k}: {v}" for k, v in rr.items()]; used.append("backtest file rules")
        except Exception:
            pass
    if cd and cd.get("rules"):
        texts += [f"{k}: {v}" for k, v in cd["rules"].items() if k not in ("Code",)]; used.append("Scout card (frozen rules)")
    if doc and doc.get("table"):
        texts += [f"{k}: {v}" for k, v in doc["table"].items()]; used.append("research doc")
    elif doc and doc.get("text"):
        texts2 += _sentences(doc["text"]); used.append("research doc")
    # 2026-12-02 (Nikhil: "what is this strategy without entry conditions: TU915 ... there are so many gaps in entry, exit, sl or trailing sl"):
    # a TradingView idea's rules are written in the docstring of its port (tradingview/strategies/<id>.py) - the exact code that made
    # its backtest trades. Read it FIRST (before the default-settings list, which only names parameters).
    try:
        tvi = (json.load(open(os.path.join(mb, "data", "idea_trades", "_tv_ideas.json"))).get("ideas") or {}).get(key) or {}
        tvs = tvi.get("strategy")
        if tvs:                                       # a "+stop" twin's module only wraps the author's port - its rules are in the base file
            for base in (re.sub(r"_psl$", "", tvs), re.sub(r"^psl_", "", tvs)):
                if base != tvs and os.path.isfile(os.path.join(mb, "tradingview", "strategies", base + ".py")):
                    tvs = base; break
        if tvs:
            f = os.path.join(mb, "tradingview", "strategies", tvs + ".py")
            d = _doc(f) if os.path.isfile(f) else ""
            if d:
                texts += _sentences(d); used.append(f"TradingView port tradingview/strategies/{tvs}.py")
                texts.append("Costs: 0.05 % a side plus a 2-tick slippage allowance; fills at the next bar's open")
            if any("+stop" in str(m) for m in (tvi.get("markets") or [])) or os.path.isfile(os.path.join(mb, "tradingview", "strategies", "psl_" + tvs + ".py")):
                _C["psl_" + key] = True             # the stop line is written at the end (see logic's tail)
    except Exception:
        pass
    if imp:
        used.append("TradingView script (defaults)")
        texts2 += [f"{k}: {v}" for k, v in list((imp.get("defaults") or {}).items())[:30]]
    if info.get("library_rules"):
        texts += [f"{a}: {b}" for a, b in info["library_rules"]]; used.append("Strategy Library")
    else:                                             # 2026-12-02: the library keys Kairos book strategies in lower case ("s02")
        try:
            lib = json.load(open(os.path.join(ROOT, "data_store", "strategy_library", "library.json"))).get("strategies") or {}
            for c in (key, key.lower()):
                e = lib.get(c) or {}
                rr = e.get("rules")
                if rr:
                    texts += [f"{a}: {b}" for a, b in (rr if isinstance(rr, list) else list(rr.items()))]
                    used.append(f"Strategy Library ({c})"); break
        except Exception:
            pass
    # 2026-12-02: a regime / market variant names its parent idea in its label ("Confirm RG13 (X262 on Bank Nifty only in ...)") -
    # the parent's rules apply, plus the variant's own filter
    _par = re.search(r"\(((?:X|S|LG|T[A-Z]|C|CX|RS)\d[\w-]*) on ([^)]+)\)", str((summary or {}).get("label") or ""))
    if _par and _par.group(1) != key and not info.get("_parent_of"):
        try:
            try:
                import ideasview as _IV
                pinfo = dict(_IV.detail(_par.group(1)) or {})
            except Exception:
                pinfo = {}
            pinfo["_parent_of"] = key
            pr = logic(_par.group(1), None, pinfo)
            texts += [f"{a}: {b}" for a, b in pr["rows"] if b != NONE]
            texts.append(f"Filters: {_par.group(2).strip()} (this variant's own condition)")
            used.append(f"parent idea {_par.group(1)}")
        except Exception:
            pass
    try:                                              # dashboard / order-flow paper rules: their own label + how (app/papertrades.py)
        bt = json.load(open(os.path.join(mb, "data", "idea_trades", "_bt_ideas.json")))
        sid = str(((bt.get("ideas") or {}).get(key) or {}).get("kairos_lab_sid") or "")
        if sid.startswith("dash:"):
            import importlib, sys as _s
            PT = _s.modules.get("papertrades") or importlib.import_module("papertrades")
            rule = sid[5:].split(" ")[0]; base = re.sub(r"_\d+$", "", rule)
            R_ = (getattr(PT, "RULES", {}) or {}).get(rule) or (getattr(PT, "RULES", {}) or {}).get(base) or {}
            edge = re.sub(r"^new \d+ \w+ - record only:\s*", "", str(R_.get("edge") or ""))
            parts = [p.strip() for p in edge.split(" · ") if p.strip()]
            if parts:
                texts.append("Entry: " + parts[0])
                texts += [("Filters: " + p) if re.search(r"(?i)only|trend|session|regime", p) else p for p in parts[1:]]
            how = (getattr(PT, "OFP_HOW", {}) or {}).get(base) or ""
            for p in [x.strip() for x in how.split(" · ") if x.strip()]:
                lab = "Stop Loss" if p.lower().startswith("stop") else "Exit" if "time stop" in p.lower() else "Target" if re.match(r"(?i)target|half", p) else None
                texts.append(f"{lab}: {p}" if lab else p)
            if rule.startswith("ofp_"):
                texts += ["Position Size: crypto / gold 100 USDT x 5 = 500 USDT notional; Nifty / Bank Nifty 2 lots synthetic future",
                          "Costs: 0.14 % round trip (crypto / gold); 18 / 45 points round trip (Nifty / Bank Nifty)",
                          "Exit: India flat at 15:20; one open trade a market, at most 3 a day, stop for the day at -2R"]
            used.append("paper rule definition (app/papertrades.py)")
    except Exception:
        pass
    if key in CODE_RULES:
        texts += CODE_RULES[key][1]; used.append("read from the code: " + CODE_RULES[key][0])
    reg_text = " ".join(str(h.get("idea") or "") + " " + str(h.get("notes") or "") for h in (info.get("history") or []))
    for f in _code_files(mb, key, reg_text + " " + str(info.get("source") or "")):
        d = _doc(f)
        if d:
            texts2 += _sentences(d); used.append(os.path.relpath(f, os.path.dirname(mb)) if mb and f.startswith(os.path.dirname(mb)) else f)
        try:
            if "carver_base" in open(f, encoding="utf-8", errors="ignore").read():
                texts += CARVER[1]; used.append("engine rules: " + CARVER[0])
        except Exception:
            pass
    for h in (info.get("history") or [])[:3]:
        texts2 += _sentences(h.get("idea")) + _sentences(h.get("notes"))
    if info.get("history"):
        used.append("research registry notes")
    if summary:
        texts2 += _sentences(summary.get("label"))
    # 2026-12-02: drop title / author lines ("<title> - <author> (Pine v5)") - a name is not a rule
    _ttl = re.sub(r"^\S+\s+", "", str((summary or {}).get("label") or "")).split(" + ")[0].strip().lower()
    _au = re.compile(r"(?i)^[^:;]{3,90}\s[—–-]\s[\w.\- ]{2,40}(\s*\((pine|pyne)[^)]*\))?\s*$|\((pine|pyne) v\d\)")
    def _keep(x):
        x = str(x); xl = x.lower()
        return not ((len(_ttl) >= 8 and _ttl in xl and len(xl) < len(_ttl) + 90) or _au.search(x))
    texts, texts2 = [x for x in texts if _keep(x)], [x for x in texts2 if _keep(x)]
    got, got2 = _classify(texts), _classify(texts2)
    for f in FIELDS:
        if not got[f]:
            got[f] = got2[f]
    cur = curated().get(key) or {}
    if cur:
        used.insert(0, "checked rules (strategy_rules/rules.json)")
    allsent = [str(x) for x in texts + texts2]
    rows = []
    for f in FIELDS:
        xs = got[f][:3]
        v = cur.get(f) or (clean(" · ".join(x[:300] for x in xs)) if xs else "")
        if f in _KIND and not cur.get(f) and (not v or not re.search(_KIND[f], v)):
            v = _find(f, allsent) or v          # a stop / trail / target written under another heading
        _v2 = re.sub(r"(?i)\b(no )?(stop|target)( / | or )(target|time stop)[^·]*|fixed \d+ units?[^·]*|\bunits? per trade", "", v or "")
        if v and f in DEFAULT_NONE and not cur.get(f) and not v.startswith("None") and \
                not re.search(r"(?i)\d|ATR|\blow|\bhigh|band|line|average|channel|swing|pivot|%|break-?even|candle|bar", _v2):
            v = ""                               # "no stop / target / time stop", "kept on every bar" - not a level, so not a stop
        _lab = str((summary or {}).get("label") or "")
        if f == "Stop Loss" and not cur.get(f) and (_C.pop("psl_" + key, False) or re.search(r"(?i)\+\s*2\s*x\s*ATR", _lab)):
            ps = ("2 x ATR(14) from the average entry price, kept on every bar (protective stop)" if re.search(r"(?i)\+\s*2\s*x\s*ATR", str((summary or {}).get("label") or ""))
                  else "Only in the '+stop' version: 2 x ATR(14) from the average entry price, kept on every bar. The plain version has none")
            v = ps if not v or v.startswith("None") else v + " · " + ps
        if not v and f in DEFAULT_NONE:
            v = DEFAULT_NONE[f]
            if f == "Trailing Stop" and any(r[0] == "Stop Loss" and not r[1].startswith("None") for r in rows):
                v = "None - the stop stays where it was set at entry"
        rows.append([f, v or NONE])
    R_ = dict(rows)
    if R_["Exit"] == NONE:                       # an exit written inside another sentence ("long on green, exit on red")
        ex = [clean(x) for x in allsent if re.search(r"(?i)\bexit|\bcover|\bclose[sd]? (at|on|the|when)|\bsell (at|on|when)|\bheld? (to|until)|"
                                                    r"next rebalance|time stop|\bflat at", x) and not _NOTE.search(x)]
        ex = [e for e in ex if e]
        if ex:
            rows = [[a, " · ".join(dict.fromkeys(e[:260] for e in ex[:2])) if a == "Exit" else b] for a, b in rows]; R_ = dict(rows)
    if R_["Exit"] == NONE:                       # no separate exit rule: the trade ends only at its stop / trail / target
        outs = [n.lower() for n in ("Stop Loss", "Trailing Stop", "Target") if not R_[n].startswith("None")]
        if outs:
            rows = [[a, ("Only at the " + " or the ".join(outs) + " (whichever comes first); no other exit rule") if a == "Exit" else b] for a, b in rows]
    found = sum(1 for f, v in rows if v != NONE)
    return {"rows": rows, "found": found, "sources": used[:6]}
