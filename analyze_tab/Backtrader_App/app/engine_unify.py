"""ONE SHARED ENGINE (22 Nov 2026, Nikhil: "why does the system have 2 sets of code? keep one way ... keeps the system clean").

Before: every research batch carried its own copy of the research engine (experiments/<batch>/engine_rb.py - 184 copies, 3 versions).
Now:    one engine, MASTER_BACKTESTER/engine/rb.py (ENGINE_VERSION). Each batch's engine_rb.py becomes a short pointer to it.

Safety: a batch is switched ONLY after its trades are identical. verify() runs every Kairos Lab batch twice on the same bars over its
whole history - once with its own copy, once with the shared engine - and compares every trade (entry, exit, time, reason, return).
Old copies are never deleted: they move to experiments/_stale_engine_copies/<batch>/engine_rb.py.

  python3 app/engine_unify.py verify      # check every batch (writes experiments/_stale_engine_copies/verify_report.json)
  python3 app/engine_unify.py migrate     # switch the batches that matched
  auto()                                  # called by the Lab after each run: new batch copies are checked and switched
"""
import hashlib
import json
import os
import shutil
import sys
import time
import importlib.util
from datetime import datetime, timedelta, timezone

APP = os.path.dirname(os.path.abspath(__file__))
if APP not in sys.path:
    sys.path.insert(0, APP)
import fwdlab as L  # noqa: E402

MB = L.MB
IST = timezone(timedelta(hours=5, minutes=30))
STALE = os.path.join(MB, "experiments", "_stale_engine_copies")
REPORT = os.path.join(STALE, "verify_report.json")
TAG = "ONE SHARED ENGINE"
# the three copies found on 22 Nov: rb-1 (14-18 Nov), rb-2 (19 Nov +, adds the optional exit_close keys), rb-2 with a 3-level ROOT (scout)
KNOWN = {"0f5c45c813e1b0dd62b7be25c35097ad": "rb-1", "76f520475961f8d84c65a4161aac2c43": "rb-2",
         "255e6a7ae651b5ae8510e1d559cc7a87": "rb-1 (scout path)"}

SHIM = '''# ONE SHARED ENGINE (22 Nov 2026, Nikhil: "keep one way to keep the code").
# This batch runs MASTER_BACKTESTER/engine/rb.py. Its own old copy gave identical trades (checked by Backtrader_App/app/engine_unify.py)
# and is kept in MASTER_BACKTESTER/experiments/_stale_engine_copies/<this folder>/engine_rb.py. Do not paste an engine here.
import importlib.util as _u, os as _o, sys as _s
_r = _o.path.dirname(_o.path.abspath(__file__))
while not _o.path.exists(_o.path.join(_r, "engine", "rb.py")) and _o.path.dirname(_r) != _r:
    _r = _o.path.dirname(_r)
_f = _o.path.join(_r, "engine", "rb.py")
_m = _s.modules.get("mb_engine_rb")
if _m is None or getattr(_m, "_mtime", None) != _o.path.getmtime(_f):
    _sp = _u.spec_from_file_location("mb_engine_rb", _f); _m = _u.module_from_spec(_sp)
    _sp.loader.exec_module(_m); _m._mtime = _o.path.getmtime(_f); _s.modules["mb_engine_rb"] = _m
globals().update({_k: _v for _k, _v in vars(_m).items() if not _k.startswith("__") and _k != "_mtime"})
'''


def _md5(f):
    return hashlib.md5(open(f, "rb").read()).hexdigest()


def is_shim(f):
    try:
        return TAG in open(f).read(400)
    except Exception:
        return False


def shared():
    f = os.path.join(MB, "engine", "rb.py")
    m = sys.modules.get("mb_engine_rb")
    if m is None or getattr(m, "_mtime", None) != os.path.getmtime(f):
        sp = importlib.util.spec_from_file_location("mb_engine_rb", f); m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m); m._mtime = os.path.getmtime(f); sys.modules["mb_engine_rb"] = m
    return m


def copies():
    """Every experiments/**/engine_rb.py that is still a full copy: {folder: md5}."""
    out = {}
    for d, _sub, files in os.walk(os.path.join(MB, "experiments")):
        if "_stale" in d or "__pycache__" in d:
            continue
        if "engine_rb.py" in files:
            f = os.path.join(d, "engine_rb.py")
            if not is_shim(f):
                out[d] = _md5(f)
    return out


def _now():
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M")


def _run(bid, eng, pin):
    L._VERIFY.d = {"since": "1900-01-01", "only": {bid}, "pin": pin}
    if eng is not None:
        L._VERIFY.d["engine"] = eng
    store, errs = {}, []
    try:
        L.run_forward(store, set(), errs)
    finally:
        L._VERIFY.d = {}
    return store, errs


FIELDS = ("entry_time", "exit_time", "entry", "exit", "why", "ret", "side", "status")


