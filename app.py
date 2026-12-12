import os, sqlite3, json, time
from datetime import datetime, timezone
from contextlib import contextmanager

import yfinance as yf
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

APP_TITLE = "Paper Research Terminal"
DB_PATH = os.getenv("DB_PATH", "paper_portfolio.db")
STARTING_CASH = 10000.0
DEALING_FEE_GBP = 1.00
SLIPPAGE_BPS = 5.0
WATCHLIST = [
    ("AAPL", "Apple", "USD"), ("MSFT", "Microsoft", "USD"),
    ("NVDA", "NVIDIA", "USD"), ("AMZN", "Amazon", "USD"),
    ("GOOGL", "Alphabet", "USD"), ("TSLA", "Tesla", "USD"),
    ("SPY", "SPDR S&P 500 ETF", "USD"), ("QQQ", "Invesco QQQ ETF", "USD"),
    ("VUSA.L", "Vanguard S&P 500 UCITS ETF", "GBP"),
    ("HSBA.L", "HSBC Holdings", "GBP"), ("BARC.L", "Barclays", "GBP"),
    ("LLOY.L", "Lloyds Banking Group", "GBP")
]
app = FastAPI(title=APP_TITLE)

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS account (
            id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL, created_at TEXT NOT NULL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, symbol TEXT NOT NULL,
            side TEXT NOT NULL, quantity INTEGER NOT NULL, market_price REAL NOT NULL,
            execution_price REAL NOT NULL, fee REAL NOT NULL, currency TEXT NOT NULL,
            gross_gbp REAL NOT NULL, cash_after REAL NOT NULL)""")
        con.execute("""CREATE TABLE IF NOT EXISTS positions (
            symbol TEXT PRIMARY KEY, name TEXT NOT NULL, quantity INTEGER NOT NULL,
            avg_cost_gbp REAL NOT NULL, currency TEXT NOT NULL)""")
        if con.execute("SELECT COUNT(*) FROM account").fetchone()[0] == 0:
            con.execute("INSERT INTO account VALUES (1, ?, ?)",
                        (STARTING_CASH, datetime.now(timezone.utc).isoformat()))

init_db()

class Order(BaseModel):
    symbol: str
    side: str
    quantity: int = Field(gt=0, le=100000)

def fx_to_gbp(currency):
    if currency == "GBP": return 1.0
    try:
        hist = yf.Ticker("GBPUSD=X").history(period="5d", interval="1d")
        if not hist.empty:
            gbpusd = float(hist["Close"].dropna().iloc[-1])
            if gbpusd > 0: return 1.0 / gbpusd
    except Exception:
        pass
    return None

def market_data():
    result = []
    for symbol, name, currency in WATCHLIST:
        try:
            hist = yf.Ticker(symbol).history(period="3mo", interval="1d", auto_adjust=False)
            hist = hist.dropna(subset=["Close"])
            if hist.empty: raise ValueError("No recent quote returned")
            close = float(hist["Close"].iloc[-1])
            prev = float(hist["Close"].iloc[-2]) if len(hist) > 1 else close
            ma20 = float(hist["Close"].tail(20).mean())
            ma50 = float(hist["Close"].tail(50).mean()) if len(hist) >= 50 else None
            stamp = hist.index[-1].to_pydatetime()
            if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
            result.append({
                "symbol": symbol, "name": name, "currency": currency,
                "price": close, "change_pct": ((close-prev)/prev*100) if prev else 0,
                "ma20": ma20, "ma50": ma50,
                "momentum_5d_pct": ((close/float(hist["Close"].iloc[-6])-1)*100) if len(hist)>=6 else None,
                "quote_time": stamp.isoformat(), "status": "OK",
                "source": "Yahoo Finance via yfinance; may be delayed"
            })
        except Exception as e:
            result.append({"symbol":symbol,"name":name,"currency":currency,
                           "status":"UNAVAILABLE","error":str(e)[:100]})
    return result

@app.get("/", response_class=HTMLResponse)
def home():
    return HTML

@app.get("/health")
def health():
    return {"status":"ok","app":APP_TITLE,"time":datetime.now(timezone.utc).isoformat()}

@app.get("/api/market")
def market():
    return {"quotes":market_data(),"retrieved_at":datetime.now(timezone.utc).isoformat(),
            "disclaimer":"Quotes may be delayed, incomplete or unavailable. Not an execution venue."}

@app.get("/api/portfolio")
def portfolio():
    with db() as con:
        acct = con.execute("SELECT cash FROM account WHERE id=1").fetchone()
        positions = [dict(r) for r in con.execute("SELECT * FROM positions WHERE quantity>0 ORDER BY symbol")]
        trades = [dict(r) for r in con.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 50")]
    quotes = {q["symbol"]:q for q in market_data() if q.get("status")=="OK"}
    fx = fx_to_gbp("USD")
    market_value = 0.0
    for p in positions:
        q = quotes.get(p["symbol"])
        rate = 1 if p["currency"]=="GBP" else fx
        if q and rate:
            position_value = p["quantity"] * q["price"] * rate
            cost_basis = p["quantity"] * p["avg_cost_gbp"]
            p["market_value_gbp"] = position_value
            p["unrealised_pnl_gbp"] = position_value - cost_basis
            market_value += position_value
        else:
            p["market_value_gbp"] = None
            p["unrealised_pnl_gbp"] = None
    cash = float(acct["cash"])
    return {"cash_gbp":cash,"market_value_gbp":market_value,
            "equity_gbp":cash+market_value,"starting_cash_gbp":STARTING_CASH,
            "pnl_gbp":cash+market_value-STARTING_CASH,
            "positions":positions,"trades":trades,
            "quote_warning":"Portfolio valuation uses latest available quote; foreign exchange conversion may be unavailable."}

@app.post("/api/order")
def order(o: Order):
    side=o.side.upper()
    if side not in ("BUY","SELL"): raise HTTPException(400,"Side must be BUY or SELL")
    symbol=o.symbol.upper()
    entry=next((x for x in WATCHLIST if x[0]==symbol),None)
    if not entry: raise HTTPException(400,"Symbol is not on the supported watchlist")
    quote=next((q for q in market_data() if q["symbol"]==symbol and q["status"]=="OK"),None)
    if not quote: raise HTTPException(503,"No current quote available; order not recorded")
    rate=1.0 if entry[2]=="GBP" else fx_to_gbp("USD")
    if not rate: raise HTTPException(503,"FX quote unavailable; order not recorded")
    market_price=float(quote["price"])
    # Conservative simulated market-order slippage: 5 basis points against the trader.
    execution=market_price*(1+SLIPPAGE_BPS/10000 if side=="BUY" else 1-SLIPPAGE_BPS/10000)
    gross=execution*o.quantity*rate
    fee=DEALING_FEE_GBP
    with db() as con:
        cash=float(con.execute("SELECT cash FROM account WHERE id=1").fetchone()["cash"])
        pos=con.execute("SELECT * FROM positions WHERE symbol=?",(symbol,)).fetchone()
        held=int(pos["quantity"]) if pos else 0
        if side=="BUY":
            cost=gross+fee
            if cost>cash: raise HTTPException(400,f"Insufficient virtual cash. Required £{cost:,.2f}; available £{cash:,.2f}.")
            newqty=held+o.quantity
            oldcost=(float(pos["avg_cost_gbp"])*held) if pos else 0
            avg=(oldcost+cost)/newqty
            cash-=cost
            con.execute("""INSERT INTO positions(symbol,name,quantity,avg_cost_gbp,currency)
                VALUES(?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET quantity=excluded.quantity,
                avg_cost_gbp=excluded.avg_cost_gbp""",(symbol,entry[1],newqty,avg,entry[2]))
        else:
            if o.quantity>held: raise HTTPException(400,f"Only {held} shares are held.")
            proceeds=gross-fee
            cash+=proceeds
            newqty=held-o.quantity
            if newqty==0: con.execute("DELETE FROM positions WHERE symbol=?",(symbol,))
            else: con.execute("UPDATE positions SET quantity=? WHERE symbol=?",(newqty,symbol))
        con.execute("UPDATE account SET cash=? WHERE id=1",(cash,))
        con.execute("""INSERT INTO trades(time,symbol,side,quantity,market_price,execution_price,
            fee,currency,gross_gbp,cash_after) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (datetime.now(timezone.utc).isoformat(),symbol,side,o.quantity,market_price,
             execution,fee,entry[2],gross,cash))
    return {"status":"recorded","side":side,"symbol":symbol,"quantity":o.quantity,
            "market_price":market_price,"simulated_execution_price":execution,
            "fee_gbp":fee,"cash_after_gbp":cash,
            "note":"Hypothetical order only. No real order was sent."}

