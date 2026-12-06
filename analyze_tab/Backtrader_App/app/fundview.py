"""
FUNDAMENTALS - company page for NSE stocks (2026-12-06, Nikhil: "Build rest of the pages"; plan doc "Synaptic Research Pages: Revamp Plan",
Fundamentals section; universe: Nifty 500 + F&O stocks).

Data (read only):
  results : MASTER_BACKTESTER/data/nse_fundamentals/fundamentals_quarterly.csv - NSE XBRL quarterly results, 1,163 stocks, 2018 -> Sep 2026,
            with the date each result became public. Units differ by filing (lakhs / crores / millions / billions / rupees; newer
            "Integrated Filing" rows give none): every row is put in Rs crore; a row with no unit takes the factor that makes its revenue
            continuous with the company's nearest row that has a unit.
  prices  : MASTER_BACKTESTER/data/nse_nifty500/nifty500_daily_part*.csv (split / bonus adjusted closes) -> market cap = price x the latest
            share count (paid-up capital / face value); P/E = market cap / trailing-12-month profit to owners (correct across splits).
  sectors : MASTER_BACKTESTER/data/nse_nifty500/ind_nifty500list.csv (NSE industry) for peers.
Output per stock: scorecard (Growth, Profitability, Balance Sheet, Valuation graded A-E against the whole universe), latest result card,
last 8 quarters, 8 fiscal years, P/E band (5 years, point in time: only results public by each month end), peers. Banks get their own
lines (NPA, deposits, advances) and are graded without debt ratios. Not advice.
"""
from __future__ import annotations

import glob
import math
import os
import time


import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
MB_CANDIDATES = [os.path.normpath(os.path.join(HERE, "..", "..", "..", "MASTER_BACKTESTER")), os.path.expanduser("~/Documents/MASTER_BACKTESTER")]
UNIT = {"lakhs": 0.01, "crores": 1.0, "millions": 0.1, "billions": 100.0, "actual": 1e-7}
MONEY = ["revenue", "other_income", "total_income", "interest_earned", "finance_cost", "depreciation", "employee_cost", "total_expenses",
         "provisions", "exceptional", "pbt", "tax", "pat", "pat_owners", "paid_up_capital", "total_assets", "equity_owners", "equity_total",
         "borrowings_noncurrent", "borrowings_current", "borrowings_bank", "deposits", "advances", "cash", "inventories", "trade_receivables"]
_C: dict = globals().get("_C") or {}


def _mb():
    for p in MB_CANDIDATES:
        if os.path.isdir(p):
            return p
    return MB_CANDIDATES[0]


def _num(x):
    try:
        v = float(x)
        return None if math.isnan(v) or math.isinf(v) else v
    except Exception:
        return None


# ------------------------------------------------------------------ loading
def _results():
    p = os.path.join(_mb(), "data", "nse_fundamentals", "fundamentals_quarterly.csv")
    mt = os.path.getmtime(p)
    if _C.get("res_mt") == mt:
        return _C["res"]
    d = pd.read_csv(p, low_memory=False)
    d = d[(d.period_type == "Quarterly") & (d.months.fillna(3) == 3) & d.quarter_end.notna()].copy()
    # one row per company and quarter: consolidated if the company files it for that quarter, the latest filing (revisions win)
    d["cons"] = (d.basis == "Consolidated").astype(int)
    d = d.sort_values(["symbol", "quarter_end", "cons", "is_revision", "available_date"]).drop_duplicates(["symbol", "quarter_end"], keep="last")
    # units -> Rs crore
    f = d.rounding_note.map(UNIT)
    out = []
    for sym, g in d.groupby("symbol", sort=False):
        g = g.copy(); fac = f.loc[g.index].copy()
        known = fac.notna() & g.revenue.notna()
        for i in g.index[fac.isna()]:
            ref = g[known].copy()
            if len(ref) and pd.notna(g.at[i, "revenue"]) and g.at[i, "revenue"] > 0:
                j = (pd.to_datetime(ref.quarter_end) - pd.to_datetime(g.at[i, "quarter_end"])).abs().idxmin()
                target = ref.at[j, "revenue"] * fac[j]
                cands = [1.0, 0.01, 0.1, 100.0, 1e-7]
                fac[i] = min(cands, key=lambda c: abs(math.log(max(g.at[i, "revenue"] * c, 1e-9) / max(target, 1e-9))))
            else:
                fac[i] = 1.0                       # newer filings with nothing to compare: NSE's integrated filings are in crores
        for c in MONEY:
            if c in g:
                g[c] = g[c] * fac
        g["unit_guess"] = f.loc[g.index].isna()
        out.append(g)
    R = pd.concat(out)
    R["bank"] = R.groupby("symbol").deposits.transform(lambda s: s.notna().any()) | (R.is_bank == 1)
    _C["res_mt"], _C["res"] = mt, R
    return R