def verify_batch(b):
    """Own copy vs shared engine on the same bars, all history. Returns a result row."""
    d = os.path.join(MB, b["dir"]); f = os.path.join(d, b.get("engine", "engine_rb") + ".py")
    row = {"id": b["id"], "dir": b["dir"], "at": _now()}
    if not os.path.exists(f):
        row.update(state="no engine file"); return row
    if is_shim(f):
        row.update(state="already shared"); return row
    row["copy"] = KNOWN.get(_md5(f), "unknown " + _md5(f)[:8])
    t0 = time.time()
    pin = {}                                   # same bars for both runs
    A, ea = _run(b["id"], None, pin)
    B, eb = _run(b["id"], shared(), pin)
    diff = []
    for k in sorted(set(A) | set(B)):
        a, c = A.get(k), B.get(k)
        if a is None or c is None:
            diff.append({"trade": k, "own": bool(a), "shared": bool(c)})
        elif any(a.get(x) != c.get(x) for x in FIELDS):
            diff.append({"trade": k, "field": [x for x in FIELDS if a.get(x) != c.get(x)]})
        if len(diff) >= 5:
            break
    row.update(trades=len(A), errors_own=len(ea), errors_shared=len(eb), diff=diff, secs=round(time.time() - t0, 1),
               err_sample=(ea or eb)[:2],
               state="identical" if not diff and len(ea) == len(eb) else "DIFFERENT")
    return row


def _report():
    try:
        return json.load(open(REPORT))
    except Exception:
        return {"batches": {}}


def _save(R):
    os.makedirs(STALE, exist_ok=True)
    tmp = REPORT + ".tmp"
    json.dump(R, open(tmp, "w"), indent=1, default=str)
    os.replace(tmp, REPORT)


def verify(ids=None, limit=None):
    R = _report(); n = 0
    for b in L._registry().get("batches", []):
        if ids and b["id"] not in ids:
            continue
        if not ids and R["batches"].get(b["id"], {}).get("state") in ("identical", "already shared", "switched"):
            continue
        try:
            row = verify_batch(b)
        except Exception as e:
            row = {"id": b["id"], "dir": b.get("dir"), "state": "check failed", "why": f"{type(e).__name__}: {e}"[:200], "at": _now()}
        R["batches"][b["id"]] = row; _save(R); n += 1
        print(row["id"], row["state"], row.get("trades"), row.get("copy"), row.get("secs"), flush=True)
        if limit and n >= limit:
            break
    return R


def _safe_without_trades(d, h):
    """A folder with no Lab batch (or no trades to compare): switch only if its copy is provably the same code.
    rb-2 copies ARE the shared engine; an rb-1 copy is the same unless the folder's code uses the exit_close keys rb-1 ignored."""
    v = KNOWN.get(h)
    if v is None:
        return False
    if v.startswith("rb-2"):
        return True
    for x in os.listdir(d):
        if x.endswith(".py") and x != "engine_rb.py" and "exit_close_" in open(os.path.join(d, x), errors="ignore").read():
            return False
    return True


def _switch(d):
    rel = os.path.relpath(d, os.path.join(MB, "experiments"))
    dest = os.path.join(STALE, rel); os.makedirs(dest, exist_ok=True)
    src = os.path.join(d, "engine_rb.py")
    shutil.copy2(src, os.path.join(dest, "engine_rb.py"))       # keep the old copy (deletion is off: copy, then overwrite in place)
    tmp = src + ".tmp"
    open(tmp, "w").write(SHIM)
    os.replace(tmp, src)


def migrate(verbose=True):
    R = _report(); by_dir = {os.path.join(MB, r["dir"]).rstrip("/"): r for r in R["batches"].values() if r.get("dir")}
    done, kept = [], []
    for d, h in sorted(copies().items()):
        r = by_dir.get(d.rstrip("/"))
        ok = False
        if r is not None:
            ok = r.get("state") == "identical" and (r.get("trades", 0) > 0 or _safe_without_trades(d, h))
        else:
            ok = _safe_without_trades(d, h)
        if ok:
            _switch(d); done.append(os.path.relpath(d, MB))
            if r is not None:
                r["state"] = "switched"; r["switched_at"] = _now()
        else:
            kept.append({"dir": os.path.relpath(d, MB), "copy": KNOWN.get(h, "unknown " + h[:8]),
                         "why": (r or {}).get("state", "not in the Lab and not provably the same code")})
    R["kept_own_copy"] = kept
    R["last_migrate"] = {"at": _now(), "switched": len(done)}
    _save(R)
    if verbose:
        print("switched", len(done), "kept", len(kept))
        for k in kept:
            print("  kept", k)
    return done, kept


def auto(max_batches=3):
    """After each Lab run: any NEW engine copy a researcher wrote is checked and switched (at most a few per run)."""
    left = copies()
    if not left:
        return {"copies": 0}
    reg = {os.path.join(MB, b["dir"]).rstrip("/"): b for b in L._registry().get("batches", [])}
    todo = [reg[d.rstrip("/")]["id"] for d in left if d.rstrip("/") in reg][:max_batches]
    if todo:
        verify(ids=set(todo))
    migrate(verbose=False)
    return {"copies": len(copies())}


_T = {"thread": None}


def start(cmd="verify"):
    """Run verify (then migrate) in a background thread inside the job worker - it has the live data the Lab uses."""
    import threading
    t = _T.get("thread")
    if t is not None and t.is_alive():
        return {"running": True}
    def job():
        try:
            verify()
            if cmd == "verify_migrate":
                migrate(verbose=False)
        except Exception as e:
            R = _report(); R["thread_err"] = f"{type(e).__name__}: {e}"[:300]; _save(R)
    _T["thread"] = threading.Thread(target=job, name="engine_unify", daemon=True); _T["thread"].start()
    return {"started": cmd}


def status():
    R = _report()
    return {"copies_left": copies(), "kept": R.get("kept_own_copy", []), "last": R.get("last_migrate"),
            "different": [r for r in R["batches"].values() if r.get("state") == "DIFFERENT"]}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "verify":
        verify(ids=set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None)
    elif cmd == "migrate":
        migrate()
    else:
        print(json.dumps(status(), indent=1, default=str)[:3000])
