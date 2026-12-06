"""2026-11-24 (Nikhil: "clean up with a proper short name and don't mention stop or market in the names - rules are in the
rule book; we can have strategy_id for unique identification"). One short name per strategy, used by the Backtest and Ideas
pages. Hand-fixed names live in OVERRIDE (edit here)."""
import re

# Kairos Book rules that have no research ID: display ID + name
RULE_ID = {"lab_qph": "QPH", "ras": "RAS", "emapb_cs": "EPB-CS", "emapb_1h_cs": "EPB-CS1", "emapbv3_4h": "EPB3", "t55": "T55",
           "n5m": "N5M", "s261123_1_bnf": "S261123-1"}
OVERRIDE = {
    "QPH": "30-Day High Breakout", "RAS": "Reinforced Average", "EPB-CS": "EMA Pullback Calm Shorts", "EPB-CS1": "EMA Pullback Calm Shorts Fast",
    "EPB3": "EMA Pullback v3", "T55": "Trend 55", "N5M": "Momentum 12-1 Basket", "S261123-1": "BNF 25-Day Average Dip Buy",
    "S02": "Momentum Expansion", "S04": "Trend Resumption After Squeeze", "S07": "Donchian 20 Breakout",
    "X582": "Taker-Flow Imbalance Continuation", "X206": "Ease Of Movement Zero Cross", "X289": "BTC-Lead Alt Catch-Up",
    "SL02": "Turn-Of-Month Long", "X241": "Guppy Ribbon Compression Breakout", "X627": "Earnings Announcement Drift",
    "X188": "TRIX Signal Cross", "X191": "Coppock Roll-Over Short", "X192": "Williams Alligator Alignment", "X232": "Keltner Channel Breakout",
    "X243": "Producer-Stock Lead", "X262": "Connors %b Pullback", "X286": "Month-End Rebalancing Reversal", "X338": "Tax-Loss Reversal",
    "X174": "Weekend Move Fade", "LG040": "8020 Mean Reversion", "TT759": "Ichimoku Kinko Hyo", "TU718": "Golden Cross VWMA & EMA", "RG13": "Connors %b Pullback (Sideways Regime)", "LG018": "5 EMA Game Changer",
}
MARKET = r"(?:crypto|india|indian|us|u\.s\.|index|indices|metals?|perps?|gold|silver|crude|nifty(?: 500| 50)?|bank ?nifty|nse|btc|eth|sol|bitcoin|spx|ndx|es|nq|stocks?|futures|equit(?:y|ies)|etfs?)"
TF = r"(?:1d|4h|1h|15m|30m|5m|1m|d1|h4|daily|weekly|monthly|intraday)"


def display_id(key):
    if key.startswith("rule:"):
        return RULE_ID.get(key[5:], key[5:].upper())
    return key


def short(label, key):
    """'X289 Crypto 4H BTC-Lead Alt Catch-Up Both Sides' -> 'BTC-Lead Alt Catch-Up'."""
    sid = display_id(key)
    if sid in OVERRIDE:
        return OVERRIDE[sid]
    t = str(label or "")
    t = re.sub(r"^\s*" + re.escape(key) + r"[A-Za-z]?\b\s*[-:·]*\s*", "", t)                 # leading ID (X232E -> X232)
    t = re.sub(r"^\s*[A-Z]{1,3}\d{2,6}(?:-\d{1,3})?[A-Za-z]?\b\s*[-:·]*\s*", "", t)
    t = re.sub(r"\(TradingView port\)", "", t)
    if " -- " in t:                                                                         # 'carver_skew -- Turtle series ...'
        head = t.split(" -- ")[0].strip()
        t = head.replace("_", " ").title() if re.fullmatch(r"[a-z0-9_]+", head) else head
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}", " ", t)                                  # (daily, both sides) [Author]
    if " - " in t:
        a_, b_ = t.split(" - ", 1)
        core = re.sub(r"(?i)\b(?:the|a|my|strategy|strat|system|simple)\b", " ", a_).strip()
        generic = re.fullmatch(r"(?i)\s*[\d.]*\s*(?:" + MARKET + r")?\s*", core) is not None or len(core.split()) <= 1
        t = b_ if (generic or len(a_.strip()) < 6) and len(b_.strip()) >= 6 else a_
    if ":" in t and len(t.split(":")[0].strip()) >= 6:
        t = t.split(":")[0]
    t = re.sub(r"(?i)\+\s*\d*(?:\.\d+)?\s*x?\s*atr\s*stop|\+\s*stop|with (?:an? )?(?:atr )?(?:trail(?:ing)? )?stop(?: loss)?|\bsl/tp\b|\btp/sl\b", " ", t)
    t = re.sub(r"(?i)\b(?:both sides|long ?/ ?short|long only|short only|market[- ]neutral|out[- ]of[- ]sample.*|confirmation.*|frozen.*)", " ", t)
    t = re.sub(r"(?i)^(?:\s*(?:" + MARKET + r"|" + TF + r")\b[\s,/&-]*)+", "", t)          # leading market / timeframe words
    t = re.sub(r"(?i)\b" + TF + r"\b", " ", t)
    t = re.sub(r"(?i)\b(?:strategy|strat|system|setup)\b\s*$", "", t.strip())
    t = re.sub(r"(?i)^(?:strategy|strat)\b\s*", "", t.strip())
    t = re.sub(r"\s{2,}", " ", t).strip(" -:·,/&+")
    if len(t) < 3:
        t = "Strategy " + sid
    small = {"with", "and", "of", "the", "in", "on", "at", "to", "vs", "for", "or", "by", "a"}
    ws = t.split()
    t = " ".join(w if (i and w.lower() in small) else (w[:1].upper() + w[1:] if w[:1].islower() else w) for i, w in enumerate(ws))
    return t[:60]