def _prices():
    base = os.path.join(_mb(), "data", "nse_nifty500")
    fs = sorted(glob.glob(os.path.join(base, "nifty500_daily_part*.csv")))
    key = tuple((x, os.path.getmtime(x)) for x in fs)
    if _C.get("px_k") == key:
        return _C["px"]
    P = pd.concat([pd.read_csv(x, usecols=["sym", "day", "c"]) for x in fs])
    P["date"] = pd.to_datetime(P.day, unit="D")
    P = P[P.date >= pd.Timestamp("2018-01-01")].drop_duplicates(["sym", "date"], keep="last").sort_values(["sym", "date"])
    S = {s: g.set_index("date").c for s, g in P.groupby("sym")}
    _C["px_k"], _C["px"] = key, S
    return S


def _sectors():
    p = os.path.join(_mb(), "data", "nse_nifty500", "ind_nifty500list.csv")
    try:
        d = pd.read_csv(p)
        return dict(zip(d["Symbol"], zip(d["Industry"], d["Company Name"])))
    except Exception:
        return {}


# ------------------------------------------------------------------ one company
def _ttm(g, col, n=4):
    v = g[col].tail(n)
    return float(v.sum()) if len(v) == n and v.notna().all() else None


def _shares(g):
    r = g[g.paid_up_capital.notna() & g.face_value.notna() & (g.face_value > 0)].tail(1)
    if not len(r):
        return None
    return float(r.paid_up_capital.iloc[0] * 1e7 / r.face_value.iloc[0])


