"""STRATEGY LEAK AUDIT (2026-11-22, Nikhil: "Create a regular audit for these leaks ... how can we stop them - this is not acceptable").

A "leak" = a place where a strategy that WON its backtest can silently stop moving towards live trading. On 22 Nov we found:
3 confirmed winners blocked by a gate parsing bug, ~10 winners erroring on every Lab run (bars_hook never called, market name
not passed), 7 winners never given Lab code, 7 more with no live data. None of it showed anywhere. This audit checks every
stage, every Lab run (throttled to every 15 min), and keeps a history so a new leak is seen the day it starts.

Checks (severity: critical = a winner is being lost now; warn = will lose one if left; info = context):
  L1 lab_stopped      Kairos Lab has not written summary.json for 20+ min                               critical
  L2 winner_blocked   a backtest winner's Lab rows are all Failed Backtest / Retired (gate error)          critical
  L3 winner_errors    a winner's Lab rows raise an error on the latest run                              critical
  L4 winner_no_data   a winner runs but its market data stopped (daily > 10 days, monthly book > 65)    critical
  L5 winner_not_in_lab a winner has no Lab code (needs a port by the Researcher)                       warn (critical after 3 days)
  L6 verdict_unread   a Lab id shows "Not Judged" although the registry has a judged row for that id    critical
  L7 batch_unregistered a researcher batch folder (engine_rb + specs) is not in fwdlab/specs.json        warn
  L8 lab_errors       any Lab strategy erroring (not only winners) - the same bug class                  warn
  L9 winner_quiet     a winner on daily-or-faster bars, fresh data, 10+ days in the Lab, still 0 trades   warn
  L10 researcher_idle registry.csv not written for 3+ hours (the agents may have stopped)                warn
  L11 library_missing a standing winner or a Lab graduate has no Strategy Library entry                  warn
  L12 qualified_quiet a Qualified strategy's live paper rule has 0 trades 7+ days after going live         warn
  L17 open_files      the app holds over half its open-file limit, or the count grows 20+ an hour (29 Nov)  warn / critical at 80 %
  L18 bt_coverage     a shortlisted idea (registry or Lab setup) is not on the Backtest page (29 Nov)   warn / critical after 2 days
  L19 bt_builder      the Backtest page was not rebuilt in 8 h, or ideas are left unscored (29 Nov)      critical / warn
  L20 fwd_no_backtest a forward-tested paper rule / Lab setup has no full-history backtest yet (29 Nov)   warn
Read only: it never changes a verdict, a rule or a book. Results: data_store/livedesk/leakaudit/latest.json + history.jsonl.
Intentional exceptions (a batch that must not run in the Lab ...) go in leakaudit/ignore.json {"<check>": {"<key>": "why"}}.
"""
from __future__ import annotations

import csv
import datetime as _dt
import glob
import json
import os
import re
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MB = os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER")
LAB = os.path.join(ROOT, "data_store", "livedesk", "fwdlab")
OUT = os.path.join(ROOT, "data_store", "livedesk", "leakaudit")
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30))
_C: dict = globals().get("_C") or {"t": 0.0}
EVERY = 900


def _j(p, d):
    try:
        return json.load(open(p))
    except Exception:
        return d


def _now():
    return _dt.datetime.now(IST)


