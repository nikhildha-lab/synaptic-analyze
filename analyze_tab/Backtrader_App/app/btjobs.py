"""BACKTEST EXPORT JOBS run on the Mac (2026-12-02, Nikhil: "not sure how backtesting was conducted .. looks nonsense").
Some research exporters need the Mac's network (Binance / Yahoo bars) and its MASTER_BACKTESTER path, which the Claude VM does not
have. A one-shot request file asks the running app to run one of them:
  data_store/livedesk/btjobs/request.json  {"job": "bt_to_ideas", "ids": ["LG018", ...], "budget": 600, "by": ..., "why": ...}
On the next live-desk tick (app/tradelog.tick) the request is renamed to request.json.taken, the job runs in a background thread,
and the result is written to data_store/livedesk/btjobs/last.json (+ a line in log.jsonl). Only the listed whitelisted jobs run.
Research data only - nothing is traded."""
from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
import contextlib
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data_store", "livedesk", "btjobs")
REQ = os.path.join(OUT, "request.json")
IST = timezone(timedelta(hours=5, minutes=30))
_RUN = {"t": None}


def _mb():
    for c in (os.environ.get("MASTER_BACKTESTER"), os.path.expanduser("~/Documents/MASTER_BACKTESTER"),
              os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER"))):
        if c and os.path.isdir(c):
            return c
    return None


def _now():
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def _write(name, obj):
    os.makedirs(OUT, exist_ok=True)
    tmp = os.path.join(OUT, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, default=str)
    os.replace(tmp, os.path.join(OUT, name))


def _job(req):
    mb = _mb(); res = {"job": req.get("job"), "ids": req.get("ids"), "started": _now(), "mb": mb}
    buf = io.StringIO()
    try:
        if not mb:
            raise RuntimeError("MASTER_BACKTESTER folder not found")
        os.environ.setdefault("MASTER_BACKTESTER", mb)
        if req.get("job") == "bt_to_ideas":
            ids = [str(x) for x in (req.get("ids") or []) if str(x).startswith("LG")]
            if not ids:
                raise RuntimeError("no LG ids given")
            with open(os.path.join(mb, "data", "idea_trades", "_run_bt_to_ideas"), "w") as f:
                f.write(" ".join(ids))
            sys.path.insert(0, os.path.join(mb, "tools"))
            import importlib.util
            spec = importlib.util.spec_from_file_location("bt_to_ideas_job", os.path.join(mb, "tools", "bt_to_ideas.py"))
            mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            cwd = os.getcwd()
            try:
                os.chdir(ROOT)
                with contextlib.redirect_stdout(buf):
                    mod.main(float(req.get("budget") or 600))
            finally:
                os.chdir(cwd)
            out = {}
            for i in ids:
                try:
                    T = json.load(open(os.path.join(mb, "data", "idea_trades", i + ".json"))).get("trades") or []
                    out[i] = {"trades": len(T), "with_pieces": sum(1 for t in T if t.get("pieces"))}
                except Exception as e:
                    out[i] = {"error": str(e)[:120]}
            res["files"] = out
        elif req.get("job") == "fwdcheck":                  # 2026-12-02: forward-test trigger check (app/fwdcheck.py), read only
            import importlib
            FCK = importlib.import_module("fwdcheck"); FCK = importlib.reload(FCK)
            with contextlib.redirect_stdout(buf):
                res["files"] = FCK.main(float(req.get("budget") or 3000), req.get("from") or "2026-09-01", req.get("out"))
        elif req.get("job") == "fwdcarrytest":              # 2026-12-02: dry run of the carried-position change (no Lab writes)
            import importlib
            FCK = importlib.reload(importlib.import_module("fwdcheck"))
            res["files"] = FCK.carrytest()
        else:
            raise RuntimeError(f"unknown job {req.get('job')!r}")
        res["ok"] = True
    except Exception as e:
        res["ok"] = False; res["error"] = f"{type(e).__name__}: {e}"[:300]
    res["output"] = buf.getvalue()[-3000:]; res["finished"] = _now()
    _write("last.json", res)
    try:
        with open(os.path.join(OUT, "log.jsonl"), "a") as f:
            f.write(json.dumps({k: res.get(k) for k in ("job", "ids", "started", "finished", "ok", "error", "files")}, default=str) + "\n")
    except Exception:
        pass


def tick():
    if not os.path.exists(REQ) or (_RUN["t"] and _RUN["t"].is_alive()):
        return
    try:
        req = json.load(open(REQ))
    except Exception:
        req = {}
    os.replace(REQ, REQ + ".taken")
    _write("last.json", {"job": req.get("job"), "ids": req.get("ids"), "started": _now(), "running": True})
    _RUN["t"] = threading.Thread(target=_job, args=(req,), daemon=True, name="btjobs")
    _RUN["t"].start()
