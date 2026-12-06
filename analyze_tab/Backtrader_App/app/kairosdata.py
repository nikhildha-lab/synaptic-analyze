"""
KAIROS DATA FETCHER - keeps the backtest data fresh and tells the researcher when new data arrives
(2026-11-22, Nikhil: "fetch whatever is possible and push to relevant strategies .. tune Kairos to scan the data regularly to fetch
relevant data for backtesting").  List of what is missing and why: claude/kairos-waiting-for-data-2026-11-22.md.

Runs inside the Market Pulse app (this Mac has normal internet; Claude's sandbox does not). Its own background thread checks the
schedule every 30 s and starts the download scripts in MASTER_BACKTESTER/data as separate processes, one at a time (the pre-open
snapshot may run beside another job because its time is fixed). Every script is resumable and safe to re-run.

When a job finishes and the files it writes have changed, it "pushes" the news to the research queue (app/agents/registry.csv,
same lock file as the researchers): every QUEUED row that waits for that data gets " · data ready <date> (<job>)" added to its
notes, so the hourly researcher re-tests it. Rows for strategies that were not yet in the queue are added once (QUEUED (data)).

Paper / research only. Nothing here trades or changes a rule. Status: data_store/aidesk/datafetch/status.json and the API group
"_kdata" (regimeboard detail route): sym="run:<job>" starts a job now.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MB = os.path.expanduser(os.environ.get("MASTER_BACKTESTER", "~/Documents/MASTER_BACKTESTER"))
DATA = os.path.join(MB, "data")
OUT = os.path.join(ROOT, "data_store", "aidesk", "datafetch")
LOGS = os.path.join(OUT, "logs")
STATE_F = os.path.join(OUT, "state.json")
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
REG_LOCK = os.path.join(ROOT, "app", "agents", "registry.lock")
IST = timezone(timedelta(hours=5, minutes=30))
LOOP = 30
G: dict = globals().get("G") or {"gen": 0, "thread": None}
G["gen"] += 1

# when: ("daily", "HH:MM", weekdays) | ("weekly", "HH:MM", weekday) | ("once", "HH:MM", weekdays)
JOBS = [
    dict(id="nse_preopen", title="NSE Pre-Open Prices (all stocks)", cmd=["fetch_nse_preopen.py"], when=("daily", ["09:05", "09:09"], [0, 1, 2, 3, 4]),
         timeout=240, out=["nse_preopen"], side=True,
         unlocks=["India Gap Fade at the open"]),
    dict(id="nse_equities", title="NSE Stocks Daily, All Incl. Delisted (bhavcopy 2005 ->)", cmd=["fetch_missing_data.py", "equities"],
         when=("daily", ["19:00"], [0, 1, 2, 3, 4]), timeout=4 * 3600, out=["nse_bhav_eq"],
         unlocks=["Nifty 500 Industry Rotation - NSE point-in-time", "N500 Momentum 12-1 - NSE point-in-time", "ML stock ranker",
                  "Confirm X338", "Confirm X392", "Confirm X570", "Nifty 500 Sector Basket - NSE point-in-time",
                  "200 EMA Breakout + 10-ATR trail - NSE point-in-time", "Kuber AI Trend Navigator - NSE point-in-time",
                  "All-Time High + 10-ATR trail - full test"]),
    dict(id="index_members", title="Nifty Index Member Lists (weekly snapshot)", cmd=["fetch_index_members.py"], when=("weekly", ["10:00"], 5),
         timeout=600, out=["index_members"],
         unlocks=["Nifty 500 Industry Rotation - NSE point-in-time", "N500 Momentum 12-1 - NSE point-in-time",
                  "Nifty 500 Sector Basket - NSE point-in-time"]),
    dict(id="nse_results", title="NSE Results Dates (board meetings)", cmd=["fetch_missing_data.py", "nse_results"], when=("weekly", ["11:00"], 5),
         timeout=3600, out=["nse_events"], unlocks=["PEAD India", "Kuber Stock Twin - point-in-time fundamentals"]),
    dict(id="nse_fund_pilot", title="NSE Fundamentals XBRL - Pilot 20 Stocks", cmd=["nse_fundamentals/fetch_nse_fundamentals.py", "pilot"],
         when=("once", ["13:00"], [5, 6]), timeout=3 * 3600, out=["nse_fundamentals/raw"],
         unlocks=["Kuber Stock Twin - point-in-time fundamentals"]),
    # 2026-11-22 23:40 (Nikhil: "fetch from binance"): gold 1-minute klines -> 5m..1d bars for the P / b volume-profile test
    dict(id="binance_gold", title="Binance Gold 1-Minute (XAUUSDT perp, PAXG perp + spot)", cmd=["fetch_binance_gold.py"],
         when=("daily", ["07:00"], list(range(7))), timeout=2 * 3600, out=["binance_gold"],
         unlocks=["S261122-15 Gold P / b Volume-Profile Failure"]),
    # 2026-11-22 (Nikhil: "go"): full NSE fundamentals after the pilot passed. ~1,320 stocks incl. past members; ~2-3 days of runs.
    dict(id="nse_fund_probe", title="NSE Fundamentals - Test 2025+ Results Source", cmd=["nse_fundamentals/fetch_nse_fundamentals_full.py", "probe"],
         when=("once", ["00:00"], list(range(7))), timeout=1200, out=["nse_fundamentals/raw/probe"],
         unlocks=["Kuber Stock Twin - point-in-time fundamentals"]),
    dict(id="nse_fund_full", title="NSE Fundamentals XBRL - All ~1,320 Stocks (resumes)", cmd=["nse_fundamentals/fetch_nse_fundamentals_full.py"],
         env={"RUN_MINUTES": "230"}, when=("daily", ["14:00", "20:30", "01:00"], list(range(7))), timeout=4 * 3600 + 900,
         out=["nse_fundamentals/raw/xbrl"], unlocks=["Kuber Stock Twin - point-in-time fundamentals", "PEAD India"]),
    dict(id="nse_fund_parse", title="NSE Fundamentals - Build Point-In-Time Table", cmd=["nse_fundamentals/parse_nse_xbrl.py"],
         when=("daily", ["05:45"], list(range(7))), timeout=1800, out=["nse_fundamentals/fundamentals_pit.csv"],
         unlocks=["Kuber Stock Twin - point-in-time fundamentals", "PEAD India"]),
    dict(id="options_hist", title="Nifty / Bank Nifty Option Chains Back To 2007", cmd=["fetch_options_data.py"], env={"YEARS": "19"},
         when=("weekly", ["10:30"], 6), timeout=5 * 3600, out=["options"],
         unlocks=["Weekly strangle / short-vol rules - crash test"]),
    dict(id="crypto_more", title="30 More Crypto Coins Daily (incl. faded)", cmd=["fetch_missing_data.py", "crypto"], when=("daily", ["06:00"], list(range(7))),
         timeout=3600, out=["crypto_more"],
         unlocks=["X100 Crypto 4H Volume Capitulation", "Confirm X172", "X581 cross-coin test", "EMA PB on non-major coins"]),
    dict(id="binance_metrics", title="Binance Derivatives Metrics (OI, long / short, taker) 20 Coins", cmd=["fetch_binance_metrics.py"],
         when=("daily", ["06:30"], list(range(7))), timeout=3 * 3600, out=["binance_metrics"],
         unlocks=["X05 Crypto Retail Crowding Fade", "X618 Crypto Cross-Sectional Open-Interest", "Crypto derivatives metrics - longer history"]),
]
JOB = {j["id"]: j for j in JOBS}

SEED = [   # rows from kairos-waiting-for-data-2026-11-22.md that were not in the research queue yet (added once)
    ("Nifty 500 Sector Basket - NSE point-in-time check", "Nifty 500", "yes", "PROVISIONAL 31 %/yr on today's list; re-run on members as they were (nse_equities + index_members)", "FINDINGS_n500_sector_basket.md"),
    ("200 EMA Breakout + 10-ATR trail - NSE point-in-time check", "Nifty 500 / 100 / Midcap / Smallcap", "yes", "PROVISIONAL; beats random buys on today's members only", "FINDINGS_ema200_pullback.md"),
    ("Kuber AI Trend Navigator - NSE point-in-time check", "Nifty 500", "yes", "PROVISIONAL (5-close switch); today's Nifty 500", "FINDINGS_ai_trend_tuning_2026_11_15.md"),
    ("All-Time High + 10-ATR trail - full test with point-in-time list", "Nifty 500", "no", "LEAD only (Sharpe 1.28 vs 1.16 on the survivor list)", "ath-10atr-trail-2026-11-13.md"),
    ("Kuber Stock Twin - point-in-time fundamentals re-test", "Nifty 500", "yes", "Twin used 68 hand-picked stocks + Screener data; needs NSE XBRL results with filing dates", "FINDINGS_windows_2y4y_2026_11_15.md"),
    ("PEAD India (post-results drift)", "Nifty 500", "no", "needs results dates + results surprise (nse_results, NSE XBRL)", "kairos-waiting-for-data-2026-11-22.md"),
    ("India Gap Fade at the open - tradeable price check (pre-open)", "Nifty 500 stocks", "yes", "UNVERIFIED +1.2 %/trade on daily data; record pre-open prices 2-3 months, then test entries a trader could make", "FINDINGS_academia_papers.md"),
    ("Weekly strangle / short-vol rules - crash test on option chains before Oct 2023", "Nifty BankNifty options", "yes", "never seen 2008 / 2020; options_hist backfills chains to 2007", "kairos-waiting-for-data-2026-11-22.md"),
    ("EMA PB on non-major coins - longer alt history", "top-20 alts", "yes", "only 4 of 21 coins had 5-min history; crypto_more adds daily for faded coins", "FINDINGS_emapb_all_versions.md"),
    ("Crypto derivatives metrics - longer history (X129 / X437 / X162)", "BTC ETH SOL + alts", "yes", "37-90 days of metrics on disk; binance_metrics backfills from Dec 2021", "kairos-waiting-for-data-2026-11-22.md"),
]

def _now():
    return datetime.now(IST)

def _jl(p, d):
    try:
        return json.load(open(p))
    except Exception:
        return d

S: dict = globals().get("S") or {}
if not S:
    S.update(_jl(STATE_F, {}) or {})
S.setdefault("jobs", {}); S.setdefault("running", {}); S.setdefault("events", []); S.setdefault("seeded", False); S.setdefault("queue", [])
KICKOFF = ["index_members", "crypto_more", "binance_metrics", "nse_results", "nse_fund_pilot", "nse_equities", "options_hist"]   # first start: everything once, short jobs first

def _save():
    os.makedirs(OUT, exist_ok=True)
    tmp = STATE_F + ".tmp"
    json.dump(S, open(tmp, "w"), indent=1, default=str); os.replace(tmp, STATE_F)

def _sig(job):
    n = size = 0
    for rel in job["out"]:
        p = os.path.join(DATA, rel)
        if os.path.isfile(p):
            n += 1; size += os.path.getsize(p); continue
        for dp, _, fs in os.walk(p):
            for f in fs:
                try:
                    size += os.path.getsize(os.path.join(dp, f)); n += 1
                except OSError:
                    pass
    return [n, size]

def _due(job, now):
    kind, times, days = job["when"]; st = S["jobs"].get(job["id"], {})
    if kind == "once" and st.get("done"):
        return None
    today = now.strftime("%Y-%m-%d"); hm = now.strftime("%H:%M")
    if kind == "weekly":
        last = st.get("last_ok_day")
        overdue = (not last) or (now.date() - datetime.strptime(last, "%Y-%m-%d").date()).days >= 8
        if (now.weekday() == days or overdue) and hm >= times[0] and last != today and st.get("last_try_day") != today:
            return times[0]
        return None
    if now.weekday() not in days:
        return None
    for t in times:                                   # each slot once a day; a missed slot still runs later the same day
        tag = f"{today} {t}"
        if hm >= t and tag not in st.get("slots", []):
            if job.get("side") and hm > (datetime.strptime(t, "%H:%M") + timedelta(minutes=6)).strftime("%H:%M"):
                st.setdefault("slots", []).append(tag); S["jobs"][job["id"]] = st; continue   # pre-open snapshot is useless late
            return t
    return None

def _start(job, slot, manual=False):
    os.makedirs(LOGS, exist_ok=True)
    now = _now(); st = S["jobs"].setdefault(job["id"], {})
    logf = os.path.join(LOGS, f"{job['id']}_{now.strftime('%Y%m%d_%H%M')}.txt")
    env = {**os.environ, **job.get("env", {})}
    cmd = [sys.executable, "-u", os.path.join(DATA, job["cmd"][0])] + job["cmd"][1:]
    cwd = os.path.dirname(os.path.join(DATA, job["cmd"][0]))
    fh = open(logf, "w")
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT)
    S["running"][job["id"]] = {"pid": p.pid, "start": now.isoformat(), "log": logf, "sig0": _sig(job), "slot": slot, "manual": manual}
    st["last_try_day"] = now.strftime("%Y-%m-%d")
    if slot:
        st.setdefault("slots", []).append(f"{now.strftime('%Y-%m-%d')} {slot}"); st["slots"] = st["slots"][-20:]
    G.setdefault("procs", {})[job["id"]] = (p, fh)
    _save()

def _tail(path, n=6):
    try:
        return [l.rstrip() for l in open(path, errors="ignore").readlines()[-n:]]
    except Exception:
        return []

def _finish(jid, code, timed_out=False):
    job = JOB[jid]; run = S["running"].pop(jid, {}); st = S["jobs"].setdefault(jid, {})
    sig1 = _sig(job); changed = sig1 != run.get("sig0")
    now = _now()
    st.update(last_end=now.isoformat(), last_code=code, last_log=run.get("log"), last_tail=_tail(run.get("log")), timed_out=timed_out,
              files=sig1[0], bytes=sig1[1])
    ok = (code == 0) and not timed_out
    if ok:
        st["last_ok_day"] = now.strftime("%Y-%m-%d")
        if job["when"][0] == "once" and any("ALL DONE" in l for l in st["last_tail"]):
            st["done"] = True
    if changed:
        st["last_new_data"] = now.isoformat()
        pushed = _push(job, now)
        S["events"].append({"at": now.isoformat(), "job": jid, "msg": f"new data ({sig1[0]} files, {round(sig1[1] / 1e6, 1)} MB); queue rows marked: {pushed}"})
    else:
        S["events"].append({"at": now.isoformat(), "job": jid, "msg": "no new data" + ("" if ok else f" (exit {code}{', timed out' if timed_out else ''})")})
    S["events"] = S["events"][-200:]
    _save()

# -------------------------------------------------------------- research queue (app/agents/registry.csv)
def _lock():
    for _ in range(30):
        s = open(REG_LOCK).read() if os.path.exists(REG_LOCK) else "free"
        if s.startswith("held by") and "held by K" not in s and time.time() - os.path.getmtime(REG_LOCK) < 300:
            time.sleep(5); continue
        open(REG_LOCK, "w").write("held by K (kairosdata) " + _now().strftime("%Y-%m-%d %H:%M IST")); return True
    return False

def _unlock():
    open(REG_LOCK, "w").write("free " + _now().strftime("%Y-%m-%d %H:%M IST"))

def _rw(fn):
    if not os.path.exists(REG) or not _lock():
        return 0
    try:
        rows = list(csv.reader(open(REG)))
        n = fn(rows)
        assert all(len(r) == 9 for r in rows)
        tmp = REG + ".tmp"
        csv.writer(open(tmp, "w", newline="")).writerows(rows); os.replace(tmp, REG)
        return n
    finally:
        _unlock()

def _seed():
    if S.get("seeded"):
        return
    def f(rows):
        have = {r[1] for r in rows}; n = 0
        for idea, mkt, frozen, notes, findings in SEED:
            if idea not in have:
                rows.append([_now().strftime("%Y-%m-%d"), idea, "kairos-waiting-for-data-2026-11-22.md", mkt, frozen, "QUEUED (data)", "",
                             notes + " · waiting for data (Kairos Data Fetcher)", findings]); n += 1
        return n
    n = _rw(f)
    S["seeded"] = True; S["events"].append({"at": _now().isoformat(), "job": "-", "msg": f"research queue: {n} waiting-for-data rows added"}); _save()

def _push(job, now):
    tag = f" · data ready {now.strftime('%Y-%m-%d')} ({job['id']})"
    def f(rows):
        n = 0
        for r in rows[1:]:
            if r[5].startswith("QUEUED") and any(r[1].startswith(u) for u in job["unlocks"]) and tag not in r[7]:
                r[7] = r[7] + tag; n += 1
        return n
    try:
        return _rw(f)
    except Exception as e:
        S["events"].append({"at": now.isoformat(), "job": job["id"], "msg": f"queue update failed: {e}"[:200]}); return 0

# -------------------------------------------------------------- loop
def _pass():
    now = _now()
    for jid, (p, fh) in list(G.get("procs", {}).items()):
        code = p.poll(); run = S["running"].get(jid, {})
        too_long = run and (now - datetime.fromisoformat(run["start"])).total_seconds() > JOB[jid]["timeout"]
        if code is None and too_long:
            p.terminate(); time.sleep(3)
            if p.poll() is None:
                p.kill(); time.sleep(1)
            code = p.poll() if p.poll() is not None else -9
        if code is not None:
            fh.close(); G["procs"].pop(jid, None); _finish(jid, code, timed_out=bool(too_long))
    for jid in list(S["running"]):                     # a run left over from before an app restart
        if jid not in G.get("procs", {}):
            S["running"].pop(jid, None); S["events"].append({"at": now.isoformat(), "job": jid, "msg": "interrupted by an app restart; will run again"})
    busy = any(not JOB[j].get("side") for j in G.get("procs", {}))
    if not busy and S["queue"]:                        # manual / kickoff runs, one at a time
        jid = S["queue"].pop(0)
        if jid in JOB and jid not in G.get("procs", {}) and not S["jobs"].get(jid, {}).get("done"):
            _start(JOB[jid], None, manual=True); busy = True
    for job in JOBS:
        if job["id"] in G.get("procs", {}):
            continue
        slot = _due(job, now)
        if slot and (job.get("side") or not busy):
            _start(job, slot); busy = busy or not job.get("side")
    S["at"] = now.isoformat(); _save()

def _loop(gen):
    try:
        _seed()
    except Exception as e:
        S["err"] = f"seed: {e}"[:200]
    if not S.get("kicked"):                            # first start: fetch everything possible once, then follow the schedule
        S["queue"] = [j for j in KICKOFF if j not in S["queue"]] + S["queue"]; S["kicked"] = _now().isoformat()
        S["events"].append({"at": _now().isoformat(), "job": "-", "msg": "first start: every download queued once"}); _save()
    while True:
        m = sys.modules.get(__name__)
        if m is None or getattr(m, "G", {}).get("gen") != gen:
            return                                     # a newer copy of this module took over
        try:
            m._pass(); S["err"] = None
        except Exception as e:
            S["err"] = f"{type(e).__name__}: {e}"[:200]
        time.sleep(LOOP)

def tick(force=False):
    t = G.get("thread")
    if t is None or not t.is_alive() or G.get("thread_gen") != G["gen"]:
        G["thread_gen"] = G["gen"]
        G["thread"] = threading.Thread(target=_loop, args=(G["gen"],), name="kairosdata", daemon=True); G["thread"].start()
    return True

def run_now(jid):
    """Start a job now, or queue it behind the job that is running (one download at a time)."""
    if jid not in JOB or jid in G.get("procs", {}) or jid in S["queue"]:
        return False
    if JOB[jid].get("side") or not any(not JOB[j].get("side") for j in G.get("procs", {})):
        _start(JOB[jid], None, manual=True)
    else:
        S["queue"].append(jid); _save()
    return True

def api():
    now = _now(); rows = []
    for j in JOBS:
        st = S["jobs"].get(j["id"], {}); run = S["running"].get(j["id"])
        kind, times, days = j["when"]
        rows.append({"id": j["id"], "title": j["title"], "schedule": f"{kind} {', '.join(times)} IST" + (f" (weekday {days})" if kind == "weekly" else ""),
                     "running": bool(run), "since": run and run["start"], "last_ok_day": st.get("last_ok_day"), "last_new_data": st.get("last_new_data"),
                     "files": st.get("files"), "mb": round((st.get("bytes") or 0) / 1e6, 1), "last_code": st.get("last_code"),
                     "done": st.get("done", False), "last_tail": st.get("last_tail", [])[-3:], "unlocks": j["unlocks"]})
    return {"at": S.get("at"), "err": S.get("err"), "queue": S["queue"], "jobs": rows, "events": S["events"][-30:][::-1], "data_dir": DATA,
            "note": "Downloads run on this Mac; new data marks the matching QUEUED rows in app/agents/registry.csv for the hourly researcher."}
