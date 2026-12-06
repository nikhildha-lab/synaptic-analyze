"""Housekeeping for the web server (2026-11-21, Nikhil: "clean the cache automatically and keep memory clean").

Every 5 minutes, in its own thread:
  * response cache (app/respcache.py): drop copies nobody asked for in 15 min, keep the total under 200 MB (oldest first)
  * job-worker request files older than 1 hour (left from a stopped worker) -> removed
  * Python garbage collection (frees memory held by finished work)
  * measures this process's memory (RSS) and logs a warning line above 3 GB
  * logs/*.log bigger than 50 MB -> compressed copy logs/<name>.<date>.gz, then the log is emptied (nothing deleted)
Status: data_store/livedesk/housekeep.json and /api/perf.
"""
from __future__ import annotations

import gc
import glob
import gzip
import json
import os
import shutil
import subprocess
import threading
import time

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP)
OUT = os.path.join(ROOT, "data_store", "livedesk", "housekeep.json")
EVERY = 300
WARN_MB = 3000
LOG_MAX_MB = 50
_H = globals().get("_H") or {"thread": None, "runs": 0, "last": {}}


def rss_mb(pid: int | None = None) -> float | None:
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid or os.getpid())], capture_output=True, text=True, timeout=5).stdout
        return round(int(out.strip()) / 1024, 1)
    except Exception:
        return None


def _logs() -> list:
    done = []
    for p in glob.glob(os.path.join(ROOT, "logs", "*.log")):
        try:
            mb = os.path.getsize(p) / 1e6
            if mb < LOG_MAX_MB:
                continue
            gz = f"{p[:-4]}.{time.strftime('%Y%m%d_%H%M')}.log.gz"
            with open(p, "rb") as src, gzip.open(gz, "wb") as dst:
                shutil.copyfileobj(src, dst)
            with open(p, "r+b") as f:          # empty it in place: the writer keeps its handle and goes on appending
                f.truncate(0)
            done.append({"log": os.path.basename(p), "mb": round(mb, 1), "saved_as": os.path.basename(gz)})
        except Exception as e:
            done.append({"log": os.path.basename(p), "error": str(e)[:120]})
    return done


def run_once() -> dict:
    t0 = time.time(); res = {"at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        import respcache as RC
        res["cache"] = RC.sweep()
    except Exception as e:
        res["cache"] = {"error": str(e)[:160]}
    try:
        import jobbridge as JB
        old = 0
        for f in glob.glob(os.path.join(JB.REQ, "*")):
            if time.time() - os.path.getmtime(f) > 3600:
                os.remove(f); old += 1
        res["stale_requests_removed"] = old
    except Exception as e:
        res["stale_requests_removed"] = f"error: {e}"[:120]
    before = rss_mb()
    res["gc_freed_objects"] = gc.collect()
    res["server_mb"] = rss_mb(); res["server_mb_before_gc"] = before
    try:
        import jobbridge as JB
        pid = (JB.status() or {}).get("pid")
        res["worker_mb"] = rss_mb(pid) if pid and JB.alive() else None
    except Exception:
        res["worker_mb"] = None
    if (res["server_mb"] or 0) > WARN_MB:
        print(f"[housekeep] web server memory {res['server_mb']} MB is high (warn above {WARN_MB} MB) - a restart frees it", flush=True)
    res["logs"] = _logs()
    res["secs"] = round(time.time() - t0, 2)
    _H["runs"] += 1; _H["last"] = res
    try:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        json.dump(res, open(OUT + ".tmp", "w"), default=str); os.replace(OUT + ".tmp", OUT)
    except Exception:
        pass
    return res


def _loop():
    time.sleep(60)
    while True:
        try:
            run_once()
        except Exception as e:
            print("[housekeep] error:", e, flush=True)
        time.sleep(EVERY)


def start():
    th = _H.get("thread")
    if th and th.is_alive():
        return
    th = threading.Thread(target=_loop, name="housekeep", daemon=True)
    _H["thread"] = th; th.start()


def status() -> dict:
    return {"runs": _H["runs"], "every_s": EVERY, "last": _H["last"]}
