"""WINNERS HAND-OFF CHECK (2026-11-22, Nikhil: "50 winning strategies are not moving forward to Kairos Lab ... please don't make
mistakes like these, it's a lot of effort to find strategies").

Every strategy that WON its backtest (registry.csv verdict PASS / PROVISIONAL / CONFIRMED, and not failed by a later confirmation
or re-test) must be forward-tested in Kairos Lab. This file checks that, every Lab run, and says plainly which winners are:
  running        Lab has rows for it that are being forward-tested (Forward / Watch / Graduate)
  blocked        Lab has rows but ALL are "Failed Backtest" or "Retired" although the latest verdict is a win  -> a gate bug, fix at once
  not_in_lab     no Lab rows at all - the researcher must port it to the engine_rb format and register a batch in fwdlab/specs.json
  stalled        in the Lab, but its market data stopped (no live feed) - it cannot trade; the feed must be fixed
  confirm_failed the win was later NOT CONFIRMED out of sample (correctly not run - listed so nothing is hidden)
Read only. The result goes into the Kairos Lab screen and into fwdlab/for_researcher.json ("winners_not_in_lab", PRIORITY).
"""
from __future__ import annotations

import csv
import json
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
SUMMARY = os.path.join(ROOT, "data_store", "livedesk", "fwdlab", "summary.json")
WIN = re.compile(r"^\s*(PASS|PROVISIONAL|STILL PASSES)", re.I)
BAD = ("FAIL", "BROKEN", "RETIRED", "NOT CONFIRMED", "NO EDGE", "REJECT")
LIVE = ("Forward", "Watch", "Graduate")
ID = re.compile(r"^\s*(?:Re-?test |Retest |Tune |Confirm )?(S\d{6}-\d+|[A-Z]{1,3}\d{1,4})[A-Za-z]*\b")   # "Strengthen X" rows are new variants, not verdicts
NEAR = re.compile(r"^\s*(?:Re-?test|Retest|Confirm)\s+near miss\s+([A-Z]{1,3}\d{1,4}[A-Z]*)\b", re.I)
# Registry rows whose idea has no Lab-style id: where each one lives in the Lab (prefixes of Lab strategy ids). None = not a
# standalone strategy (a sizing overlay, a filter, a sweep summary or a record of live rules) - not expected in the Lab.
MANUAL = [
    (r"^B30-S(\d+)", lambda m: ["book:S" + m.group(1)]),
    (r"^FT-RAS", lambda m: ["ft:ReinforcedAverage", "dash:ras"]),
    (r"^FT-CBC", lambda m: ["ft:CombinedBinHAndCluc", "dash:cbc"]),
    (r"^SL(\d+)C?\b", lambda m: ["SL" + m.group(1)]),
    (r"^Kuber swing: AI Trend Navigator", lambda m: ["KS01"]),
    (r"^EMA Pullback best version", lambda m: ["dash:emapb"]),
    (r"^Regime Gate: skip High Volatility", lambda m: ["RG7R"]),
    (r"^Regime Gate: .*X262BN", lambda m: ["RG13"]),
    (r"^CS-H4", lambda m: ["dash:s02", "book:S02"]),            # 22 Nov: the registry row says it is already live as book S02 (both sides)
    (r"^P12\b", lambda m: ["P12"]),
    (r"^Crypto 30-day high", lambda m: ["dash:qph"]),          # 22 Nov: live paper rule app/qphigh.py (qph)
    (r"^(?:n5m )?Nifty 500 Momentum 12-1", lambda m: ["dash:n5m"]),   # 24 Nov: also the survivor-free re-test row ("n5m Nifty 500 ...")     # 22 Nov: live paper rule app/n500mom.py (n5m)
    (r"^(Weak points stress flags|Quantpedia free sweep|Order-flow overlaps|PB Passed crypto strategies|India live rules)", lambda m: None),
]


def _bad(v: str) -> bool:
    v = (v or "").upper().strip()
    return v.startswith(BAD) or "NOT CONFIRMED" in v


def _j(p, d):
    try:
        return json.load(open(p))
    except Exception:
        return d


def _stale(run):
    """Latest bar date if EVERY running row's data is old (daily > 10 days, monthly books > 65 days), else None."""
    import datetime as _dt
    today = _dt.date.today()
    last = []
    for x in run:
        d = x.get("data_last")
        if not d:
            if x.get("src") == "lab" and x.get("metrics", {}).get("n", 0) == 0:
                last.append("never - the Lab loaded no bars for it")   # 22 Nov: the Lab skipped markets with < 60 bars (X337 / X338 / P12)
                continue
            return None                            # dashboard / other runners: not measured here - do not guess
        book = any(str(m).startswith("BOOK_") for m in x.get("markets") or [])
        age = (today - _dt.date.fromisoformat(d[:10])).days
        if age <= (65 if book else 10):             # a monthly book shows its last COMPLETED month: up to ~2 months old is normal
            return None
        last.append(d[:10])
    return min(last) if any(l.startswith("never") for l in last) else (max(last) if last else None)