def _summary(sym, g, px, sec):
    g = g.sort_values("quarter_end")
    last = g.iloc[-1]
    bank = bool(last.bank)
    sh = _shares(g)
    price = float(px.iloc[-1]) if px is not None and len(px) else None
    mcap = price * sh / 1e7 if price and sh else None
    profit = g.pat_owners.fillna(g.pat)
    g = g.assign(profit=profit)
    pat_ttm = _ttm(g, "profit"); rev_ttm = _ttm(g, "revenue") if not bank else _ttm(g, "total_income")
    def yoy(col):
        if len(g) < 5:
            return None
        a, b = _num(g[col].iloc[-1]), _num(g[col].iloc[-5])
        if a is None or b is None or b <= 0:
            return None
        return round((a / b - 1) * 100, 1)
    def cagr3(col):
        if len(g) < 16:
            return None
        a = g[col].tail(4).sum() if g[col].tail(4).notna().all() else None
        b = g[col].iloc[-16:-12].sum() if g[col].iloc[-16:-12].notna().all() else None
        if not a or not b or a <= 0 or b <= 0:
            return None
        return round(((a / b) ** (1 / 3) - 1) * 100, 1)
    revcol = "total_income" if bank else "revenue"
    op = None
    if not bank and rev_ttm and rev_ttm > 0:
        parts = [_ttm(g, c) for c in ("pbt", "finance_cost", "depreciation", "other_income")]
        if all(x is not None for x in parts):
            op = round((parts[0] + parts[1] + parts[2] - parts[3]) / rev_ttm * 100, 1)
    eq = g.equity_owners.dropna()
    eq_now = float(eq.iloc[-1]) if len(eq) else None
    eq_avg = float(eq.tail(3).mean()) if len(eq) else None
    roe = round(pat_ttm / eq_avg * 100, 1) if pat_ttm is not None and eq_avg and eq_avg > 0 else None
    bs = g[g.equity_owners.notna()].tail(1)
    debt = None
    if len(bs):
        b = bs.iloc[0]
        dsum = sum(v for v in (_num(b.borrowings_noncurrent), _num(b.borrowings_current)) if v is not None)
        debt = round(dsum / b.equity_owners, 2) if b.equity_owners and b.equity_owners > 0 and not bank else None
    fin = _ttm(g, "finance_cost"); pbt = _ttm(g, "pbt")
    icov = round((pbt + fin) / fin, 1) if fin and fin > 0 and pbt is not None and not bank else None
    pe = round(mcap / pat_ttm, 1) if mcap and pat_ttm and pat_ttm > 0 else None
    pb = round(mcap / eq_now, 2) if mcap and eq_now and eq_now > 0 else None
    return {"sym": sym, "name": (sec or ("", sym))[1], "sector": (sec or ("", ""))[0], "bank": bank, "price": price, "mcap_cr": round(mcap) if mcap else None,
            "pe": pe, "pb": pb, "rev_yoy": yoy(revcol), "pat_yoy": yoy("profit"), "rev_cagr3": cagr3(revcol), "pat_cagr3": cagr3("profit"),
            "op_margin": op, "net_margin": round(pat_ttm / rev_ttm * 100, 1) if pat_ttm is not None and rev_ttm and rev_ttm > 0 else None,
            "roe": roe, "de": debt, "icov": icov, "rev_ttm": round(rev_ttm) if rev_ttm else None, "pat_ttm": round(pat_ttm) if pat_ttm is not None else None,
            "last_q": str(last.quarter_end), "last_date": str(last.available_date), "gnpa": _num(last.gross_npa_pct), "nnpa": _num(last.net_npa_pct),
            "unit_guess": bool(last.unit_guess)}


def universe_table():
    """summary for every stock with prices (cached until the results or price files change)."""
    R = _results(); P = _prices()
    key = (_C.get("res_mt"), _C.get("px_k"))
    if _C.get("u_k") == key:
        return _C["u"]
    S = _sectors(); rows = []
    for sym, g in R.groupby("symbol"):
        if sym not in P or len(g) < 4:
            continue
        try:
            rows.append(_summary(sym, g, P[sym], S.get(sym)))
        except Exception:
            continue
    U = pd.DataFrame(rows).set_index("sym")
    # grades A-E against the universe (higher is better; for valuation lower P/E is better, banks graded on what applies)
    def pct(col, asc=True):
        return U[col].rank(pct=True, ascending=asc)
    U["g_growth"] = pd.concat([pct("rev_yoy"), pct("pat_yoy"), pct("rev_cagr3"), pct("pat_cagr3")], axis=1).mean(axis=1)
    U["g_profit"] = pd.concat([pct("op_margin"), pct("net_margin"), pct("roe")], axis=1).mean(axis=1)
    U["g_balance"] = pd.concat([pct("de", asc=False), pct("icov")], axis=1).mean(axis=1)
    U["g_value"] = pd.concat([pct("pe", asc=False), pct("pb", asc=False)], axis=1).mean(axis=1)
    for c in ("g_growth", "g_profit", "g_balance", "g_value"):
        U[c] = U[c].map(lambda v: None if pd.isna(v) else "A" if v >= 0.8 else "B" if v >= 0.6 else "C" if v >= 0.4 else "D" if v >= 0.2 else "E")
    _C["u_k"], _C["u"] = key, U
    return U


