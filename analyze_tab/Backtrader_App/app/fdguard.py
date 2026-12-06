"""OPEN-FILE GUARD (2026-11-29, Nikhil: "check leaks or unwanted trades which got stopped").
27-28 Nov: the app hit "[Errno 24] Too many open files" (macOS gives a process only 256 by default). Every file read then failed,
so fwdlab reset specs.json and its trade store to empty defaults, ofpatterns lost its trade history, and the app hung ~12 h.
  * raises this process's soft limit to 8,192 (or the hard limit) once - allowed at run time, no restart needed;
  * every 10 min appends {at, open, limit, kinds} to data_store/livedesk/fdlog.jsonl (the trend shows a leak before it bites);
  * check() is read by the Leak Audit (L17).
Called from app/tradelog.tick (runs every live-desk loop). Read only apart from its own log."""
from __future__ import annotations

import collections, json, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "..", "data_store", "livedesk", "fdlog.jsonl")
EVERY = 600
_S = {"t": 0.0, "raised": None}


def _count():
    try:
        fds = os.listdir("/dev/fd")
    except Exception:
        return None, {}
    kinds = collections.Counter()
    import stat
    for f in fds:
        try:
            m = os.fstat(int(f)).st_mode
            kinds["file" if stat.S_ISREG(m) else "socket" if stat.S_ISSOCK(m) else "pipe" if stat.S_ISFIFO(m) else "other"] += 1
        except Exception:
            pass
    return sum(kinds.values()), dict(kinds)


def raise_limit():
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = 8192 if hard == resource.RLIM_INFINITY else min(8192, hard)
    if soft < want:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
        except Exception:
            pass
    _S["raised"] = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    return _S["raised"]


def tick():
    if _S["raised"] is None:
        raise_limit()
    if time.time() - _S["t"] < EVERY:
        return
    _S["t"] = time.time()
    n, kinds = _count()
    if n is None:
        return
    rec = {"at": time.strftime("%Y-%m-%d %H:%M"), "pid": os.getpid(), "open": n, "limit": _S["raised"], "kinds": kinds}
    try:
        with open(LOG, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


def check(hours=24):
    """-> (latest record, growth per hour for this process over the last `hours`)."""
    try:
        with open(LOG) as f:
            rows = [json.loads(x) for x in f.readlines()[-400:]]
    except Exception:
        return None, None
    if not rows:
        return None, None
    last = rows[-1]
    same = [r for r in rows if r.get("pid") == last.get("pid")]
    if len(same) < 3:
        return last, None
    t = lambda r: time.mktime(time.strptime(r["at"], "%Y-%m-%d %H:%M"))
    span = (t(same[-1]) - t(same[0])) / 3600
    return last, (round((same[-1]["open"] - same[0]["open"]) / span, 1) if span > 0.5 else None)
