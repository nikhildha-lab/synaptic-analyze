"""Starts MASTER_BACKTESTER/tools/stock_topup.py (2026-11-22, Nikhil: "yes download data"): once a day after 17:30 IST from the Kairos Lab
run, or now on request (regimeboard_detail?group=_labview&sym=topup). Low priority (nice 10), its own lock, never blocks the app."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MB = os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER")
TOOL = os.path.join(MB, "tools", "stock_topup.py")
STATE = os.path.join(MB, "data", "stock_topup_state.json")
LOG = os.path.join(MB, "data", "stock_topup.log")
IST = timezone(timedelta(hours=5, minutes=30))
_P: dict = globals().get("_P") or {"p": None}


def running():
    p = _P.get("p")
    return p is not None and p.poll() is None


def start(force=False, part="all"):
    if running():
        return "running"
    st = status()
    now = datetime.now(IST)
    if not force and (st.get("last_day") == now.strftime("%Y-%m-%d") or (now.hour, now.minute) < (17, 30)):
        return "not due"
    out = open(os.path.join(MB, "data", "stock_topup.out"), "a")
    _P["p"] = subprocess.Popen(["nice", "-n", "10", sys.executable, TOOL, part], cwd=MB, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    return "started"


def status():
    try:
        st = json.load(open(STATE))
    except Exception:
        st = {}
    try:
        with open(LOG) as f:
            st["log"] = f.readlines()[-8:]
    except Exception:
        st["log"] = []
    st["running"] = running()
    return st


def stop():
    p = _P.get("p")
    if p is not None and p.poll() is None:
        p.terminate()
        return "stopped"
    return "not running"
