import os,sqlite3,threading,time,logging
from datetime import datetime,timezone
from contextlib import contextmanager
import requests
from fastapi import FastAPI,Request,Form
from fastapi.responses import HTMLResponse,RedirectResponse,JSONResponse
from fastapi.templating import Jinja2Templates
DB=os.getenv("DB_PATH","/data/monitor.db"); BASE="https://fapi.binance.com"
logging.basicConfig(level=logging.INFO); log=logging.getLogger("scanner")
app=FastAPI(title="Binance Futures Monitor"); templates=Jinja2Templates(directory="app/templates")
http=requests.Session(); stop=threading.Event()
PERIODS={"1h":("1h",1),"4h":("4h",4),"12h":("12h",12),"24h":("24h",24)}
@contextmanager
def conn():
 os.makedirs(os.path.dirname(DB),exist_ok=True); c=sqlite3.connect(DB,timeout=30); c.row_factory=sqlite3.Row
 try: yield c; c.commit()
 finally: c.close()
def init():
 with conn() as c:
  c.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1),threshold REAL DEFAULT 100,period TEXT DEFAULT '24h',scan_interval INTEGER DEFAULT 120)")
  c.execute("INSERT OR IGNORE INTO settings(id) VALUES(1)")
  c.execute("CREATE TABLE IF NOT EXISTS watchlist(symbol TEXT PRIMARY KEY,price REAL,change_pct REAL,volume REAL,detected_at TEXT,updated_at TEXT,period TEXT,threshold REAL)")
  c.execute("CREATE TABLE IF NOT EXISTS runtime(id INTEGER PRIMARY KEY CHECK(id=1),last_scan TEXT,last_error TEXT,is_running INTEGER DEFAULT 0,scanned INTEGER DEFAULT 0)")
  c.execute("INSERT OR IGNORE INTO runtime(id) VALUES(1)")
def settings():
 with conn() as c:return dict(c.execute("SELECT threshold,period,scan_interval FROM settings WHERE id=1").fetchone())
def runtime(**kw):
 if kw:
  with conn() as c:c.execute("UPDATE runtime SET "+",".join(k+"=?" for k in kw)+" WHERE id=1",tuple(kw.values()))
def api(path,params=None):
 r=http.get(BASE+path,params=params,timeout=15);r.raise_for_status();return r.json()
def scan():
 s=settings(); period=s["period"]; threshold=float(s["threshold"])
 ticks=api("/fapi/v1/ticker/24hr"); info=api("/fapi/v1/exchangeInfo")
 valid={x["symbol"] for x in info["symbols"] if x.get("contractType")=="PERPETUAL" and x.get("quoteAsset")=="USDT" and x.get("status")=="TRADING"}
 now=datetime.now(timezone.utc).isoformat(); count=0
 for t in ticks:
  sym=t.get("symbol")
  if sym not in valid:continue
  price=float(t.get("lastPrice") or 0); volume=float(t.get("quoteVolume") or 0)
  if price<=0:continue
  try:
   if period=="24h": pct=float(t.get("priceChangePercent") or 0)
   else:
    interval,_=PERIODS[period]; candles=api("/fapi/v1/klines",{"symbol":sym,"interval":interval,"limit":2})
    base=float(candles[0][1]); pct=(price/base-1)*100 if base else -999
  except Exception as e:
   log.warning("Market data %s: %s",sym,e);continue
  if pct>=threshold:
   count+=1
   with conn() as c:c.execute("""INSERT INTO watchlist VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET price=excluded.price,change_pct=excluded.change_pct,volume=excluded.volume,updated_at=excluded.updated_at,period=excluded.period,threshold=excluded.threshold""",(sym,price,pct,volume,now,now,period,threshold))
 runtime(last_scan=now,last_error=None,is_running=1,scanned=count)
def loop():
 while not stop.is_set():
  start=time.monotonic()
  try:scan()
  except Exception as e:log.exception("Scan failed");runtime(last_error=str(e),is_running=1)
  stop.wait(max(30,int(settings()["scan_interval"])-(time.monotonic()-start)))
@app.on_event("startup")
def start():
 init();threading.Thread(target=loop,daemon=True).start()
@app.on_event("shutdown")
def end():stop.set()
@app.get("/",response_class=HTMLResponse)
def home(request:Request):
 with conn() as c:
  rows=[dict(x) for x in c.execute("SELECT * FROM watchlist ORDER BY change_pct DESC")]
  rt=dict(c.execute("SELECT * FROM runtime WHERE id=1").fetchone())
 return templates.TemplateResponse("index.html",{"request":request,"rows":rows,"runtime":rt,"settings":settings()})
@app.post("/settings")
def save(threshold:float=Form(...),period:str=Form(...),scan_interval:int=Form(...)):
 if threshold<=0 or threshold>10000 or period not in PERIODS or not 30<=scan_interval<=3600:return JSONResponse({"error":"Invalid settings"},400)
 with conn() as c:c.execute("UPDATE settings SET threshold=?,period=?,scan_interval=? WHERE id=1",(threshold,period,scan_interval))
 return RedirectResponse("/",303)
@app.post("/scan")
def manual():
 try:scan()
 except Exception as e:runtime(last_error=str(e))
 return RedirectResponse("/",303)
@app.post("/clear")
def clear():
 with conn() as c:c.execute("DELETE FROM watchlist")
 return RedirectResponse("/",303)
@app.get("/health")
def health():return {"status":"ok"}