def key_of(idea: str, verdict: str = "", notes: str = ""):
    """One registry row -> (key, Lab id prefixes), or None when the row names no strategy. Shared with the Strategy Library
    (MASTER_BACKTESTER/tools/strategy_library/shortlist.py, 22 Nov 2026) so the Library and the Lab agree on who won."""
    idea = (idea or "").strip()
    nm = NEAR.match(idea)
    if nm:
        k = nm.group(1).upper()
        return k, [k]
    for pat, fn in MANUAL:
        mm = re.match(pat, idea)
        if mm:
            pref = fn(mm)
            return None if pref is None else ("M:" + pref[0], pref)
    mm = ID.match(idea)
    if mm:
        return mm.group(1), [mm.group(1)]
    sx = re.search(r"\bsee (S\d{6}-\d+|[A-Z]{1,3}\d{1,4})\b", verdict or "")      # 22 Nov: "PROVISIONAL - see X627" = the same strategy
    if sx:
        return sx.group(1), [sx.group(1)]
    if WIN.match(verdict or "") and "record only" not in (notes or "").lower():
        return "T:" + idea[:60], []
    return None


def _paper_rules():
    """Rule ids of the live paper rules (app/papertrades.py RULES) - they write to the trade log."""
    try:
        src = open(os.path.join(ROOT, "app", "papertrades.py"), encoding="utf-8").read()
        return set(re.findall(r'^\s+"([a-z0-9_]+)": \{"label"', src, re.M))
    except Exception:
        return set()


def check(table=None) -> dict:
    rows = list(csv.DictReader(open(REG, encoding="utf-8"))) if os.path.exists(REG) else []
    table = table if table is not None else (_j(SUMMARY, {}).get("table") or [])
    latest = {}                                   # key -> (verdict, date, idea, findings, notes), file order = time order
    keys = {}                                     # key -> Lab id prefixes
    first = {}                                    # key -> the first (winning) idea text
    for r in rows:
        idea, v = (r.get("idea") or "").strip(), (r.get("verdict") or "").strip()
        if not v or v.upper().startswith("QUEUED"):
            continue
        kp = key_of(idea, v, r.get("notes") or "")
        if kp is None:
            continue
        k, pref = kp
        if k in latest and not WIN.match(v) and not _bad(v):
            continue                              # MIXED / WEAKENED / LIVE notes do not replace a verdict
        if k not in latest and not WIN.match(v):
            continue                              # only keys that won at some point
        first.setdefault(k, idea[:120])
        latest[k] = (v[:60], r.get("date", ""), idea[:120], (r.get("findings") or "")[:90], first[k])
        keys[k] = pref
    out = []
    for k, (v, date, idea, fnd, first) in latest.items():
        pref = keys[k]
        mine = []
        for x in table:
            sid = str(x.get("sid") or "")
            for p in pref:
                if sid.startswith(p) and not sid[len(p):len(p) + 1].isdigit():
                    mine.append(x); break
        run = [x for x in mine if x.get("status") in LIVE]
        live_rule = [q[5:] for q in pref if q.startswith("dash:") and q[5:] in _paper_rules()]
        if not run and live_rule:                 # a live paper rule shows in the Lab only after its first trade: it IS running
            run = [{"sid": "dash:" + live_rule[0], "status": "Forward", "metrics": {"n": 0}, "markets": []}]
        stale = _stale(run)
        if _bad(v):
            state = "confirm_failed"
        elif run and stale:
            state = "stalled"
        elif run:
            state = "running"
        elif mine and any(x.get("status") == "Paused" for x in mine):   # 24 Nov: paused on purpose - waiting for its Backtest tab badge
            state = "in_backtest"
        elif mine:
            state = "blocked"
        else:
            state = "not_in_lab"
        out.append({"key": k.split(":", 1)[-1], "k": k, "name": first, "verdict": v, "date": date, "state": state, "findings": fnd,
                    "lab_rows": len(mine), "running_rows": len(run), "trades": sum((x.get("metrics") or {}).get("n", 0) for x in run),
                    "why": {"running": "forward-testing in Kairos Lab",
                            "blocked": "in the Lab but every row is marked Failed Backtest / Retired - gate error, fix now",
                            "stalled": f"in the Lab but its data stops on {stale} - it cannot trade until its data feed is live",
                            "not_in_lab": "no Lab code yet - researcher must port it (engine_rb) and register a batch",
                            "confirm_failed": "later NOT CONFIRMED out of sample - correctly not run",
                            "in_backtest": "paused on purpose: " + str(next((x.get("backtest_why") for x in mine if x.get("status") == "Paused" and x.get("backtest_why")), "no Backtest tab badge yet"))[:150]}[state]})
    order = {"blocked": 0, "stalled": 1, "not_in_lab": 2, "running": 3, "in_backtest": 4, "confirm_failed": 5}
    out.sort(key=lambda x: (order[x["state"]], x["date"]), reverse=False)
    cnt = {s: sum(1 for x in out if x["state"] == s) for s in order}
    return {"ok": True, "winners": len(out), "counts": cnt, "rows": out,
            "rule": "Every backtest winner (PASS / PROVISIONAL / CONFIRMED, not failed later) must be forward-tested in Kairos Lab."}


if __name__ == "__main__":
    r = check()
    print(r["winners"], r["counts"])
    for x in r["rows"]:
        print(f'{x["state"]:15} {x["key"][:22]:22} {x["verdict"][:26]:26} rows {x["lab_rows"]:3} run {x["running_rows"]:3} tr {x["trades"]:3} | {x["name"][:60]}')