@app.post("/api/reset")
def reset():
    with db() as con:
        con.execute("DELETE FROM trades")
        con.execute("DELETE FROM positions")
        con.execute("UPDATE account SET cash=? WHERE id=1",(STARTING_CASH,))
    return {"status":"reset","cash_gbp":STARTING_CASH}

HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Research Terminal</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--panel:#131b2e;--line:#26334b;--muted:#9aa9c0;--text:#edf3ff;--green:#4ade80;--red:#fb7185;--blue:#7dd3fc}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px system-ui,-apple-system,sans-serif}
header{padding:22px 5vw;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{font-size:22px;margin:0}small,.muted{color:var(--muted)}main{max-width:1400px;margin:auto;padding:24px 5vw}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.panel,.metric{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:17px;margin-bottom:16px}
.metric span{color:var(--muted);font-size:13px}.metric strong{display:block;font-size:25px;margin-top:7px}
h2{font-size:17px;margin:0 0 14px}table{width:100%;border-collapse:collapse;min-width:650px}th,td{text-align:left;padding:11px 9px;border-bottom:1px solid var(--line);font-size:13px}th{color:var(--muted);font-weight:500}
.scroll{overflow-x:auto}.positive{color:var(--green)}.negative{color:var(--red)}
button,select,input{background:#0c1425;color:var(--text);border:1px solid #34445f;border-radius:8px;padding:10px}
button{cursor:pointer;background:#1d4ed8;border:0;font-weight:600}button.sell{background:#9f3348}button.secondary{background:#334155}
.tradeform{display:flex;gap:9px;flex-wrap:wrap;align-items:center}.notice{font-size:12px;color:var(--muted);line-height:1.5}
#message{margin-top:12px;color:var(--blue);white-space:pre-wrap}.tag{font-size:11px;color:#fde68a;border:1px solid #725d2c;border-radius:20px;padding:4px 8px}
@media(max-width:800px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}main{padding:18px 4vw}.metric strong{font-size:21px}}
@media(max-width:420px){.grid{grid-template-columns:1fr 1fr}}
</style></head><body>
<header><div><h1>Paper Research Terminal</h1><small>Market research · simulated portfolio · GBP base currency</small></div><span class="tag">SIMULATION ONLY</span></header>
<main>
<div class="grid">
<div class="metric"><span>Portfolio equity</span><strong id="equity">—</strong></div>
<div class="metric"><span>Virtual cash</span><strong id="cash">—</strong></div>
<div class="metric"><span>Positions value</span><strong id="value">—</strong></div>
<div class="metric"><span>Total simulated P/L</span><strong id="pnl">—</strong></div>
</div>
<section class="panel"><h2>Market watchlist</h2><div class="scroll"><table><thead><tr><th>Symbol</th><th>Company / fund</th><th>Last price</th><th>Day change</th><th>20-day avg</th><th>50-day avg</th><th>5-day momentum</th><th>Quote time</th></tr></thead><tbody id="market"></tbody></table></div><p class="notice" id="marketNote">Loading market data…</p></section>
<section class="panel"><h2>Place a hypothetical market order</h2><div class="tradeform">
<select id="symbol"></select><select id="side"><option>BUY</option><option>SELL</option></select>
<input id="qty" type="number" min="1" step="1" value="1" style="width:100px">
<button onclick="placeOrder()">Submit simulated order</button><button class="secondary" onclick="refreshAll()">Refresh data</button>
</div><div id="message"></div><p class="notice">Orders use the latest available quote, with an assumed 0.05% adverse slippage and £1 simulated dealing fee. Whole shares only. These assumptions are illustrative, not a claim about any broker's fees.</p></section>
<section class="panel"><h2>Open positions</h2><div class="scroll"><table><thead><tr><th>Symbol</th><th>Quantity</th><th>Average cost (GBP/share)</th><th>Latest quote</th><th>Unrealised P/L</th></tr></thead><tbody id="positions"></tbody></table></div></section>
<section class="panel"><h2>Trade history</h2><div class="scroll"><table><thead><tr><th>Time (UTC)</th><th>Symbol</th><th>Side</th><th>Quantity</th><th>Market price</th><th>Simulated fill</th><th>Fee</th></tr></thead><tbody id="trades"></tbody></table></div></section>
<p class="notice">Data: Yahoo Finance through yfinance. Quotes can be delayed, adjusted, incomplete or unavailable and are not guaranteed real-time. This tool is educational only, does not route orders, and does not provide investment recommendations. The free Render filesystem may reset on redeploy; add persistent storage before relying on long-term trade records.</p>
</main>
<script>
let latest={};
const gbp=n=>'£'+Number(n||0).toLocaleString('en-GB',{minimumFractionDigits:2,maximumFractionDigits:2});
const num=(n,c='')=>n==null?'—':Number(n).toLocaleString('en-GB',{maximumFractionDigits:2})+c;
async function get(url){let r=await fetch(url);let j=await r.json();if(!r.ok)throw Error(j.detail||'Request failed');return j}
async function refreshAll(){
 try{
  const [m,p]=await Promise.all([get('/api/market'),get('/api/portfolio')]);
  latest=Object.fromEntries(m.quotes.map(q=>[q.symbol,q]));
  const sel=document.getElementById('symbol'), old=sel.value;sel.innerHTML='';
  m.quotes.forEach(q=>{let o=document.createElement('option');o.value=q.symbol;o.textContent=q.symbol+' — '+q.name;sel.appendChild(o)});
  if(old)sel.value=old;
  document.getElementById('market').innerHTML=m.quotes.map(q=>q.status!=='OK'?`<tr><td>${q.symbol}</td><td>${q.name}</td><td colspan="6">Quote unavailable</td></tr>`:
   `<tr><td><b>${q.symbol}</b></td><td>${q.name}</td><td>${num(q.price)} ${q.currency}</td><td class="${q.change_pct>=0?'positive':'negative'}">${num(q.change_pct,'%')}</td><td>${num(q.ma20)}</td><td>${num(q.ma50)}</td><td>${num(q.momentum_5d_pct,'%')}</td><td>${new Date(q.quote_time).toLocaleString()}</td></tr>`).join('');
  document.getElementById('marketNote').textContent='Retrieved '+new Date(m.retrieved_at).toLocaleString()+' · '+m.disclaimer;
  document.getElementById('equity').textContent=gbp(p.equity_gbp);document.getElementById('cash').textContent=gbp(p.cash_gbp);
  document.getElementById('value').textContent=gbp(p.market_value_gbp);
  let pnl=document.getElementById('pnl');pnl.textContent=(p.pnl_gbp>=0?'+':'')+gbp(p.pnl_gbp);pnl.className=p.pnl_gbp>=0?'positive':'negative';
  document.getElementById('positions').innerHTML=p.positions.length?p.positions.map(x=>{
   let q=latest[x.symbol], quote=q&&q.status==='OK'?q.price:null;
   let up=x.unrealised_pnl_gbp;
   return `<tr><td>${x.symbol}</td><td>${x.quantity}</td><td>${gbp(x.avg_cost_gbp)}</td><td>${quote==null?'—':num(quote)+' '+x.currency}</td><td class="${up==null?'':up>=0?'positive':'negative'}">${up==null?'Unavailable':(up>=0?'+':'')+gbp(up)}</td></tr>`
  }).join(''):'<tr><td colspan="5" class="muted">No open positions yet. Submit a simulated buy order above.</td></tr>';
  document.getElementById('trades').innerHTML=p.trades.length?p.trades.map(t=>`<tr><td>${new Date(t.time).toLocaleString()}</td><td>${t.symbol}</td><td class="${t.side==='BUY'?'positive':'negative'}">${t.side}</td><td>${t.quantity}</td><td>${num(t.market_price)} ${t.currency}</td><td>${num(t.execution_price)} ${t.currency}</td><td>${gbp(t.fee)}</td></tr>`).join(''):'<tr><td colspan="7" class="muted">No simulated trades recorded.</td></tr>';
 }catch(e){document.getElementById('message').textContent='Refresh error: '+e.message}
}
async function placeOrder(){
 const body={symbol:document.getElementById('symbol').value,side:document.getElementById('side').value,quantity:Number(document.getElementById('qty').value)};
 try{const r=await fetch('/api/order',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const j=await r.json();if(!r.ok)throw Error(j.detail||'Order rejected');
 document.getElementById('message').textContent=`Recorded simulated ${j.side} ${j.quantity} ${j.symbol}. Market ${num(j.market_price)}, simulated fill ${num(j.simulated_execution_price)}, fee ${gbp(j.fee_gbp)}. No real order was sent.`;
 await refreshAll();
 }catch(e){document.getElementById('message').textContent='Order not recorded: '+e.message}
}
refreshAll();setInterval(refreshAll,120000);
</script></body></html>"""
