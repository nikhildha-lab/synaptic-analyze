"""KAIROS LAB BACKTEST GATE (2026-11-19, Nikhil: "kairos lab should show failed backtested strategy, should not be queued for testing").

Until 18 Nov the Lab forward-tested EVERY setup, pass or fail. From 19 Nov a setup whose BACKTEST failed is shown in the Lab as
"Failed Backtest" and is NOT run forward any more (its forward trades so far are kept as history; open ones are marked stopped).

Where each kind of setup gets its backtest verdict (read only):
  lab  (researcher batches, ids like X171, X145GC, C07)  Backtrader_App/app/agents/registry.csv - the LATEST judged row for that id
       (Re-test / Confirm rows included; QUEUED rows are not a verdict). Failed = FAIL..., BROKEN, RETIRED..., NOT CONFIRMED,
       or a PROVISIONAL row whose notes say "PROVISIONAL -> NOT CONFIRMED". Confirmation ids C<nnn><market> use "Confirm X<nnn>".
  bt   research75 / classics                          experiments/research75/results_single.csv, experiments/classics/results_classics.csv
       ("pass" per market): a market that failed is skipped; a setup with no passing market is Failed Backtest.
       strategies/<name> legs                         kept (they are the backtester's own documented legs)
  tv   TradingView ports                              tradingview/library.json card verdict FAIL (or Qualified on other markets only),
                                                      or the Tuner's own test-period PF <= 1
  book 30-strategy book                               experiments/book30/out/verdicts.json starting "FAIL"
  ft / oiacc                                          their own verdict string starting "FAIL"
Not judged yet (only QUEUED, or no record found) = still runs, labelled "Not Judged". Dashboard paper rules are never gated.
"""
from __future__ import annotations

