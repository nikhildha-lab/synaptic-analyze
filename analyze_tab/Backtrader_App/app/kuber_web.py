"""
Kuber AI tab - web routes for app/server.py (2026-11-14).

    GET  /kuber               the Kuber AI page (dashboard/kuber.html), shown inside the dashboard's Kuber AI tab
    GET  /api/kuber/all       every collection in data_store/kuber/db (the page polls this)
    POST /api/kuber/write     a write from the page: {op: set|update|delete|add, collection, doc_id, data}

The page may only write the things a person does on it (add a strategy, push a signal, save a portfolio,
ask for a score). Everything else is written by the scheduled tasks through scripts/kuber_db.py.
Paper portfolios only. Nothing here places orders.
"""
from __future__ import annotations

import json
import os

import kuber_store as KS

PAGE = os.path.join(KS.ROOT, "dashboard", "kuber.html")
PAGE_WRITABLE = {"strategies", "strat_signals", "portfolios", "score_requests"}


def _json(h, code: int, obj) -> None:
    h._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode(), "application/json")


def handle_get(h, path: str) -> bool:
    if path in ("/kuber", "/kuber/"):
        if not os.path.exists(PAGE):
            h._send(404, b"dashboard/kuber.html is missing", "text/plain")
        else:
            h._send(200, open(PAGE, "rb").read(), "text/html; charset=utf-8")
        return True
    if path == "/api/kuber/all":
        _json(h, 200, {"as_of": KS._now(), "db": KS.dump_all()})
        return True
    return False


def handle_post(h, path: str) -> bool:
    if path != "/api/kuber/write":
        return False
    origin = h.headers.get("Origin") or ""
    if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
        _json(h, 403, {"error": "forbidden"})
        return True
    n = int(h.headers.get("Content-Length") or 0)
    if n > 2_000_000:
        _json(h, 413, {"error": "too large"})
        return True
    try:
        w = json.loads(h.rfile.read(n).decode() or "{}")
        op, coll = w.get("op"), w.get("collection")
        if coll not in PAGE_WRITABLE:
            _json(h, 403, {"error": f"the page cannot write {coll!r}"})
            return True
        doc_id = w.get("doc_id")
        if op == "add":
            op, doc_id = "set", KS.new_id()
        cur = KS.get(coll, doc_id) if doc_id else None
        res = KS.write(op, coll, doc_id, w.get("data"), cur["version"] if cur else None)   # the page's write wins
        _json(h, 200, {"ok": True, **res})
    except (KS.Conflict, KeyError, ValueError) as e:
        _json(h, 400, {"error": str(e)})
    except Exception as e:  # noqa: BLE001
        _json(h, 500, {"error": str(e)[:300]})
    return True