def _pe_band(g, px, sh):
    """month-end P/E for 5 years, point in time: profit = the 4 quarters public by that month end."""
    if px is None or not sh:
        return []
    g = g.assign(profit=g.pat_owners.fillna(g.pat), avail=pd.to_datetime(g.available_date, errors="coerce")).sort_values("quarter_end")
    me = px.resample("ME").last().dropna()
    me = me[me.index >= me.index.max() - pd.DateOffset(years=5)]
    out = []
    for d, p in me.items():
        k = g[g.avail <= d].tail(4)
        if len(k) == 4 and k.profit.notna().all() and k.profit.sum() > 0:
            out.append({"m": d.strftime("%Y-%m"), "pe": round(p * sh / 1e7 / k.profit.sum(), 1)})
    return out


def _clean(o):
    """NaN / inf -> None everywhere (the page's JSON cannot carry NaN); numpy numbers -> plain Python."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        v = float(o)
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def api(sym: str | None = None, q: str | None = None) -> dict:
    return _clean(_api(sym, q))


def _api(sym: str | None = None, q: str | None = None) -> dict:
    t0 = time.time()
    U = universe_table()
    if sym and sym.upper() == "__SCREENS":              # 2026-12-07: Strong Fundamentals + Alpha Since Results
        return screens(top=600)   # 2026-12-07: every passing name, so the page can filter by sector
    if q is not None:                                   # search box
        qq = q.strip().upper()
        hits = [s for s in U.index if s.startswith(qq)][:8] + [s for s in U.index if qq in str(U.at[s, "name"]).upper() and not s.startswith(qq)][:8]
        return {"hits": [{"sym": s, "name": U.at[s, "name"]} for s in hits[:12]]}
    s = (sym or "RELIANCE").upper()
    if s not in U.index:
        return {"err": f"{s}: no results or no price history in our data", "n": len(U)}
    R = _results(); P = _prices()
    g = R[R.symbol == s].sort_values("quarter_end"); px = P.get(s)
    row = U.loc[s].to_dict(); row["sym"] = s
    bank = bool(row.get("bank"))
    g = g.assign(profit=g.pat_owners.fillna(g.pat))
    revcol = "total_income" if bank else "revenue"
    q8 = []
    for i in range(max(0, len(g) - 8), len(g)):
        r = g.iloc[i]; prev = g.iloc[i - 4] if i >= 4 else None
        rv, pf = _num(r[revcol]), _num(r.profit)
        def y(a, b):
            return round((a / b - 1) * 100, 1) if a is not None and b and b > 0 else None
        opm = None
        if not bank and rv and all(_num(r[c]) is not None for c in ("pbt", "finance_cost", "depreciation", "other_income")):
            opm = round((r.pbt + r.finance_cost + r.depreciation - r.other_income) / rv * 100, 1)
        q8.append({"q": str(r.quarter_end), "date": str(r.available_date), "rev": round(rv) if rv is not None else None,
                   "rev_yoy": y(rv, _num(prev[revcol]) if prev is not None else None), "op_margin": opm,
                   "pat": round(pf) if pf is not None else None, "pat_yoy": y(pf, _num(prev.profit) if prev is not None else None),
                   "eps": _num(r.eps_basic), "gnpa": _num(r.gross_npa_pct), "nnpa": _num(r.net_npa_pct)})
    fy = []
    for fe, k in g.groupby("fy_end"):
        if len(k) == 4 and k[revcol].notna().all():
            rv = float(k[revcol].sum()); pf = float(k.profit.sum()) if k.profit.notna().all() else None
            fy.append({"fy": "FY" + str(fe)[2:4], "rev": round(rv), "pat": round(pf) if pf is not None else None,
                       "margin": round(pf / rv * 100, 1) if pf is not None and rv > 0 else None})
    fy = fy[-8:]
    sh = _shares(g)
    band = _pe_band(g, px, sh)
    pes = [b["pe"] for b in band if 0 < b["pe"] < 500]
    bandsum = {"median": round(float(np.median(pes)), 1), "lo": round(float(np.percentile(pes, 10)), 1), "hi": round(float(np.percentile(pes, 90)), 1),
               "now_pct": round(float((np.array(pes) < (row.get("pe") or 0)).mean() * 100))} if len(pes) >= 12 and row.get("pe") else None
    # latest result card
    L = q8[-1] if q8 else {}
    prev4 = q8[-5:-1]
    avg_g = np.nanmean([x["pat_yoy"] for x in prev4 if x.get("pat_yoy") is not None]) if prev4 else float("nan")
    card = None
    if L:
        mchg = None
        if len(q8) >= 5 and L.get("op_margin") is not None and q8[-5].get("op_margin") is not None:
            mchg = round(L["op_margin"] - q8[-5]["op_margin"], 1)
        vs = None if np.isnan(avg_g) or L.get("pat_yoy") is None else ("better than" if L["pat_yoy"] > avg_g + 5 else "weaker than" if L["pat_yoy"] < avg_g - 5 else "in line with")
        card = {"q": L["q"], "date": L["date"], "rev_yoy": L.get("rev_yoy"), "pat_yoy": L.get("pat_yoy"), "margin_chg": mchg, "vs_own": vs,
                "own_avg": None if np.isnan(avg_g) else round(float(avg_g), 1)}
    # peers: same NSE industry, by market cap
    peers = []
    if row.get("sector"):
        Pp = U[U.sector == row["sector"]].sort_values("mcap_cr", ascending=False).head(12)
        for ps, r in Pp.iterrows():
            peers.append({"sym": ps, "name": r["name"], "mcap_cr": r.mcap_cr, "pe": r.pe, "pb": r.pb, "rev_yoy": r.rev_yoy, "pat_yoy": r.pat_yoy,
                          "roe": r.roe, "op_margin": r.op_margin, "grades": [r.g_growth, r.g_profit, r.g_balance, r.g_value]})
    sec_pe = U[(U.sector == row.get("sector")) & U.pe.between(0, 300)].pe.median() if row.get("sector") else None
    clean = {k: (None if isinstance(v, float) and (math.isnan(v) or math.isinf(v)) else v) for k, v in row.items()}
    return {"ok": True, "sym": s, "summary": clean, "card": card, "quarters": q8, "years": fy, "pe_band": band, "band": bandsum,
            "sector_pe": None if sec_pe is None or pd.isna(sec_pe) else round(float(sec_pe), 1), "peers": peers,
            "n_universe": len(U), "price_date": str(px.index[-1].date()) if px is not None and len(px) else None, "secs": round(time.time() - t0, 2),
            "notes": ["Figures in Rs crore from NSE XBRL filings; consolidated where filed. Newer filings without a unit are scaled to match the company's earlier filings.",
                      "Grades compare each stock with the ~500 stocks that have prices here: A = top 20 %, E = bottom 20 %. Valuation A = cheapest.",
                      "Market cap = split-adjusted price x latest share count, so the P/E band is off for years before a merger or a large share issue (e.g. HDFC Bank before 2023). No analyst estimates: results are compared with the company's own past.",
                      "Research only. Not advice."]}


# ------------------------------------------------------------------ 2026-12-07 screens (Nikhil: "under fundamentals add a new section for strong
# fundamental stocks from last quarterly results and a new section below of alpha stocks from last results")
SCREEN_RULES = {
    "strong": "Latest quarter only. Sales up 10%+ and profit up 15%+ on the same quarter last year, profit positive over 12 months. "
              "Non-banks: return on equity 15%+, operating margin 10%+, debt / equity 1 or less. Banks: return on equity 12%+, net NPA 1.5% or less. "
              "Ranked by a quality score (growth, margins, ROE, low debt) against the ~500 stocks here.",
    "alpha": "Latest quarter only. Return from the close before the result was filed to the last close, minus the equal-weight average of the "
             "~500 stocks over the same days (alpha). At least 3 trading days since the result. Descriptive: not a tested signal.",
}


def screens(top=25):
    U = universe_table(); P = _prices()
    key = (_C.get("u_k"), "scr", top)
    if _C.get("scr_k") == key:
        return _C["scr"]
    lastq = U.last_q.mode().iloc[0] if len(U) else None
    L = U[U.last_q == lastq].copy()
    # ---- strong fundamentals
    pct = lambda s, asc=True: s.rank(pct=True, ascending=asc)
    marg = L.op_margin.where(~L.bank, L.net_margin)
    L["q_score"] = pd.concat([pct(L.rev_yoy), pct(L.pat_yoy), pct(L.roe), pct(marg), pct(L.de, asc=False).where(~L.bank, 0.5)], axis=1).mean(axis=1)
    nb = (~L.bank) & (L.roe >= 15) & (L.op_margin >= 10) & (L.de.fillna(9) <= 1)
    bk = L.bank & (L.roe >= 12) & (L.nnpa.fillna(9) <= 1.5)
    S = L[(L.rev_yoy >= 10) & (L.pat_yoy >= 15) & (L.pat_ttm > 0) & (nb | bk)].sort_values("q_score", ascending=False)
    cols = ["name", "sector", "bank", "price", "mcap_cr", "pe", "rev_yoy", "pat_yoy", "op_margin", "net_margin", "roe", "de", "nnpa", "last_date", "g_growth", "g_profit", "g_balance", "g_value"]
    strong = [dict(sym=s, score=round(float(r.q_score) * 100), **{c: r[c] for c in cols}) for s, r in S.head(top).iterrows()]
    # ---- alpha since the result (equal-weight market of the stocks here)
    ser = {s: x[x.index >= (pd.Timestamp(lastq) - pd.Timedelta(days=10))] for s, x in P.items()}
    M = pd.DataFrame({s: x for s, x in ser.items() if len(x) > 20}).sort_index()
    ew = (M.pct_change(fill_method=None).mean(axis=1).fillna(0) + 1).cumprod()
    out = []
    for s, r in L.iterrows():
        x = P.get(s)
        try:
            d = pd.Timestamp(str(r.last_date)[:10])
        except Exception:
            continue
        if x is None or pd.isna(d):
            continue
        before = x[x.index < d]; after = x[x.index >= d]
        if not len(before) or len(after) < 3:
            continue
        b0, b1, d1 = before.index[-1], x.index[-1], after.iloc[0]
        ret = x.iloc[-1] / before.iloc[-1] - 1
        if b0 not in ew.index or b1 not in ew.index:
            continue
        mkt = ew.loc[b1] / ew.loc[b0] - 1
        out.append(dict(sym=s, name=r["name"], sector=r.sector, result=str(r.last_date)[:10], days=int(len(after)), price=r.price,
                        rev_yoy=r.rev_yoy, pat_yoy=r.pat_yoy, react=round((d1 / before.iloc[-1] - 1) * 100, 2), ret=round(ret * 100, 2),
                        mkt=round(mkt * 100, 2), alpha=round((ret - mkt) * 100, 2), g_growth=r.g_growth, g_profit=r.g_profit))
    A = sorted(out, key=lambda z: -z["alpha"])
    res = {"quarter": lastq, "n_quarter": int(len(L)), "n_universe": int(len(U)), "strong": strong, "n_strong": int(len(S)), "alpha": A[:top],
           "n_alpha": len(A), "pos_alpha": sum(1 for z in A if z["alpha"] > 0), "px_to": str(max(x.index[-1] for x in P.values()))[:10], "rules": SCREEN_RULES}
    _C["scr_k"], _C["scr"] = key, res
    return res
