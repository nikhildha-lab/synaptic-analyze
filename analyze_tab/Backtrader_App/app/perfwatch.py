"""PERF WATCH (2026-11-29, Nikhil: "overall dashboard is very slow .. what is slowing it down").
A tiny sampler inside the app process. Twice a second it looks at what every thread is doing (sys._current_frames) and
counts which threads are BUSY (running code, not waiting / sleeping / reading a socket) and where. Every 5 minutes it writes
one summary line to data_store/livedesk/perfwatch.jsonl (latest also in perfwatch.json):
  cpu_pct   - the process's CPU use over the window (100 = one full core; Python runs one thread at a time)
  late_ms   - how late this sampler woke up (p50 / p95 / max). Large = the whole process was frozen or starved
  threads   - per thread name: % of samples busy + its top 3 busy places (file:function:line)
Read only. Started from app/tradelog.tick (no restart needed). Costs well under 1 % CPU."""
from __future__ import annotations

import collections
import json
import linecache
import os
import resource
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "data_store", "livedesk")
LOG = os.path.join(OUT, "perfwatch.jsonl")
LATEST = os.path.join(OUT, "perfwatch.json")
STEP = 0.5
WINDOW = 300

_IDLE_FILES = ("threading.py", "selectors.py", "socket.py", "ssl.py", "queue.py", "socketserver.py", "connection.py",
               "subprocess.py", "thread.py", "client.py", "_base.py", "events.py", "base_events.py", "selector_events.py")
_IDLE_FUNCS = {"wait", "_wait_for_tstate_lock", "select", "sleep", "recv", "recv_into", "readinto", "read", "accept",
               "get", "poll", "serve_forever", "readline", "_read_status", "begin", "_run_once", "run_forever",
               "communicate", "_communicate", "result", "join", "_recv", "recvfrom", "do_handshake", "getaddrinfo",
               "create_connection", "connect", "_worker", "acquire"}
_IDLE_TEXT = ("sleep(", ".wait(", ".get(", ".recv(", "select(", "urlopen(", ".read(", ".join(", "result(", "serve_forever(",
              "acquire(", "recv_into(", "communicate(", ".run(")


def _where(f):
    return f"{os.path.basename(f.f_code.co_filename)}:{f.f_code.co_name}:{f.f_lineno}"


def _busy(f) -> bool:
    fn = os.path.basename(f.f_code.co_filename)
    if fn in _IDLE_FILES or f.f_code.co_name in _IDLE_FUNCS:
        return False
    txt = linecache.getline(f.f_code.co_filename, f.f_lineno)
    return not any(s in txt for s in _IDLE_TEXT)


def _app_frame(f):
    """deepest frame that is our own code (app/ or scripts/), so 'pandas groupby' is credited to the caller."""
    g = f
    while g is not None:
        if HERE in os.path.abspath(g.f_code.co_filename):
            return g
        g = g.f_back
    return None


def _cpu():
    r = resource.getrusage(resource.RUSAGE_SELF)
    return r.ru_utime + r.ru_stime


def _loop():
    me = threading.get_ident()
    n = 0; busy = collections.Counter(); seen = collections.Counter(); where = collections.defaultdict(collections.Counter)
    late = []; t0 = time.time(); c0 = _cpu(); nxt = time.monotonic() + STEP
    while True:
        d = nxt - time.monotonic()
        if d > 0:
            time.sleep(d)
        late.append(max(0.0, (time.monotonic() - nxt) * 1000))
        nxt = max(nxt + STEP, time.monotonic())
        try:
            names = {t.ident: t.name for t in threading.enumerate()}
            for tid, f in sys._current_frames().items():
                if tid == me:
                    continue
                nm = names.get(tid, "?")
                nm = nm.split("-")[0] if nm.startswith(("Thread", "respcache", "ThreadPool")) else nm
                seen[nm] += 1
                if _busy(f):
                    busy[nm] += 1
                    a = _app_frame(f)
                    w = _where(a) if a is not None else _where(f)
                    if a is not None and a is not f:
                        w += " > " + _where(f)
                    where[nm][w] += 1
            n += 1
        except Exception:
            pass
        if time.time() - t0 >= WINDOW:
            wall = time.time() - t0; c1 = _cpu(); ls = sorted(late)
            th = []
            for nm, b in busy.most_common(12):
                th.append({"thread": nm, "busy_pct": round(100 * b / max(1, n), 1), "count": round(seen[nm] / max(1, n), 1),
                           "top": [f"{w} ({round(100 * c / max(1, b))}%)" for w, c in where[nm].most_common(3)]})
            rec = {"at": time.strftime("%Y-%m-%d %H:%M"), "secs": round(wall), "samples": n,
                   "cpu_pct": round(100 * (c1 - c0) / wall, 1), "threads_total": len(threading.enumerate()),
                   "late_ms": {"p50": round(ls[len(ls) // 2]) if ls else None, "p95": round(ls[int(len(ls) * .95)]) if ls else None,
                               "max": round(ls[-1]) if ls else None},
                   "rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)),
                   "threads": th}
            try:
                with open(LOG, "a") as fh:
                    fh.write(json.dumps(rec) + "\n")
                tmp = LATEST + ".tmp"
                with open(tmp, "w") as fh:
                    json.dump(rec, fh, indent=1)
                os.replace(tmp, LATEST)
            except Exception:
                pass
            n = 0; busy.clear(); seen.clear(); where.clear(); late = []; t0 = time.time(); c0 = c1


def start():
    """idempotent: one sampler per process (kept on the threading module because this file is hot-reloaded)."""
    if getattr(threading, "_perfwatch_started", False):
        return
    threading._perfwatch_started = True
    threading.Thread(target=_loop, name="perfwatch", daemon=True).start()


def tick():
    start()
