# Render Paper Research Bot

A starter educational stock-market research dashboard with a paper-only architecture.

## Current capabilities
- FastAPI dashboard and JSON endpoints.
- Watchlist price/technical snapshot via `yfinance`.
- Experimental moving-average/momentum indicators.
- SQLite ledger scaffold for paper trades.
- Health endpoint for Render.

## Important limitations
- This prototype does **not** place real trades or connect to a brokerage.
- It does not promise returns or identify guaranteed winners.
- `yfinance` data may be delayed, incomplete, or subject to provider terms.
- The first version only produces `WATCH_ONLY` signals; it does not automatically place simulated orders.
- The Investopedia simulator has no verified supported API integration in this project.

## Run locally
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --reload
```
Open http://127.0.0.1:8000

## Deploy
Push this folder to a GitHub repository, then connect the repository to Render or use the included `render.yaml` Blueprint.

## Next development steps
1. Add official SEC EDGAR company filing retrieval and source citations.
2. Add a news ingestion module with source allowlists and timestamps.
3. Add a configurable, auditable paper-trading strategy and transaction-cost assumptions.
4. Persist the SQLite database on a Render disk or migrate to Render Postgres.
5. Add tests, rate limits, and monitoring before public exposure.