def run(summary=None, wc=None) -> dict:
    os.makedirs(OUT, exist_ok=True)
    ign = _j(os.path.join(OUT, "ignore.json"), {})
    S = summary if summary is not None else _j(os.path.join(LAB, "summary.json"), {})
    T = S.get("table") or []
    errs = [str(e) for e in (S.get("errors") or [])]
    if wc is None:
        import importlib, winnercheck
        if _C.get("wc_mt") != os.path.getmtime(winnercheck.__file__):
            importlib.reload(winnercheck); _C["wc_mt"] = os.path.getmtime(winnercheck.__file__)
        wc = winnercheck.check(T)
    W = wc.get("rows") or []
    # 2026-11-24 (Nikhil: strict funnel): a "winner" is a strategy with the Backtest tab badge PASSED - only those move on to
    # Forward Test and Kairos. Researcher PASS / PROVISIONAL ideas without that badge wait in Backtest (not a leak).
    SCS, FP_ = {}, None
    try:
        import importlib, sys as _s
        FP_ = _s.modules.get("fwdpause") or importlib.import_module("fwdpause")
        SCS = (FP_._load() or {}).get("S") or {}
    except Exception:
        pass
    if SCS:
        W = [x for x in W if (SCS.get(x["key"]) or {}).get("status") == "Passed"]
    checks = []

    def add(cid, name, sev, items, ok_text, how):
        items = [i for i in items if i.get("key") not in (ign.get(cid) or {})]
        checks.append({"id": cid, "name": name, "severity": sev if items else "ok", "count": len(items), "items": items[:60],
                       "ok": ok_text, "fix": how})

    # L1 Lab running
    age = None
    try:
        at = _dt.datetime.strptime(S.get("at", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
        age = (_now() - at).total_seconds() / 60
    except Exception:
        pass
    add("L1", "Kairos Lab is running", "critical",
        [] if age is not None and age < 20 else [{"key": "lab", "what": f"summary.json last written {S.get('at') or 'never'}" + (f" ({age:.0f} min ago)" if age else "")}],
        f"last run {S.get('at')}", "Open the app (the Lab runs inside it); if it is open, check the Lab errors on the Kairos Lab screen.")
    # L2-L5 from the winner check
    for cid, st, name, sev, how in (
            ("L2", "blocked", "No winner blocked by the backtest gate", "critical", "Fix app/fwdgate.py so the winner's latest registry verdict is read (it was a parsing gap on 22 Nov)."),
            ("L4", "stalled", "Every running winner has live data", "critical", "Give its market a live feed (stock top-up, spread feed) or ask the Researcher for a market with live data."),
            ):
        items = [{"key": x["key"], "what": f'{x["name"][:70]} - {x["verdict"]} ({x["date"]})', "why": x["why"], "date": x["date"]} for x in W if x["state"] == st]
        add(cid, name, sev, items, "none", how)
    # L5 (24 Nov): every Backtest PASSED strategy has a Forward Test setup on a market it passed
    nofwd = []
    if SCS and FP_ is not None:
        have = set()
        for x in T:
            if x.get("status") in ("Forward", "Watch", "Graduate"):
                try:
                    if FP_.forward_ok(x["sid"]):
                        have.add((FP_.backtest_stats(x["sid"]) or {}).get("key"))
                except Exception:
                    pass
        for k, v in sorted(SCS.items()):
            if v.get("status") == "Passed" and k not in have:
                nofwd.append({"key": k, "what": f'{str(v.get("label") or k)[:60]} - Backtest Passed on {", ".join(v.get("passed") or [])} but no Forward Test setup runs on those markets'})
    add("L5", "Every Backtest Passed strategy is forward-testing", "warn", nofwd, "none",
        "The Researcher adds a Kairos Lab setup on the markets it passed (queued in MASTER_BACKTESTER/data/idea_trades/_backtest_queue.json).")
    # L3 winners erroring + L8 all errors
    sid_err = {}
    for e in errs:
        m = re.match(r"^([A-Za-z0-9:_\-]+)@\S*\s", e) or re.match(r"^([A-Za-z0-9:_\-]+)\s", e)
        if m:
            sid_err.setdefault(m.group(1), e[:160])
    runk = [x["key"] for x in W if x["state"] in ("running", "stalled")]
    werr = [{"key": k, "what": v} for k, v in sid_err.items() if any(k.startswith(w) for w in runk)]
    add("L3", "No running winner raises an error", "critical", werr, "none",
        "Read the error: a market the Lab cannot load, a missing argument, a crash in the batch's code. Fix the Lab or the batch.")
    add("L8", "Kairos Lab runs without errors", "warn", [{"key": k, "what": v} for k, v in sorted(sid_err.items())] +
        [{"key": "other", "what": e[:160]} for e in errs if not re.match(r"^[A-Za-z0-9:_\-]+(@\S*)?\s", e)][:10], "0 errors",
        "Same bug class as L3 for strategies that have not won yet - fix before one of them wins.")
    # L6 registry verdict not read by the gate
    rows = list(csv.DictReader(open(REG, encoding="utf-8"))) if os.path.exists(REG) else []
    judged = {}
    for r in rows:
        v = (r.get("verdict") or "").upper()
        if v and not v.startswith("QUEUED"):
            m0 = re.match(r"\s*(S\d{6}-\d+|[A-Z]{1,3}\d{1,4})\b", r.get("idea") or "")   # 24 Nov: the row's OWN id only - a
            if m0:                                                                          # Regime Gate row naming X632_proxy is not X632's verdict
                judged.setdefault(m0.group(1), r.get("verdict"))
    unread = []
    for x in T:
        if x.get("src") == "lab" and str(x.get("backtest") or "").startswith("Not Judged"):
            m = re.match(r"(S\d{6}-\d+|[A-Z]{1,3}\d{1,4})", str(x.get("sid")))
            if m and m.group(1) in judged:
                unread.append({"key": x["sid"], "what": f'registry says {judged[m.group(1)][:40]} for {m.group(1)}, Lab shows Not Judged'})
    add("L6", "Every registry verdict reaches the Lab", "critical", unread, "none",
        "The gate cannot parse that registry row (id format, prefix words). Fix app/fwdgate.py.")
    # L7 researcher batches not registered
    reg = _j(os.path.join(LAB, "specs.json"), {})
    have = {os.path.normpath(b.get("dir", "")).split(os.sep)[-1] for b in reg.get("batches", [])}
    unreg = []
    for d in sorted(glob.glob(os.path.join(MB, "experiments", "*"))):
        nm = os.path.basename(d)
        if os.path.isdir(d) and nm not in have and os.path.exists(os.path.join(d, "engine_rb.py")) and glob.glob(os.path.join(d, "specs*.py")):
            unreg.append({"key": nm, "what": "engine_rb batch not in fwdlab/specs.json - its setups never forward-test"})
    add("L7", "Every researcher batch is registered in the Lab", "warn", unreg, "none",
        "Register the batch in fwdlab/specs.json, or add it to leakaudit/ignore.json with the reason (e.g. a one-off test copy).")
    # L9 quiet winners
    quiet = []
    for x in W:
        if x["state"] != "running" or x["trades"]:
            continue
        lab = [t for t in T if str(t.get("sid", "")).startswith(x["key"]) and t.get("status") in ("Forward", "Watch")]
        mk = [m for t in lab for m in (t.get("markets") or [])]
        if not mk or any(str(m).startswith("BOOK_") or "1w" in str(m) for m in mk):
            continue
        try:
            days = (_now().date() - _dt.date.fromisoformat(x["date"][:10])).days
        except Exception:
            continue
        if days >= 10:
            quiet.append({"key": x["key"], "what": f'{x["name"][:60]} - 0 forward trades in {days} days on {", ".join(sorted(set(map(str, mk)))[:3])}'})
    add("L9", "Running winners are taking trades", "warn", quiet, "none",
        "Rare rules can be quiet; check that its signal can fire on live bars (same inputs as the backtest).")
    # L11 Strategy Library complete (2026-11-22): every standing winner and every Lab graduate has a Library entry
    lib = _j(os.path.join(ROOT, "data_store", "strategy_library", "library.json"), {})
    LS = lib.get("strategies") or {}
    names = [str(e.get("idea") or e.get("name") or "")[:60].lower() for e in LS.values()]
    # 24 Nov (RULEBOOK: Library = write-ups of strategies in the Kairos Book only): every Kairos Book strategy has a Library entry
    book = (_j(os.path.join(ROOT, "data_store", "livedesk", "aidesk", "books.json"), {}).get("add") or {})
    lib_rules = {r for e in LS.values() for r in (e.get("live_rules") or [])} | {str(k).lower() for k in LS}
    miss = [{"key": r, "what": f'Kairos Book strategy {r} has no Strategy Library entry'} for r in sorted(book) if r.lower() not in lib_rules]
    add("L11", "Every Kairos Book strategy is in the Strategy Library", "warn", miss, f"{len(book)} in the Kairos Book, {len(LS)} Library entries",
        "Rebuild the Library (MASTER_BACKTESTER/tools/strategy_library/build.py); a graduate needs its Library entry written by the daily Library agent.")
    # L12 qualified strategies whose live paper rule has never traded (2026-11-22: 6 of 7 had 0 trades)
    import csv as _csv
    seen = {}
    try:
        for r in _csv.DictReader(open(os.path.join(ROOT, "data_store", "livedesk", "trade_log.csv"), encoding="utf-8")):
            seen[r.get("rule")] = seen.get(r.get("rule"), 0) + 1
    except Exception:
        pass
    quietq = []
    for e in LS.values():
        if e.get("status") != "Qualified":
            continue
        rules = e.get("live_rules") or []
        try:
            days = (_now().date() - _dt.date.fromisoformat(str(e.get("live_since"))[:10])).days
        except Exception:
            days = None
        if rules and not any(r in book for r in rules):
            continue                                       # 24 Nov: only strategies in the Kairos Book (the rest are in Forward Test)
        if rules and not any(seen.get(r) for r in rules) and days is not None and days >= 7:
            quietq.append({"key": e.get("id"), "what": f'{e.get("name")} - live rule {", ".join(rules)} has 0 paper trades in {days} days (live since {e.get("live_since")})'})
    add("L12", "Every Kairos Book strategy is trading on paper", "warn", quietq, "all qualified rules have trades",
        "Open the rule's own log (data_store/livedesk/<rule>/state.json 'log'): a regime gate blocking it is fine; no signals at all, or signals with no trade, is a bug.")
    # L10 researcher activity
    ra = (time.time() - os.path.getmtime(REG)) / 3600 if os.path.exists(REG) else 99
    add("L10", "The Researcher agents are running", "warn", [] if ra < 3 else [{"key": "registry", "what": f"registry.csv last written {ra:.1f} h ago"}],
        f"registry written {ra * 60:.0f} min ago", "Check the scheduled Researcher A / B runs.")

    # L13 (22 Nov, Nikhil: "keep one way to keep the code"): the code that runs must be the code that was tested.
    # a) a running strategy whose signal code changed after the Lab first ran it; b) a batch still carrying its own engine copy.
    FP = _j(os.path.join(LAB, "fingerprints.json"), {})
    run_ids = {w.get("k") for w in W if w.get("state") == "running"}
    drift = [{"key": sid, "what": f"code {v.get('code')} -> {v.get('now_code')} (first run {v.get('first')})"
              + ("  [running winner]" if sid.split("@")[0] in run_ids else "")}
             for sid, v in sorted(FP.items()) if v.get("now_code") and v.get("now_code") != v.get("code")]
    eng = []
    try:
        U = _j(os.path.join(MB, "experiments", "_stale_engine_copies", "verify_report.json"), {})
        for r in (U.get("batches") or {}).values():
            if r.get("state") == "DIFFERENT":
                eng.append({"key": r.get("id"), "what": f"{r.get('dir')}: own engine gives different trades than the shared engine - kept on its copy"})
        for k in U.get("kept_own_copy") or []:
            if "unknown" in str(k.get("copy")):
                eng.append({"key": k.get("dir"), "what": f"own engine copy ({k.get('copy')}) - not the shared engine"})
    except Exception:
        pass
    add("L13", "The code that runs is the code that was tested", "warn", drift + eng,
        f"{len(FP)} strategies fingerprinted, one shared engine",
        "A changed strategy is a new strategy: give it a new id and re-test it. Batches must use MASTER_BACKTESTER/engine/rb.py.")

    # L14 (22 Nov, Nikhil: "crypto runs 24/7 and nothing runs"): Kairos can only trade while the app runs. Kairos Watch writes a line
    # every minute it runs (data_store/livedesk/aidesk/watch/<day>.jsonl) - any gap over 30 min in the last 7 days = the app was off.
    gaps = []
    try:
        import glob as _g
        ts = set()
        for f in sorted(_g.glob(os.path.join(ROOT, "data_store", "livedesk", "aidesk", "watch", "*.jsonl")))[-8:]:
            for line in open(f):
                try:
                    j = json.loads(line); t = str(j.get("t") or j.get("at") or "")[:16]
                    if len(t) == 16:
                        ts.add(t)
                except Exception:
                    pass
        now = _now().replace(tzinfo=None)
        T = sorted(_dt.datetime.strptime(t, "%Y-%m-%d %H:%M") for t in ts)
        T = [t for t in T if t >= now - _dt.timedelta(days=7)] + [now]
        for x, y in zip(T, T[1:]):
            h = (y - x).total_seconds() / 3600
            if h > 0.6:                     # 24 Nov: Kairos Watch also writes a full snapshot every 30 min - a 30-31 min gap is not "off"
                gaps.append({"key": x.strftime("%Y-%m-%d %H:%M"), "what": f"off {h:.1f} h: {x:%a %d %b %H:%M} -> {y:%a %d %b %H:%M} IST (no crypto signal could be taken)"})
    except Exception:
        pass
    # L15 (24 Nov): a Lab batch that reads data from a sandbox path (~/mnt/...) runs fine in the research sandbox and fails on the Mac
    # (X289 DOGE / LINK, 24 Nov). Paths must be ~/Documents/... or relative to the batch folder.
    badp = []
    for f in sorted(glob.glob(os.path.join(MB, "experiments", "*", "specs*.py"))):
        try:
            t = open(f, encoding="utf-8", errors="ignore").read()
        except Exception:
            continue
        for m in re.finditer(r'expanduser\("~/mnt/[^"]+"\)', t):
            if "~/Documents/" not in t[m.end():m.end() + 160]:
                badp.append({"key": os.path.basename(os.path.dirname(f)), "what": f"{os.path.basename(f)} reads {m.group(0)[12:70]} - a sandbox path the Mac does not have"})
                break
    add("L15", "Lab batches read data from paths that exist on the Mac", "warn", badp, "no sandbox (~/mnt) paths",
        "Use ~/Documents/... or a path relative to the batch folder.")
    # L16 (24 Nov, Nikhil: "how can we audit the calculations - important decisions depend on it"): the Backtest numbers
    # audit (MASTER_BACKTESTER/tools/numbers_audit.py: golden tests, independent recompute, sanity rules) must be clean and current
    na = []
    try:
        A = _j(os.path.join(MB, "experiments", "market_scorecard", "numbers_audit.json"), {})
        scp = os.path.join(MB, "experiments", "market_scorecard", "scorecard.json")
        nap = os.path.join(MB, "experiments", "market_scorecard", "numbers_audit.json")
        if not A:
            na.append({"key": "missing", "what": "the numbers audit has never run (python3 tools/numbers_audit.py)"})
        else:
            if os.path.exists(scp) and os.path.getmtime(nap) + 600 < os.path.getmtime(scp):
                na.append({"key": "stale", "what": f"numbers audit {A.get('at')} is older than the Backtest results - run tools/numbers_audit.py"})
            for g in (A.get("golden") or {}).get("failed") or []:
                na.append({"key": "golden:" + g["test"][:40], "what": f"golden test failed: {g['test']} - got {g['got']}, expected {g['want']}"})
            for m in (A.get("recompute") or {}).get("mismatches") or []:
                na.append({"key": f"{m['where']}|{m['column']}", "what": f"{m['where']} {m['column']}: page {m['page']}, independent {m['independent']}"})
            for z in A.get("sanity") or []:
                na.append({"key": "sanity:" + str(z["key"]), "what": z["what"]})
    except Exception as e:
        na.append({"key": "error", "what": f"numbers audit unreadable: {e}"[:150]})
    ok_txt = "clean"
    try:
        ok_txt = (f"{A['golden']['passed']}/{A['golden']['total']} golden tests, {A['recompute']['rows_checked']} rows + "
                  f"{A['recompute']['strategies_checked']} strategies recomputed independently, 0 differences ({A.get('at')})")
    except Exception:
        pass
    add("L16", "Backtest numbers pass the independent audit", "critical", na, ok_txt,
        "A golden test failing = the scorecard maths changed; a mismatch = a column is calculated wrongly; a sanity hit = an impossible value. Do not act on those numbers until fixed.")
    # L17 (29 Nov): open files - "[Errno 24] Too many open files" on 27-28 Nov wiped the Lab's specs / trade store and hung the app
    fdi, fsev = [], "warn"
    try:
        import fdguard as _fg
        last, grow = _fg.check()
        if last:
            use = last["open"] / max(1, last.get("limit") or 256)
            if use >= 0.8:
                fsev = "critical"
            if use >= 0.5 or (grow or 0) > 20:
                fdi.append({"key": last["at"], "what": f'{last["open"]} files open of {last.get("limit")} allowed'
                                                       + (f', growing {grow} an hour' if grow else "") + f' ({last.get("kinds")})'})
        else:
            fdi.append({"key": "missing", "what": "no open-file log yet (app/fdguard.py writes one every 10 min)"})
            fsev = "warn"
    except Exception as e:
        fdi.append({"key": "error", "what": str(e)[:150]})
    add("L17", "The app is not running out of open files", fsev, fdi, "under half the limit and not growing",
        "Many open files = a leak (sockets / files not closed). Look at data_store/livedesk/fdlog.jsonl (kinds over time) and restart the app if it nears the limit.")
    # L18 (29 Nov, Nikhil: "how do I verify every strategy which gets shortlisted is in backtesting page")
    cov, c = [], {}
    try:
        import importlib as _il, sys as _s2
        SV = _s2.modules.get("scoreview") or _il.import_module("scoreview")
        v = SV.api() or {}
        c = v.get("coverage") or {}
        # 29 Nov (Nikhil: "all are important and no leaks is expected .. very important"): EVERY missing idea is listed (no grace
        # period); critical once it has waited the grace days (or at once when its trades exist but cannot be read / are too few).
        bad_now = ("no_trades", "too_few", "money_format", "not_read", "unreadable")
        G18 = (c.get("groups") or {}).get("gap") or []
        cov = [{"key": x["key"], "what": f'{x["name"][:60]} - shortlisted {x["date"]} ({x.get("age_days")} d) - {x.get("diagnosis") or x["why"]}',
                "late": (x.get("age_days") or 0) >= c.get("gap_days", 2) or x.get("code") in bad_now} for x in G18]
        sev18 = "critical" if any(x["late"] for x in cov) else "warn"
        if not c:
            cov, sev18 = [{"key": "coverage", "what": "the coverage check did not run (Backtest page data missing)"}], "critical"
    except Exception as e:
        cov, sev18 = [{"key": "error", "what": str(e)[:150]}], "critical"
    add("L18", "Every shortlisted strategy reaches the Backtest page", sev18, cov,
        "every shortlisted idea (research registry + Kairos Lab setups without a backtest) is on the Backtest page",
        "The Researcher writes its trades (experiments/<run>/out/<ID>_trades.csv or data/idea_trades/<ID>.json) so the Backtest page can score it; "
        "an idea waiting for data or rules is not counted here. Full list: Backtest page -> Coverage.")
    # L20 (29 Nov): every strategy that is FORWARD-TESTED (Kairos Lab / dashboard paper rule) has a backtest. These wait for code
    # or data (dashboard rules with no full-history port, option / tick strategies) - not lost, but not judged either.
    l20 = []
    try:
        for x in (c.get("groups") or {}).get("waiting") or []:
            if str(x.get("key", "")).startswith(("DR", "FT")) and ("backtest code" in x.get("why", "") or "tick" in x.get("why", "")):
                l20.append({"key": x["key"], "what": f'{x["name"][:70]} - {x["why"]}'})
    except Exception as e:
        l20.append({"key": "error", "what": str(e)[:150]})
    add("L20", "Every forward-tested strategy has a backtest", "warn", l20, "every paper rule / Lab setup has a full-history backtest",
        "Port the paper rule's live code to a full-history backtest (MASTER_BACKTESTER rules) or get the option / tick history it needs; "
        "until then it paper-trades without a Backtest verdict.")
    # L19 (29 Nov): the Backtest builder itself is running - if it stops, new ideas silently never reach the page
    l19 = []
    try:
        scp = os.path.join(MB, "experiments", "market_scorecard", "scorecard.json")
        age_h = (time.time() - os.path.getmtime(scp)) / 3600 if os.path.exists(scp) else None
        pend = (_j(scp, {}) or {}).get("pending") if age_h is not None and age_h < 48 else None
        if age_h is None or age_h > 8:
            l19.append({"key": "stale", "what": "Backtest page last rebuilt " + (f"{age_h:.1f} h ago" if age_h is not None else "never") + " (it should rebuild at least every 6 h)"})
        if pend:
            l19.append({"key": "pending", "what": f"{pend} ideas still waiting to be scored in the last rebuild (it works in chunks; should reach 0)"})
    except Exception as e:
        l19.append({"key": "error", "what": str(e)[:150]})
    add("L19", "The Backtest builder is running and up to date", "critical" if any(x["key"] in ("stale", "error") for x in l19) else "warn", l19,
        "rebuilt in the last 8 h, nothing left to score",
        "The app rebuilds the Backtest page when new trades arrive (app/scoreview.py -> MASTER_BACKTESTER/tools/market_scorecard.py). Keep the app open; if it stays stale, see experiments/market_scorecard/run.log.")
    off = sum(float(g["what"].split()[1]) for g in gaps)
    add("L14", "Kairos was running (crypto trades 24/7)", "warn", gaps[-20:],
        "no gap over 36 min in the last 7 days",
        f"{off:.0f} h off in the last 7 days. Keep the Mac awake and the app open (Mac sleep stops Kairos).")

    crit = sum(c["count"] for c in checks if c["severity"] == "critical")
    warn = sum(c["count"] for c in checks if c["severity"] == "warn")
    res = {"ok": True, "at": _now().strftime("%Y-%m-%d %H:%M:%S"), "critical": crit, "warn": warn,
           "status": "LEAK" if crit else "WATCH" if warn else "CLEAN", "checks": checks,
           "winners": wc.get("counts"), "rule": "A Backtest Passed strategy must never stop silently on its way to Forward Test and the Kairos Book."}
    json.dump(res, open(os.path.join(OUT, "latest.json.tmp"), "w"), indent=1)
    os.replace(os.path.join(OUT, "latest.json.tmp"), os.path.join(OUT, "latest.json"))
    sig = {c["id"]: sorted(i["key"] for i in c["items"]) for c in checks if c["severity"] != "ok"}
    hist = os.path.join(OUT, "history.jsonl")
    last = _C.get("sig")
    if last != sig or time.time() - _C.get("hist_t", 0) > 6 * 3600:    # log every change, and a heartbeat every 6 h
        new = {k: [i for i in v if i not in (last or {}).get(k, [])] for k, v in sig.items()}
        with open(hist, "a") as f:
            f.write(json.dumps({"at": res["at"], "status": res["status"], "critical": crit, "warn": warn,
                                "new": {k: v for k, v in new.items() if v}, "open": sig}) + "\n")
        _C["sig"] = sig; _C["hist_t"] = time.time()
    _C["res"] = res; _C["t"] = time.time()
    return res


def tick(summary=None, wc=None, force=False):
    """Called at the end of every Kairos Lab run; does the work at most every 15 min."""
    if not force and _C.get("res") and time.time() - _C["t"] < EVERY:
        return _C["res"]
    return run(summary, wc)


def latest() -> dict:
    r = _j(os.path.join(OUT, "latest.json"), None)
    if not r:
        return run()
    hist = []
    try:
        with open(os.path.join(OUT, "history.jsonl")) as f:
            hist = [json.loads(x) for x in f.readlines()[-40:]]
    except Exception:
        pass
    return {**r, "history": hist[::-1]}


if __name__ == "__main__":
    r = run()
    print(r["status"], "critical", r["critical"], "warn", r["warn"])
    for c in r["checks"]:
        print(f'{c["id"]:4} {c["severity"]:8} {c["count"]:3}  {c["name"]}')
        for i in c["items"][:6]:
            print("        ", i["key"], "-", i["what"][:110])