import csv
import json
import os
import re
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
MB = os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER")
_C: dict = globals().get("_C") or {"t": 0.0, "g": None}
# 2026-11-22: Scout ids S<yymmdd>-<n> (S261122-1) are ids too - before, they matched nothing and showed "Not Judged"
ID = re.compile(r"^\s*(?:Re-test |Retest |Tune |Confirm |Regime Gate:\s*)?(S\d{6}-\d+|[A-Z]{1,3}\d{1,4})[A-Za-z]*\b")
# MASTER_BACKTESTER/AUDIT_OCT2026.md "Drop / demote": artifacts of look-ahead / session-sliced charts; re-tested live-realistic they fail.
# 2026-11-21 (Nikhil: "backtest all of them right now"): 38 Lab strategies showed "Not Judged" because their Lab ids differ from the
# registry / findings ids (Scout ids S2611xx-n, research X37x on per-coin copies, regime gates RGn, Strategy Library SLnn, Kuber KSnn).
# They HAD been backtested; this maps each Lab id to its recorded result. Longest prefix wins. Source file in each line.
ALIAS = {
    "X373": ("Failed Backtest", True, "Wyckoff Spring (S261119-1): FAIL PF 0.98 BTC / 0.96 ETH / 0.94 SOL - FINDINGS_researcher_batch_2026-11-19_0610"),
    "X374": ("Failed Backtest", True, "Long/Short Ratio + Rising OI: FAIL 0 of 3 (BTC PF 1.13 fails best-3-out and quarters) - batch 2026-11-19_0610"),
    "X375": ("Failed Backtest", True, "BTC Weekend At 10-Day High (S261119-3): FAIL 0 of 1 - batch 2026-11-19_0610"),
    "X376": ("Failed Backtest", True, "Max-Pain Afternoon Drift (S261119-4): FAIL PF 0.66 Bank Nifty / 0.30 Nifty - batch 2026-11-19_0610"),
    "X379": ("Failed Backtest", True, "Bitcoin 22:00 UTC Two Hour Long (S261119-5): FAIL on BTC / ETH / SOL - batch 2026-11-19_0710"),
    "S261120-3": ("Failed Backtest", True, "Overnight-Ranked Intraday Reversal: FAIL PF 0.78 (2,512 days) - batch 2026-11-20_0610"),
    "S261121-1": ("Failed Backtest", True, "Noise-Area Momentum: FAIL Nifty PF 0.56 / Bank Nifty 0.55 - batch 2026-11-21_0610"),
    "S261121-4US": ("Failed Backtest", True, "Pocket Pivot US 500: PF 1.29 but 0 % vs random entries - batch 2026-11-21_0610"),
    "S261121-4IN": ("Failed Backtest", True, "Pocket Pivot Nifty 500: PF 2.21 PROVISIONAL, NOT CONFIRMED out of sample (registry 21 Nov)"),
    # 2026-11-22 (Nikhil: "push SOL strategy into Kairos Lab"): per-coin verdicts - the registry row says PROVISIONAL (SOL) / (BTC),
    # which the regex gave to every coin. Only the coin that passed is forward-tested.
    "X581BTC": ("Failed Backtest", True, "Smart-Money vs Crowd BTC: FAIL PF 1.04 / 244, 3x costs 0.87, random 78 % - batch 2026-11-21_1710"),
    "X581ETH": ("Failed Backtest", True, "Smart-Money vs Crowd ETH: FAIL PF 0.78 / 316, random 13 % - batch 2026-11-21_1710"),
    "X581SOL": ("Provisional", False, "Smart-Money vs Crowd SOL: PROVISIONAL PF 1.53 / 308, passes every check; confirmation = 15+ Lab forward trades, PF > 1.1 - batch 2026-11-21_1710"),
    "X582ETH": ("Failed Backtest", True, "Daily Taker-Flow Imbalance ETH: FAIL (random 94.2 %, k 1.5 neighbour 0.95) - batch 2026-11-21_1710"),
    "X582SOL": ("Failed Backtest", True, "Daily Taker-Flow Imbalance SOL: FAIL PF 0.94 / 91 - batch 2026-11-21_1710"),
    "X582BTC": ("Provisional", False, "Daily Taker-Flow Imbalance BTC: PROVISIONAL PF 1.77 / 110, passes every check - batch 2026-11-21_1710"),
    "RG7R": ("Provisional", False, "Regime gate skip High Volatility on ras: PROVISIONAL (gated 2.41 / 1.52); confirmation = 15+ gated Lab forward trades"),
    "RG8": ("Failed Backtest", True, "Regime gate X90 Bank Nifty: FAIL (registry 17 Nov)"),
    "RG13": ("Provisional", False, "Regime gate X262 Bank Nifty Sideways-Calm: PROVISIONAL PF 5.87 / 35; confirmation = 15+ Lab forward trades (~3 a year)"),
    "RG14": ("Failed Backtest", True, "Regime gate X285 XLI: FAIL (registry 20 Nov)"),
    "RG15": ("Failed Backtest", True, "Regime gate X274E ETH: FAIL (registry 21 Nov)"),
    "SL01": ("Failed Backtest", True, "Crypto Multi-Timeframe Trend Long: FAIL (quarters 16/34; recent 30 % PF 1.16) - strategy_library_2026_11_15"),
    "SL03": ("Failed Backtest", True, "Nifty / Bank Nifty Trend Blend: FAIL (no edge vs random entries) - strategy_library_2026_11_15"),
    "KS01": ("Passed Backtest", False, "Kuber swing kNN Trend Navigator: STILL PASSES vs Filter Only (registry 14 Nov)"),
    "KS02": ("Failed Backtest", True, "Kuber swing Ichimoku Kumo Twist: BROKEN - no gain vs Filter Only (registry 14 Nov)"),
    "KS03": ("Failed Backtest", True, "Kuber swing ICT Anchored Structures: BROKEN (registry 14 Nov)"),
    "KS04": ("Provisional", False, "Kuber swing Impulse MACD: WEAKENED (registry 14 Nov)"),
    "KS05": ("Provisional", False, "Kuber swing Kalman Trend Levels: WEAKENED (registry 14 Nov)"),
    "KS06": ("Provisional", False, "Kuber swing MA + ADX Accumulation: WEAKENED (registry 14 Nov)"),
    "KS07": ("Provisional", False, "Kuber swing RORO Oscillator: WEAKENED (registry 14 Nov)"),
    "KS08": ("Failed Backtest", True, "Kuber swing RSI Support / Resistance: BROKEN (registry 14 Nov)"),
    "KS09": ("Provisional", False, "Kuber swing SMC Premium / Discount: WEAKENED (registry 14 Nov)"),
    "KS10": ("Provisional", False, "Kuber swing Strategy Elite: WEAKENED (registry 14 Nov)"),
}


