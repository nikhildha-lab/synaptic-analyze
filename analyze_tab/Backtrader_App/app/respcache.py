"""Response cache for read-only GET /api/livedesk/* routes (2026-11-21, Nikhil: "make the dashboard faster").

Why: every poll rebuilt its answer from scratch, several timers asked for the same thing at once, and when one
build got stuck every request behind it waited forever (the 21 Nov freeze).

What it does, per exact URL (path + query):
  * fresh copy (younger than the route's TTL)  -> served at once, no rebuild
  * older copy                                  -> served at once, ONE rebuild starts in the background
  * no copy yet                                 -> wait for the one build (other callers share it), at most WAIT s,
                                                   then answer {"ok": false, "busy": true} so the browser never hangs
Builds run in a small pool, so a stuck build can never take the web server's own threads with it.
Only routes listed in TTL are cached, and never a URL that asks for work (run=, force=, sym=tick, ...).
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as _Timeout

WAIT = 25.0            # longest a request waits for a first build
MAX_STALE = 600.0      # older than this, a copy is not served while rebuilding (wait for fresh instead)
IDLE_DROP = 900.0      # housekeeping: a copy nobody asked for in 15 min is dropped
MAX_BYTES = 200 * 1024 * 1024   # housekeeping: whole cache kept under 200 MB (least recently used dropped first)
_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="respcache")
_LOCK = threading.Lock()
_C: dict = {}          # url -> {"body": bytes|None, "t": float, "fut": Future|None, "hits": int, "builds": int, "ms": float}

# seconds a copy stays fresh; each is at or under how often the page polls that route
TTL = {
    "/api/livedesk/view": 1, "/api/livedesk/dom": 2, "/api/livedesk/domcards": 2, "/api/livedesk/flowchart": 2,
    "/api/livedesk/cryptoflow": 2, "/api/livedesk/papertrades": 2, "/api/livedesk/oiblocks": 3,
    "/api/livedesk/blockwatch": 4, "/api/livedesk/bigwalls": 4, "/api/livedesk/levelboard": 4,
    "/api/livedesk/levelboard2": 4, "/api/livedesk/tradelog": 4, "/api/livedesk/tradechart": 4,
    "/api/livedesk/tradecharts": 4, "/api/livedesk/uspaper": 5,
    "/api/livedesk/kmap": 8, "/api/livedesk/marketscore": 8, "/api/livedesk/cryptoscore": 8,
    "/api/livedesk/setuphints": 8, "/api/livedesk/edgeboard": 8, "/api/livedesk/regimeboard_detail": 10,
    "/api/livedesk/n50": 12, "/api/livedesk/stockpulse": 12, "/api/livedesk/topvol": 12,
    "/api/livedesk/fnoflow": 12, "/api/livedesk/fnoshort": 12, "/api/livedesk/idxstrangle": 12,
    "/api/livedesk/break4h": 12, "/api/livedesk/stock": 12, "/api/livedesk/amt": 10,
    "/api/livedesk/prep": 20, "/api/livedesk/regimeboard": 20, "/api/livedesk/hourverdict": 20,
    "/api/livedesk/reflevels": 30, "/api/livedesk/features": 30, "/api/livedesk/scout": 30,
    "/api/livedesk/quantlab": 3, "/api/livedesk/shadowrules": 30, "/api/livedesk/stratmatrix": 60,
    "/api/livedesk/stratlib": 60, "/api/livedesk/stratlib_trades": 60, "/api/livedesk/narrative": 60,
    "/api/livedesk/tabnews": 120,
}
_WORK_KEYS = {"run", "force", "refresh", "send", "save", "set", "action", "start", "stop", "fetch", "delete", "reset"}
_READ_OPS = {"", "read", "failed", "research", "combos_forward", "summary", "status", "list", "detail"}


def cacheable(path: str, q: dict) -> float | None:
    ttl = TTL.get(path)
    if ttl is None:
        return None
    if any(k in _WORK_KEYS for k in q):
        return None
    if str(q.get("sym", "")).lower() == "tick":
        return None
    if path == "/api/livedesk/regimeboard_detail" and str(q.get("group", "")) == "_live":
        ttl = 1                                   # the Regime board's 1-second live prices
    op = str(q.get("op", ""))
    if op and op not in _READ_OPS:
        return None
    return float(ttl)


def get(url: str, ttl: float, build) -> tuple[bytes, str]:
    """build() -> bytes. Returns (body, how) with how in hit / stale / miss / busy / error."""
    now = time.time()
    with _LOCK:
        e = _C.setdefault(url, {"body": None, "t": 0.0, "fut": None, "hits": 0, "builds": 0, "ms": 0.0, "last": now})
        e["hits"] += 1; e["last"] = now
        if e["body"] is not None and now - e["t"] < ttl:
            return e["body"], "hit"
        if e["fut"] is None or e["fut"].done():
            def run(e=e):
                t0 = time.time()
                b = build()
                with _LOCK:
                    e["body"], e["t"], e["builds"], e["ms"] = b, time.time(), e["builds"] + 1, (time.time() - t0) * 1000
                return b
            e["fut"] = _POOL.submit(run)
        fut, stale, age = e["fut"], e["body"], now - e["t"]
    if stale is not None and age < MAX_STALE:
        return stale, "stale"
    try:
        return fut.result(timeout=WAIT), "miss"
    except _Timeout:
        if stale is not None:
            return stale, "stale"
        return json.dumps({"ok": False, "busy": True, "error": "Server busy - this view is still being built, it will load on the next refresh."}).encode(), "busy"
    except Exception as ex:
        return json.dumps({"ok": False, "error": f"{type(ex).__name__}: {ex}"[:200]}).encode(), "error"


def sweep() -> dict:
    """Housekeeping (app/housekeep.py, every 5 min): drop idle copies, then the least recently used until under MAX_BYTES."""
    now = time.time(); dropped_idle = dropped_size = 0
    with _LOCK:
        for u in list(_C):
            e = _C[u]
            if now - e.get("last", 0) > IDLE_DROP and (e["fut"] is None or e["fut"].done()):
                del _C[u]; dropped_idle += 1
        total = sum(len(e["body"]) for e in _C.values() if e["body"])
        for u in sorted(_C, key=lambda k: _C[k].get("last", 0)):
            if total <= MAX_BYTES:
                break
            e = _C[u]
            if e["body"] and (e["fut"] is None or e["fut"].done()):
                total -= len(e["body"]); del _C[u]; dropped_size += 1
        left = len(_C)
    return {"dropped_idle": dropped_idle, "dropped_size": dropped_size, "kept": left, "kept_mb": round(total / 1e6, 1)}


def stats() -> dict:
    with _LOCK:
        rows = [{"url": u, "hits": e["hits"], "builds": e["builds"], "last_build_ms": round(e["ms"]),
                 "age_s": round(time.time() - e["t"], 1) if e["t"] else None,
                 "kb": round(len(e["body"]) / 1024) if e["body"] else 0} for u, e in _C.items()]
    rows.sort(key=lambda r: -r["hits"])
    tot_h = sum(r["hits"] for r in rows); tot_b = sum(r["builds"] for r in rows)
    return {"urls": len(rows), "requests": tot_h, "builds": tot_b,
            "saved_pct": round(100 * (1 - tot_b / tot_h), 1) if tot_h else 0, "rows": rows[:60]}
