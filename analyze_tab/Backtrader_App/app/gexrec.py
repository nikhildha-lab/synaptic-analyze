"""CRYPTO GEX RECORDER bridge (2026-11-25, Nikhil: "yes create a new folder also").
The recorder lives in MASTER_BACKTESTER/crypto_gex/recorder.py (with its README: frozen definitions + test plan). This bridge
loads it from there (reloaded when that file changes) and is called from the live-desk loop via app/tradelog.tick, so it runs
without a dashboard restart. It saves Deribit's public options board once per UTC hour. Paper research only."""
from __future__ import annotations

import importlib.util
import os

_M = {"mod": None, "mt": None}


def _path():
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.normpath(os.path.join(here, "..", "..", "..", "MASTER_BACKTESTER", "crypto_gex", "recorder.py")),
              os.path.expanduser("~/Documents/MASTER_BACKTESTER/crypto_gex/recorder.py")):
        if os.path.exists(p):
            return p
    return None


def rec():
    p = _path()
    if not p:
        return None
    mt = os.path.getmtime(p)
    if _M["mod"] is None or _M["mt"] != mt:
        spec = importlib.util.spec_from_file_location("crypto_gex_recorder", p)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        _M["mod"], _M["mt"] = m, mt
    return _M["mod"]


def tick():
    m = rec()
    if m is not None:
        m.tick()