AUDIT_DROP = {
    "ict_liquidity_fvg": "Oct 2026 audit: dropped - ICT sweep + FVG (SOL 15m) out-of-sample PF 0.95 once session slicing was fixed",
    "smt_divergence": "Oct 2026 audit: dropped - SMT divergence used future pivots; walk-forward PF 1.17 (ETH, decayed) / 0.79 (BTC)",
    "momentum_breakout": "Oct 2026 audit: dropped - momentum SOL 1H out-of-sample PF 1.22, live-realistic PF 0.77",
    "martin_luke": "Oct 2026 audit: dropped - overfit to the 2023-26 tuning window (fails on earlier unseen years)",
    "pbd_market_profile": "Oct 2026 audit: dropped - overfit to the 2023-26 tuning window (fails on earlier unseen years)",
    # MASTER_BACKTESTER/INCIDENT_REPORT_SESSION_BACKTEST.md (7 Oct 2026): built on session-only bars
    "smc_liquidity_hunt": "Oct 2026 incident report: SMC liquidity hunt was tested on session-only bars; live-realistic re-test PF 0.71 (BTC 1H, 2022-26) / 0.96 (ETH 4H)",
    "eth_bos_blueprint": "Oct 2026 incident report: ETH break-of-structure 15m was built on session-only bars - its results are not valid",
}
FAILED = ("FAIL", "BROKEN", "RETIRED", "NOT CONFIRMED", "NO EDGE", "REJECT")
# 2026-11-22 (Nikhil: "50 winning strategies are not moving to Kairos Lab - don't make mistakes like these"): re-tests of ONE market
# ("Re-test near miss X246NDX: ...") were invisible to ID (the words "near miss" stop the match), so X246NDX / X192E / X191E stayed
# "Failed Backtest" after they were CONFIRMED. These rows now give a verdict for that exact Lab id (base + market letters).
NEAR = re.compile(r"^\s*(?:Re-?test|Retest|Confirm)\s+near miss\s+([A-Z]{1,3}\d{1,4}[A-Z]*)\b", re.I)


def _bad(verdict: str, notes: str = "") -> bool:
    v = (verdict or "").strip().upper()
    if v.startswith(FAILED) or "NOT CONFIRMED" in v:
        return True
    return v.startswith("PROVISIONAL") and "PROVISIONAL -> NOT CONFIRMED" in (notes or "").upper()


def _judged(verdict: str) -> bool:
    v = (verdict or "").strip().upper()
    return bool(v) and not v.startswith("QUEUED")


def _j(p, d):
    try:
        return json.load(open(p))
    except Exception:
        return d


