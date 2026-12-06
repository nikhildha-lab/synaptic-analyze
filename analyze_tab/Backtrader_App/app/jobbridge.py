"""Bridge between the web server and the job worker (app/jobworker.py). 2026-11-21 (Nikhil: "make the dashboard faster ... fix fully").

The heavy research jobs - Kairos Lab forward run, Order Flow scenario study, 12-month footprint rebuild, AMT loggers - used
to run as threads inside the web server and fought the page for CPU. They now run in one separate low-priority process.

  * The worker holds data_store/livedesk/jobworker/worker.lock for its whole life: lock held = worker alive.
    Only one worker can ever run, and a job never runs in two places.
  * Only a server started with the new server.py hands jobs over (SERVER_MANAGED). An older running server keeps its
    in-process threads until it is restarted.
  * Off switch: create data_store/livedesk/jobworker/OFF and restart -> jobs run inside the server as before.
  * "Run now" buttons drop a request file; the worker picks it up within 5 s.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

try:
    import fcntl
except Exception:                     # not on macOS / Linux: never hand over
    fcntl = None

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP)
D = os.path.join(ROOT, "data_store", "livedesk", "jobworker")
LOCKF, STATUS, REQ, OFF = (os.path.join(D, x) for x in ("worker.lock", "status.json", "requests", "OFF"))
LOG = os.path.join(ROOT, "logs", "jobworker.log")

SERVER_MANAGED = globals().get("SERVER_MANAGED", False)     # set True by server.py at start (survives a reload of this file)
_S = globals().get("_S") or {"alive_t": 0.0, "alive": False, "ensure_t": 0.0, "proc": None, "spawns": 0, "last_err": None}


def disabled() -> bool:
    return fcntl is None or os.path.exists(OFF)


def managed() -> bool:
    """True when jobs belong to the worker (new server, not switched off)."""
    return bool(SERVER_MANAGED) and not disabled()


def alive(max_age: float = 3.0) -> bool:
    if time.time() - _S["alive_t"] < max_age:
        return _S["alive"]
    ok = False
    if fcntl is not None:
        try:
            os.makedirs(D, exist_ok=True)
            fd = os.open(LOCKF, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fd, fcntl.LOCK_UN)          # we got it -> nobody holds it -> no worker
            except OSError:
                ok = True
            finally:
                os.close(fd)
        except Exception:
            ok = False
    _S["alive_t"], _S["alive"] = time.time(), ok
    return ok


def ensure(wait: float = 0.0) -> dict:
    """Start the worker if it is not running (at most once a minute unless wait>0). Safe to call often."""
    if not managed():
        return {"managed": False}
    if alive(0):
        return {"managed": True, "alive": True}
    if wait <= 0 and time.time() - _S["ensure_t"] < 60:
        return {"managed": True, "alive": False, "note": "start already tried this minute"}
    _S["ensure_t"] = time.time()
    try:
        os.makedirs(D, exist_ok=True); os.makedirs(REQ, exist_ok=True); os.makedirs(os.path.dirname(LOG), exist_ok=True)
        log = open(LOG, "a")
        cmd = [sys.executable, "-u", os.path.join(APP, "jobworker.py"), "--parent", str(os.getpid())]
        if os.path.exists("/usr/bin/nice"):
            cmd = ["/usr/bin/nice", "-n", "10"] + cmd
        _S["proc"] = subprocess.Popen(cmd, cwd=APP, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        _S["spawns"] += 1
    except Exception as e:
        _S["last_err"] = f"{type(e).__name__}: {e}"[:200]
        return {"managed": True, "alive": False, "error": _S["last_err"]}
    t0 = time.time()
    while wait > 0 and time.time() - t0 < wait:
        if alive(0):
            break
        time.sleep(0.25)
    return {"managed": True, "alive": alive(0), "spawned": True}


def status(job: str | None = None) -> dict:
    try:
        st = json.load(open(STATUS))
    except Exception:
        st = {}
    st["age_s"] = round(time.time() - float(st.get("at_ts") or 0), 1) if st.get("at_ts") else None
    st["alive"], st["managed"] = alive(), managed()
    if job:
        return (st.get("jobs") or {}).get(job) or {}
    return st


def request(cmd: str) -> dict:
    """Ask the worker to do something now: fwdlab_tick, ofstudy_now, ofhistory_start, ofhistory_stop."""
    os.makedirs(REQ, exist_ok=True)
    p = os.path.join(REQ, f"{cmd}.{int(time.time() * 1000)}")
    open(p, "w").write(cmd)
    return {"requested": cmd, "worker_alive": alive(0)}


def info() -> dict:
    return {"managed": managed(), "disabled": disabled(), "alive": alive(0), "spawns": _S["spawns"],
            "last_err": _S["last_err"], "status": status()}
