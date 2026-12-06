"""Job worker: runs the heavy research jobs outside the web server, at low CPU priority (started by app/jobbridge.py).

Jobs: Kairos Lab forward run (fwdlab.tick, every 5 min), Order Flow scenario study (ofstudy, every 6 h),
12-month Binance footprint rebuild (ofhistory), AMT session + combo loggers (amt, every 30 min).
Everything they make is files under data_store/ - the dashboard reads those files, exactly as before.

Leaves on its own (and the server starts a fresh one within a minute) when
  * the web server that started it is gone (restart), or
  * any of its code files changed (so new code is always used),
but only once the Lab and the study are idle (or after 20 minutes at most), so a run is never cut in half.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
import traceback

APP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP)
import jobbridge as JB                                       # noqa: E402

WATCH = ["jobworker.py", "jobbridge.py", "housekeep.py", "fwdlab.py", "ofstudy.py", "ofhistory.py", "amt.py", "amtflow.py", "fwdgate.py"]


def log(*a):
    print(time.strftime("[%Y-%m-%d %H:%M:%S]"), *a, flush=True)


def mtimes():
    out = {}
    for f in WATCH:
        try:
            out[f] = os.path.getmtime(os.path.join(APP, f))
        except OSError:
            out[f] = None
    return out


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--parent", type=int, default=0); a = ap.parse_args()
    os.makedirs(JB.D, exist_ok=True); os.makedirs(JB.REQ, exist_ok=True)
    fd = os.open(JB.LOCKF, os.O_RDWR | os.O_CREAT, 0o644)
    t0 = time.time()
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if time.time() - t0 > 15:
                log("another worker holds the lock - leaving"); return
            time.sleep(0.5)
    os.ftruncate(fd, 0); os.write(fd, str(os.getpid()).encode())
    log(f"worker up pid={os.getpid()} parent={a.parent}")
    for f in os.listdir(JB.REQ):                              # requests left from before start: the jobs run on start anyway
        try:
            os.remove(os.path.join(JB.REQ, f))
        except OSError:
            pass

    import fwdlab, ofstudy, ofhistory, amt                   # noqa: E401
    jobs_err = {}
    for name, fn in (("ofhistory", ofhistory.start), ("ofstudy", ofstudy.start), ("amt", amt.start)):
        try:
            fn()
        except Exception as e:
            jobs_err[name] = f"{type(e).__name__}: {e}"[:200]; log("start", name, jobs_err[name])
    code0, started, exit_since, last_status = mtimes(), time.time(), None, 0.0
    import gc, housekeep                                      # 2026-11-21: memory clean-up for the worker too
    last_gc, mem = time.time(), None
    MEM_LIMIT_MB, MAX_UP_H = 1500, 12                         # above this memory / after this long: fresh worker (when idle)

    while True:
        why = None
        if a.parent and os.getppid() != a.parent:
            why = "web server restarted"
        elif mtimes() != code0:
            why = "code changed"
        if time.time() - last_gc >= 600:
            last_gc = time.time(); gc.collect(); mem = housekeep.rss_mb()
        if not why and mem and mem > MEM_LIMIT_MB:
            why = f"memory clean ({mem:.0f} MB)"
        elif not why and time.time() - started > MAX_UP_H * 3600:
            why = f"scheduled fresh start after {MAX_UP_H} h"
        try:
            fwdlab.tick()
        except Exception as e:
            jobs_err["fwdlab"] = f"{type(e).__name__}: {e}"[:200]
        try:
            for f in sorted(os.listdir(JB.REQ)):
                p = os.path.join(JB.REQ, f); cmd = f.split(".")[0]
                try:
                    os.remove(p)
                except OSError:
                    continue
                log("request", cmd)
                if cmd == "fwdlab_tick":
                    fwdlab.tick(force=True)
                elif cmd in ("engine_verify", "engine_verify_migrate"):   # 22 Nov: one shared engine - identical-trade check
                    import engine_unify
                    engine_unify.start("verify_migrate" if cmd.endswith("migrate") else "verify")
                elif cmd == "ofstudy_now":
                    ofstudy.start(now=True)
                elif cmd == "ofhistory_start":
                    ofhistory.start()
                elif cmd == "ofhistory_stop":
                    ofhistory.stop()
        except Exception as e:
            jobs_err["requests"] = f"{type(e).__name__}: {e}"[:200]
        lab_busy = bool(fwdlab.S.get("busy"))
        try:
            st_of = ofstudy.status()
        except Exception as e:
            st_of = {"err": str(e)[:200]}
        if time.time() - last_status >= 5:
            last_status = time.time()
            try:
                st_h = ofhistory.status()
            except Exception as e:
                st_h = {"err": str(e)[:200]}
            st = {"pid": os.getpid(), "parent": a.parent, "at_ts": time.time(), "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "up_s": round(time.time() - started), "leaving": why, "mem_mb": mem,
                  "jobs": {"fwdlab": {"busy": lab_busy, "err": fwdlab.S.get("err") or jobs_err.get("fwdlab"),
                                      "last_start": fwdlab.S.get("t")},
                           "ofstudy": st_of, "ofhistory": st_h,
                           "amt": {"status": amt._T.get("status"), "status2": amt._T.get("status2"), "err": jobs_err.get("amt")}},
                  "errors": jobs_err}
            tmp = JB.STATUS + ".tmp"
            json.dump(st, open(tmp, "w"), default=str); os.replace(tmp, JB.STATUS)
        if why:
            exit_since = exit_since or time.time()
            idle = not lab_busy and st_of.get("state") != "running"
            if idle or time.time() - exit_since > 1200:
                log("leaving:", why, "(idle)" if idle else "(waited 20 min)")
                os._exit(0)
        time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log("worker crashed:\n" + traceback.format_exc())
        raise
