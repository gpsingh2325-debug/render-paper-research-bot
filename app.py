import os, sqlite3, json
from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
import yfinance as yf

DB = os.getenv("DB_PATH", "paperbot.db")
STARTING_CASH = float(os.getenv("STARTING_CASH", "10000"))
WATCHLIST = [x.strip().upper() for x in os.getenv("WATCHLIST", "SPY,QQQ,AAPL,MSFT").split(",") if x.strip()]

app = FastAPI(title="Paper Research Bot", version="0.1.0")

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL, ticker TEXT NOT NULL, side TEXT NOT NULL,
            qty REAL NOT NULL, price REAL NOT NULL, reason TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS state (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        con.execute("INSERT OR IGNORE INTO state(key,value) VALUES('cash',?)", (str(STARTING_CASH),))

init_db()

def get_cash():
    with db() as con:
        row = con.execute("SELECT value FROM state WHERE key='cash'").fetchone()
        return float(row["value"])

def set_cash(value):
    with db() as con:
        con.execute("UPDATE state SET value=? WHERE key='cash'", (str(value),))

def market_snapshot(ticker):
    try:
        hist = yf.Ticker(ticker).history(period="6mo", interval="1d", auto_adjust=True)
        if hist.empty or len(hist) < 50:
            return {"ticker": ticker, "status": "insufficient_data"}
        close = hist["Close"].dropna()
        price = float(close.iloc[-1])
        ma20 = float(close.tail(20).mean())
        ma50 = float(close.tail(50).mean())
        prior = float(close.iloc[-6]) if len(close) >= 6 else float(close.iloc[0])
        momentum_5d = (price / prior - 1) * 100 if prior else 0
        # Educational indicator only; deliberately not an investment recommendation.
        score = 0
        score += 1 if price > ma20 else -1
        score += 1 if ma20 > ma50 else -1
        score += 1 if momentum_5d > 0 else -1
        label = "positive_setup_to_review" if score >= 2 else "mixed_or_negative_setup"
        return {
            "ticker": ticker, "status": "ok", "price": round(price, 2),
            "ma20": round(ma20, 2), "ma50": round(ma50, 2),
            "momentum_5d_pct": round(momentum_5d, 2),
            "indicator_score": score, "research_label": label,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_note": "Yahoo Finance data via yfinance; may be delayed or incomplete."
        }
    except Exception as e:
        return {"ticker": ticker, "status": "error", "message": str(e)}

def positions():
    with db() as con:
        rows = con.execute("SELECT ticker, side, qty, price FROM trades ORDER BY id").fetchall()
    pos = {}
    for r in rows:
        p = pos.setdefault(r["ticker"], 0.0)
        pos[r["ticker"]] = p + (r["qty"] if r["side"] == "BUY" else -r["qty"])
    return {k: round(v, 6) for k, v in pos.items() if abs(v) > 1e-8}

@app.get("/health")
def health():
    return {"status": "ok", "mode": "paper_only"}

@app.get("/api/snapshot")
def snapshot():
    return {"mode": "paper_only", "watchlist": [market_snapshot(t) for t in WATCHLIST]}

@app.get("/api/portfolio")
def portfolio():
    return {"mode": "paper_only", "cash": round(get_cash(), 2), "positions": positions(),
            "trades": trade_history()}

def trade_history():
    with db() as con:
        rows = con.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 100").fetchall()
    return [dict(r) for r in rows]

@app.post("/api/paper-cycle")
def paper_cycle():
    """Creates small hypothetical entries for demonstration; never sends orders."""
    results = []
    cash = get_cash()
    for ticker in WATCHLIST:
        s = market_snapshot(ticker)
        if s.get("status") != "ok":
            results.append(s); continue
        # Log signals only. No automatic simulated purchases until user configures
        # and reviews the strategy settings in a later iteration.
        results.append({**s, "action": "WATCH_ONLY",
                        "reason": "Indicator is experimental; no simulated order placed."})
    return {"mode": "paper_only", "results": results, "cash": round(cash, 2)}

@app.get("/", response_class=HTMLResponse)
def home():
    return """
    <!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Paper Research Bot</title>
    <style>
    body{font:16px system-ui;background:#101827;color:#edf2f7;margin:0;padding:28px}
    main{max-width:1000px;margin:auto} .card{background:#1c293b;padding:18px;border-radius:14px;margin:14px 0}
    button{padding:10px 14px;border:0;border-radius:8px;background:#8bb7ff;color:#08111f;font-weight:700}
    pre{white-space:pre-wrap;overflow-wrap:anywhere;color:#cbd5e1}
    small{color:#a8b4c5}
    </style></head><body><main><h1>Paper Research Bot</h1>
    <p>Educational market research and paper-only prototype. No brokerage connection or live orders.</p>
    <div class="card"><h2>Market snapshot</h2><button onclick="loadData()">Refresh</button><pre id="snapshot">Loading…</pre></div>
    <div class="card"><h2>Paper portfolio</h2><pre id="portfolio">Loading…</pre></div>
    <div class="card"><h2>Research sources</h2>
    <p><a href="https://www.sec.gov/edgar/search/" target="_blank">SEC EDGAR filings</a> ·
    <a href="https://www.federalreserve.gov/data.htm" target="_blank">Federal Reserve data</a> ·
    <a href="https://www.finra.org/investors" target="_blank">FINRA investor education</a></p>
    <small>Market prices are sourced through yfinance and may be delayed. Indicators are not recommendations.</small></div>
    <script>
    async function loadData(){
      const a=await fetch('/api/snapshot');document.getElementById('snapshot').textContent=JSON.stringify(await a.json(),null,2);
      const b=await fetch('/api/portfolio');document.getElementById('portfolio').textContent=JSON.stringify(await b.json(),null,2);
    } loadData();
    </script></main></body></html>
    """

