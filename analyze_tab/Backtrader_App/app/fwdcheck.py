"""FORWARD-TEST TRIGGER CHECK (2026-12-02, Nikhil: "many strategies in forward testing are not even started in last 10 days .. something
fishy .. check for all was the strategy triggered in last 10 days .. check for those which have 0 trades").

Re-runs every running Kairos Lab strategy (Lab researcher setups, research75 / classics, chart-strategy variants) on the SAME live bars
with the SAME code, but records every trade from 1 Sep 2026 instead of only from the forward start. Then, per strategy:
  - replay trades in the last 10 days, and since its own forward start
  - forward trades actually recorded in the Lab store
  - MISSED = a replay trade on/after the strategy's forward start that the Lab store does not have (would mean a recording bug)
  - last time the rule fired on live bars (so "no trades" can be told apart from "the rule just did not fire")
  - any error the runner hit for it
Uses a private copy of app/fwdlab.py (own caches, own start date) - the live Lab and its trade store are not touched.
Run by app/btjobs.py (job "fwdcheck") on the Mac, which has the network for the live bars. Writes
data_store/livedesk/btjobs/fwdcheck.json. Research data only - nothing is traded."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data_store", "livedesk", "btjobs", "fwdcheck.json")
FROM = "2026-09-01"


def main(budget=3000, frm="2026-09-01", out=None):
    global FROM, OUT
    FROM = frm
    if out:
        OUT = os.path.join(os.path.dirname(OUT), os.path.basename(out))
    t0 = time.time()
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    spec = importlib.util.spec_from_file_location("fwdlab_check", os.path.join(HERE, "fwdlab.py"))
    FC = importlib.util.module_from_spec(spec); spec.loader.exec_module(FC)
    lab_dir = FC.OUT
    real = json.load(open(os.path.join(lab_dir, "forward_trades.json")))
    summ = json.load(open(os.path.join(lab_dir, "summary.json")))
    running = {r["sid"]: r for r in summ["table"] if r.get("status") in ("Forward", "Watch")}
    # the copy records from FROM: Lab setups via its thread-local override, research75 via LAB_START, chart strategies via a
    # copy of the variants list without their own start dates
    FC.LAB_START = FROM
    FC._VERIFY.d = {"since": FROM}
    tv = json.load(open(FC.TV_FWD))
    tv_since = {}
    for v in tv.get("variants", []):
        tv_since[(v["strategy"], v["market"], v["tf"], v["variant"])] = v.get("since") or "2026-11-14"
    tmp = os.path.join(ROOT, "data_store", "livedesk", "btjobs", "_tv_forward_nosince.json")
    json.dump({**tv, "variants": [{k: x for k, x in v.items() if k != "since"} for v in tv.get("variants", [])]}, open(tmp, "w"))
    FC.TV_FWD = tmp
    retired_real = json.load(open(os.path.join(lab_dir, "retired.json"))) if os.path.exists(os.path.join(lab_dir, "retired.json")) else {}
    FG = FC._gate(); G = FG.gate(); FC._C["gate"] = G
    retired = FG.Skip(retired_real, G)
    store, errs, meta = {}, [], {}
    timing = {}
    for name, fn in (("lab", FC.run_forward), ("daily", FC.run_daily), ("tv", FC.run_tv)):
        t1 = time.time()
        try:
            meta.update(fn(store, retired, errs) or {})
        except Exception as e:
            errs.append(f"{name} runner: {type(e).__name__}: {e}"[:300])
        timing[name] = round(time.time() - t1, 1)
    # forward start per strategy
    reg = FC._registry(); bsince = {b["id"]: max("2026-11-14", b.get("since") or "2026-11-14") for b in reg.get("batches", [])}

    def own_since(sid, src):
        m = meta.get(sid) or {}
        if src == "lab":
            return bsince.get(m.get("batch"), "2026-11-14")
        if src == "tv":
            short_id = sid.split(":")
            for (st, mk, tf, var), s in tv_since.items():
                sh = st.split("_")[0] if st[:1] == "r" and st[1:4].isdigit() else st
                if sid == f"tv:{sh}:{mk}:{tf}:{var}":
                    return s[:10]
        return "2026-11-14"
    by_real, by_rep = {}, {}
    for k, t in real.items():
        by_real.setdefault(t["sid"], []).append((k, t))
    for k, t in store.items():
        by_rep.setdefault(t["sid"], []).append((k, t))
    cut10 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 10 * 86400))
    err_by = {}
    for e in errs:
        err_by.setdefault(e.split(" ")[0].split("|")[0].rstrip(":"), []).append(e)
    rows = []
    for sid, r in running.items():
        src = r.get("src")
        if src not in ("lab", "tv", "bt"):
            continue
        since = own_since(sid, src)
        rp = by_rep.get(sid, []); rl = by_real.get(sid, [])
        rp_fwd = [(k, t) for k, t in rp if str(t["entry_time"])[:10] >= since]
        real_keys = {k for k, _ in rl}
        real_times = {(t.get("market"), str(t["entry_time"])[:16]) for _, t in rl}
        missed = [t for k, t in rp_fwd if k not in real_keys and (t.get("market"), str(t["entry_time"])[:16]) not in real_times]
        rows.append({"sid": sid, "src": src, "name": r.get("name"), "markets": r.get("markets"), "since": since,
                     "real_n": len(rl), "real_last": max((str(t["entry_time"])[:16] for _, t in rl), default=None),
                     "replay_fwd_n": len(rp_fwd), "replay_10d_n": sum(1 for _, t in rp if str(t["entry_time"])[:10] >= cut10),
                     "replay_since_sep_n": len(rp), "replay_last": max((str(t["entry_time"])[:16] for _, t in rp), default=None),
                     # a position opened BEFORE the forward start and still held (or closed after it): the Lab only records
                     # entries from the start, so such a strategy shows 0 trades while it is actually in a trade
                     "carry": [{"market": t.get("market"), "entry": str(t["entry_time"])[:16], "side": t.get("side"), "status": t.get("status"),
                                "exit": str(t.get("exit_time"))[:16]} for k, t in rp if str(t["entry_time"])[:10] < since
                               and (t.get("status") == "open" or str(t.get("exit_time"))[:10] >= since)][:4],
                     "missed_n": len(missed), "missed": [{"market": t.get("market"), "entry": str(t["entry_time"])[:16], "side": t.get("side")}
                                                         for t in missed[:5]],
                     "ran": sid in meta, "errors": err_by.get(sid, [])[:3]})
    res = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "from": FROM, "cut10": cut10, "timing_s": timing, "errors_total": len(errs),
           "errors_sample": errs[:40], "rows": rows, "secs": round(time.time() - t0, 1)}
    tmpo = OUT + ".tmp"
    json.dump(res, open(tmpo, "w"), indent=0, default=str); os.replace(tmpo, OUT)
    return {"rows": len(rows), "missed_total": sum(x["missed_n"] for x in rows), "errors": len(errs), "secs": res["secs"]}


def carrytest(out="fwdcarrytest.json"):
    """dry run of the carried-position change: the live runners on a COPY of the Lab trade store; nothing is written to the Lab"""
    import collections
    t0 = time.time()
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    spec = importlib.util.spec_from_file_location("fwdlab_carry", os.path.join(HERE, "fwdlab.py"))
    FC = importlib.util.module_from_spec(spec); spec.loader.exec_module(FC)
    real = json.load(open(os.path.join(FC.OUT, "forward_trades.json")))
    store = json.loads(json.dumps(real)); errs = []
    rr = os.path.join(FC.OUT, "retired.json")
    FG = FC._gate(); G = FG.gate(); FC._C["gate"] = G
    retired = FG.Skip(json.load(open(rr)) if os.path.exists(rr) else {}, G)
    for fn in (FC.run_forward, FC.run_daily, FC.run_tv):
        try:
            fn(store, retired, errs)
        except Exception as e:
            errs.append(f"runner: {type(e).__name__}: {e}"[:300])
    new = {k: v for k, v in store.items() if k not in real}
    car = {k: v for k, v in new.items() if v.get("carried")}
    changed = [k for k in real if k in store and store[k] != real[k]]
    had = {t["sid"] for t in real.values()}
    gained = {v["sid"] for v in car.values()} - had
    res = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "secs": round(time.time() - t0, 1), "real": len(real), "after": len(store),
           "new": len(new), "carried": len(car), "carried_open": sum(1 for v in car.values() if v["status"] == "open"),
           "new_not_carried": len(new) - len(car), "changed_existing": len(changed), "changed_sample": changed[:10],
           "strategies_from_zero": len(gained), "by_src": dict(collections.Counter(v["src"] for v in car.values())),
           "carry_ret_mean": round(sum(v["ret"] for v in car.values()) / max(1, len(car)), 5),
           "sample": list(car.values())[:6], "errors": [e for e in errs if "carry" in e][:20], "errors_total": len(errs)}
    json.dump(res, open(os.path.join(os.path.dirname(OUT), out), "w"), indent=1, default=str)
    return {k: res[k] for k in ("new", "carried", "strategies_from_zero", "changed_existing", "errors_total")}
