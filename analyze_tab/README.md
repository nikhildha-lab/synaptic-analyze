# Analyze Tab — Synaptic dashboard (7 Dec 2026)

A separate check-in of the **Markets → Analyze** tab and the code it needs, kept in its own folder so nothing in the
existing repository is changed or merged.

**Read first:** [`HANDOVER_Analyze_Tab.pdf`](HANDOVER_Analyze_Tab.pdf) (same text in `HANDOVER_Analyze_Tab.md`).

## What is inside

| Folder | Contents |
|--------|----------|
| `Backtrader_App/dashboard/market_pulse_template.html` | The dashboard UI: Analyze drop-down (Fundamentals, Technicals, Build Up, OrderFlow, Options Pulse, Order Book) and the rest of the pages |
| `Backtrader_App/app/` | Python app: page engines (`fundview.py`, `techview.py`, `optview.py`, `obzones.py`, `xbooks.py`), route hubs (`regimeboard.py`, `optlab.py`, `livedesk.py`), server and the modules they use |
| `Backtrader_App/data_store/research/ofvideos/` | 16 Learn Order Flow videos and their sources (`_src/`) |
| `Backtrader_App/docs/FEATURE_LOG.md` | Every change, newest first, with its backup folder |
| `findings/` | MASTER_BACKTESTER test reports the page wording relies on (gamma, AMT, AMT + order flow) |

Not included: `.env` / keys, live data (`data_store/` other than the videos), caches, `.bak` files.

## Run

Copy `Backtrader_App/` over a working Synaptic install (or point the existing install at these files), start
`app/server.py`, open `http://127.0.0.1:8050/` → Markets → Analyze. Data paths are the same as the live app
(`MASTER_BACKTESTER/data/...`, `data_store/...`).

Paper and research only. Not investment advice.