class Gate:
    def __init__(self):
        self.lab, self.conf, self.full = {}, {}, {}
        try:
            rows = list(csv.DictReader(open(REG, encoding="utf-8")))
        except Exception:
            rows = []
        for r in rows:                                          # file order = time order: later rows win
            idea, v, notes = r.get("idea") or "", r.get("verdict") or "", r.get("notes") or ""
            nm = NEAR.match(idea)
            if nm and _judged(v):                                # per-market re-test: verdict for that Lab id only
                self.full[nm.group(1).upper()] = (v.strip()[:60], _bad(v, notes), r.get("date", ""))
                continue
            m = ID.match(idea)
            if not m or not _judged(v):
                continue
            if idea.startswith("Regime Gate") and not m.group(1).startswith("RG"):
                continue                                        # 2026-11-22: a failed regime GATE on X560IN is not a verdict on X560 itself
            base = m.group(1)
            rec = (v.strip()[:60], _bad(v, notes), r.get("date", ""))
            if idea.strip().startswith("Confirm "):
                self.conf[base] = rec
            self.lab[base] = rec
            if _bad("", notes) and base in self.lab:            # original row later marked "PROVISIONAL -> NOT CONFIRMED"
                self.lab[base] = (v.strip()[:60] + " -> NOT CONFIRMED", True, r.get("date", ""))
        self.mk = {}                                            # (script, num) -> {market: pass}
        for sc, f in (("r75", "experiments/research75/results_single.csv"), ("cls", "experiments/classics/results_classics.csv")):
            try:
                for r in csv.DictReader(open(os.path.join(MB, f), encoding="utf-8")):
                    self.mk.setdefault((sc, r["num"]), {})[str(r["market"]).upper()] = str(r.get("pass")).strip().lower() == "true"
            except Exception:
                pass
        self.tv = {}
        cards = _j(os.path.join(MB, "tradingview", "library.json"), {}).get("cards") or []
        cards = {c.get("port") or c.get("id"): c for c in (cards if isinstance(cards, list) else cards.values())}
        for v in _j(os.path.join(MB, "tradingview", "tuner", "forward.json"), {}).get("variants", []):
            short = v["strategy"].split("_")[0] if v["strategy"][:1] == "r" and v["strategy"][1:4].isdigit() else v["strategy"]
            sid = f"tv:{short}:{v['market']}:{v['tf']}:{v['variant']}"
            c = cards.get(v["strategy"]) or {}
            q = [str(x).upper() for x in (c.get("qualified_on") or [])]
            pf = v.get("backtest_test_pf")
            if str(c.get("verdict") or "").upper().startswith("FAIL"):
                self.tv[sid] = ("TradingView gauntlet FAIL", True)
            elif q and not any(v["market"].upper().startswith(x.replace("USDT", "")) for x in q):
                self.tv[sid] = (f"qualified only on {', '.join(q)[:40]}", True)
            elif pf is not None and float(pf) <= 1.0:
                self.tv[sid] = (f"Tuner test PF {pf}", True)
            else:
                self.tv[sid] = (f"Tuner: {v.get('verdict')} (test PF {pf})", False)
        self.book = {k: (str(v)[:60], str(v).upper().startswith("FAIL"))
                     for k, v in _j(os.path.join(MB, "experiments", "book30", "out", "verdicts.json"), {}).items()}

    # ---- one answer per Lab strategy id ----
    def verdict(self, sid: str, meta: dict | None = None):
        """-> (label, failed: bool, why). label: Failed Backtest / Passed Backtest / Not Judged / Paused.
        24 Nov: a research failure keeps its "Failed Backtest" label; otherwise the Backtest tab can pause it (app/fwdpause.py)."""
        own = self._own(sid, meta)
        if own[1]:
            try:                                 # 24 Nov (Nikhil: "not aligned"): the Backtest tab badge wins over an older research verdict
                import importlib, sys as _s
                P = _s.modules.get("fwdpause") or importlib.import_module("fwdpause")
                if hasattr(P, "forward_ok") and P.forward_ok(str(sid)):
                    b = P.backtest_stats(str(sid)) or {}
                    return ("Passed Backtest", False, f"Backtest tab: Passed ({b.get('key')}) - overrides the older research verdict: {own[2]}"[:200])
            except Exception:
                pass
            return own
        try:                                     # 2026-11-24 (Nikhil: "pause wherever it makes sense"): screened out by the Backtest tab
            import importlib, sys as _s
            P = _s.modules.get("fwdpause") or importlib.import_module("fwdpause")
            if getattr(P, "_MT", None) != os.path.getmtime(P.__file__):
                P = importlib.reload(P); P._MT = os.path.getmtime(P.__file__)
            why = P.reason(str(sid))
            if why:
                return ("Paused", True, why)
        except Exception:
            pass
        return own

    def _own(self, sid: str, meta: dict | None = None):
        meta = meta or {}
        s = str(sid)
        if s.startswith("dash:"):
            return ("Live Rule", False, "dashboard paper rule - not gated")
        if s.startswith("tv:"):
            v = self.tv.get(s)
            return ("Not Judged", False, "no Tuner record") if not v else (("Failed Backtest" if v[1] else "Train/Test Only"), v[1], v[0])
        if s.startswith("book:"):
            v = self.book.get(s.split(":", 1)[1].split("@")[0])
            return ("Not Judged", False, "no verdict") if not v else (("Failed Backtest" if v[1] else "Passed Backtest"), v[1], v[0])
        if s.startswith(("ft:", "oiacc")):
            v = str(meta.get("verdict") or "")
            return ("Not Judged", False, "no verdict") if not v else (("Failed Backtest" if _bad(v) else "Passed Backtest"), _bad(v), v[:60])
        if s.startswith(("r75:", "cls:")):
            sc, num = s.split(":", 1)
            mk = self.mk.get((sc, num))
            if not mk:
                return ("Not Judged", False, "no results row")
            ok = sorted(k for k, v in mk.items() if v)
            return ("Passed Backtest", False, "passed on " + ", ".join(ok)) if ok else ("Failed Backtest", True, "failed on every market tested")
        if s.startswith("leg:"):
            nm = s.split(":", 1)[1]
            if nm in AUDIT_DROP:                                   # 21 Nov: legs the Oct 2026 audit dropped are failed backtests
                return ("Failed Backtest", True, AUDIT_DROP[nm])
            return ("Passed Backtest", False, "backtester leg (engine/leg_registry)")
        eid = s.split("@")[0]
        for k in sorted(ALIAS, key=len, reverse=True):              # 2026-11-21: Lab ids whose results sit under another id
            if eid.startswith(k):
                return ALIAS[k]
        for k in sorted(self.full, key=len, reverse=True):          # 2026-11-22: per-market near-miss re-tests (X246NDX@7 <- X246NDX)
            if eid.startswith(k) and not eid[len(k):len(k) + 1].isalnum():
                v = self.full[k]
                lab = "Failed Backtest" if v[1] else "Provisional" if v[0].upper().startswith("PROVISIONAL") else "Passed Backtest"
                return (lab, v[1], f"{v[0]} - re-test of {k} ({v[2]})")
        m = re.match(r"(S)(\d{6}-\d+)", eid) or re.match(r"([A-Z]{1,3})(\d{1,4})", eid)
        if not m:
            return ("Not Judged", False, "no registry id")
        base = m.group(1) + m.group(2)
        v = self.lab.get(base)
        if v is None and m.group(1) == "C" and len(m.group(2)) >= 3:
            v = self.conf.get("X" + m.group(2))                  # C171ADA = the confirmation run of X171
        if v is None:
            return ("Not Judged", False, "not judged yet in the registry")
        lab = "Failed Backtest" if v[1] else "Provisional" if v[0].upper().startswith("PROVISIONAL") else "Passed Backtest"
        return (lab, v[1], f"{v[0]} ({v[2]})")

    def failed(self, sid, meta=None) -> bool:
        try:
            return self.verdict(sid, meta)[1]
        except Exception:
            return False

    def market_failed(self, sid: str, market: str) -> bool:
        """research75 / classics: skip a market whose own backtest failed."""
        if not str(sid).startswith(("r75:", "cls:")):
            return False
        mk = self.mk.get(tuple(str(sid).split(":", 1))) or {}
        return mk.get(str(market).upper()) is False


def gate(ttl: int = 600) -> Gate:
    if _C["g"] is None or time.time() - _C["t"] > ttl:
        _C["g"], _C["t"] = Gate(), time.time()
    return _C["g"]


class Skip(dict):
    """`sid in skip` is True for retired setups AND for setups whose backtest failed. Writes go to the real retired dict."""
    def __init__(self, retired: dict, g: Gate):
        super().__init__(retired)
        self._g = g

    def __contains__(self, k):
        return dict.__contains__(self, k) or self._g.failed(k)
