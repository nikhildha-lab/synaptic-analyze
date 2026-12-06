"""SELF RESTART (2026-11-29, Nikhil: "Restart the app from your end .. I'm not at my desk").
A restart asked for by a file, so the app can be restarted without anyone at the Mac:
  data_store/livedesk/restart_request.json  {"at": ..., "by": ..., "why": ...}   (written by Claude / a person)
On the next live-desk tick this module (called from app/tradelog.tick):
  1. renames the request to restart_request.json.handled (one-shot - the new app never restarts again because of it);
  2. starts a small detached helper that waits until port 8050 is free, then - only if nothing has taken the port meanwhile
     (the Start Synaptic watcher may already have restarted it) - starts ./run_market_pulse.sh --no-browser, like Start Synaptic does;
  3. stops this app (SIGTERM). Paper / research only - no trading state is lost (every module keeps its state on disk).
Log: data_store/livedesk/restart_log.jsonl."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REQ = os.path.join(ROOT, "data_store", "livedesk", "restart_request.json")
LOG = os.path.join(ROOT, "data_store", "livedesk", "restart_log.jsonl")
PORT = 8050

HELPER = r'''
cd "{root}" || exit 1
free() {{ ! lsof -tiTCP:{port} -sTCP:LISTEN >/dev/null 2>&1; }}
for i in $(seq 1 180); do free && break; sleep 1; done
sleep 4
if free; then
  echo "[$(date '+%H:%M:%S')] self-restart: starting Market Pulse" >> logs/market_pulse.log
  nohup ./run_market_pulse.sh --no-browser >> logs/market_pulse.log 2>&1 &
  echo '{{"at": "'"$(date '+%Y-%m-%d %H:%M:%S')"'", "event": "helper started a new app"}}' >> "{log}"
else
  echo '{{"at": "'"$(date '+%Y-%m-%d %H:%M:%S')"'", "event": "port already taken (the Start Synaptic watcher restarted it) - nothing to do"}}' >> "{log}"
fi
'''


def _log(d):
    try:
        with open(LOG, "a") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "pid": os.getpid(), **d}) + "\n")
    except Exception:
        pass


def tick():
    if not os.path.exists(REQ):
        return
    try:
        req = json.load(open(REQ))
    except Exception:
        req = {}
    try:
        os.replace(REQ, REQ + ".handled")          # one-shot, before anything else
    except Exception as e:
        _log({"event": "could not take the request", "err": str(e)[:150]}); return
    try:
        subprocess.Popen(["/bin/bash", "-c", HELPER.format(root=ROOT, port=PORT, log=LOG)], cwd=ROOT, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        _log({"event": "helper did not start - NOT stopping the app", "err": str(e)[:150], "request": req}); return
    _log({"event": "stopping the app for a restart", "request": req})
    time.sleep(1)
    os.kill(os.getpid(), signal.SIGTERM)
