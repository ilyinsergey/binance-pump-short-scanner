import os, sqlite3, logging, time, math
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager

import requests
from fastapi import FastAPI, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates

DB = os.getenv("DB_PATH", "/data/monitor.db")
BASE = "https://fapi.binance.com"
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("scanner")
app = FastAPI(title="Binance Futures Pump & Short Monitor")
templates = Jinja2Templates(directory="app/templates")
PERIODS = ("5m", "15m", "1h", "4h")
DEFAULTS = {
    "growth_24h": 100.0, "growth_4h": 35.0, "growth_1h": 20.0,
    "growth_15m": 10.0, "growth_5m": 5.0, "min_volume": 1000000.0,
    "rsi_level": 75.0, "funding_level": 0.0003, "oi_growth": 5.0,
    "scan_interval": 60,
}
stop = False

@contextmanager
def conn():
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()

def init():
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS settings(
            id INTEGER PRIMARY KEY CHECK(id=1), growth_24h REAL, growth_4h REAL,
            growth_1h REAL, growth_15m REAL, growth_5m REAL, min_volume REAL,
            rsi_level REAL, funding_level REAL, oi_growth REAL, scan_interval INTEGER)""")
        c.execute("""CREATE TABLE IF NOT EXISTS watchlist(
            symbol TEXT PRIMARY KEY, price REAL, change_24h REAL, change_4h REAL,
            change_1h REAL, change_15m REAL, change_5m REAL, volume REAL,
            rsi REAL, ema9 REAL, ema21 REAL, funding REAL, oi_change REAL,
            stage TEXT, reasons TEXT, trigger_reason TEXT, detected_at TEXT, updated_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS observations(
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, observed_at TEXT,
            price REAL, change_24h REAL, change_4h REAL, change_1h REAL,
            change_15m REAL, change_5m REAL, volume REAL, rsi REAL,
            ema9 REAL, ema21 REAL, funding REAL, oi_change REAL, stage TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS runtime(
            id INTEGER PRIMARY KEY CHECK(id=1), last_scan TEXT, last_error TEXT,
            is_running INTEGER DEFAULT 0, scanned INTEGER DEFAULT 0, checked INTEGER DEFAULT 0)""")
        c.execute("INSERT OR IGNORE INTO runtime(id) VALUES(1)")
        runtime_cols = {r["name"] for r in c.execute("PRAGMA table_info(runtime)")}
        if "checked" not in runtime_cols:
            c.execute("ALTER TABLE runtime ADD COLUMN checked INTEGER DEFAULT 0")
        # Upgrade the database created by the first web-panel release.
        cols = {r["name"] for r in c.execute("PRAGMA table_info(watchlist)")}
        additions = {"change_24h":"REAL","change_4h":"REAL","change_1h":"REAL",
            "change_15m":"REAL","change_5m":"REAL","rsi":"REAL","ema9":"REAL",
            "ema21":"REAL","funding":"REAL","oi_change":"REAL","stage":"TEXT",
            "reasons":"TEXT","trigger_reason":"TEXT","detected_at":"TEXT","updated_at":"TEXT"}
        for name, typ in additions.items():
            if name not in cols:
                c.execute(f"ALTER TABLE watchlist ADD COLUMN {name} {typ}")
        old = {r["name"] for r in c.execute("PRAGMA table_info(settings)")}
        for name, value in DEFAULTS.items():
            if name not in old:
                typ = "INTEGER" if name == "scan_interval" else "REAL"
                c.execute(f"ALTER TABLE settings ADD COLUMN {name} {typ}")
                c.execute(f"UPDATE settings SET {name}=? WHERE id=1", (value,))
        c.execute("INSERT OR IGNORE INTO settings(id,growth_24h,growth_4h,growth_1h,growth_15m,growth_5m,min_volume,rsi_level,funding_level,oi_growth,scan_interval) VALUES(1,100,35,20,10,5,1000000,75,0.0003,5,60)")

def get_settings():
    with conn() as c:
        row = c.execute("SELECT * FROM settings WHERE id=1").fetchone()
        return dict(row)

def set_runtime(**values):
    if not values: return
    with conn() as c:
        c.execute("UPDATE runtime SET " + ",".join(k+"=?" for k in values) + " WHERE id=1", tuple(values.values()))

def api(path, params=None):
    r = requests.get(BASE + path, params=params, timeout=15,
                     headers={"User-Agent":"futures-pump-short-monitor/2.0"})
    if r.status_code == 429:
        raise RuntimeError("Binance API rate limit (429); increase scan interval")
    r.raise_for_status()
    return r.json()

def ema(values, period):
    if len(values) < period: return None
    k = 2/(period+1)
    value = sum(values[:period])/period
    for v in values[period:]:
        value = v*k + value*(1-k)
    return value

def rsi(values, period=14):
    if len(values) <= period: return None
    gains, losses = [], []
    for a,b in zip(values[:-1], values[1:]):
        gains.append(max(b-a,0)); losses.append(max(a-b,0))
    avg_gain = sum(gains[:period])/period
    avg_loss = sum(losses[:period])/period
    out=[]
    for i in range(period, len(gains)):
        avg_gain=(avg_gain*(period-1)+gains[i])/period
        avg_loss=(avg_loss*(period-1)+losses[i])/period
        out.append(100 if avg_loss == 0 else 100-100/(1+avg_gain/avg_loss))
    return out[-1] if out else (100 if avg_loss == 0 else 100-100/(1+avg_gain/avg_loss))

def pct_from(candles, bars, current):
    # Compare current price with the open of the candle that began bars*5m ago.
    idx = max(0, len(candles)-bars-1)
    base = float(candles[idx][1])
    return ((current/base)-1)*100 if base else 0.0

def analyze_symbol(symbol, ticker, funding_map, cfg):
    try:
        candles = api("/fapi/v1/klines", {"symbol":symbol,"interval":"5m","limit":100})
        if len(candles) < 30: return {"symbol":symbol,"_status":"error"}
        price=float(ticker.get("lastPrice") or 0)
        volume=float(ticker.get("quoteVolume") or 0)
        if price <= 0: return {"symbol":symbol,"_status":"error"}
        closes=[float(x[4]) for x in candles[:-1]]  # closed candles only
        lows=[float(x[3]) for x in candles[:-1]]
        rsi_now=rsi(closes)
        rsi_prev=rsi(closes[:-1]) if len(closes)>30 else None
        e9=ema(closes,9); e21=ema(closes,21)
        changes={
            "24h":float(ticker.get("priceChangePercent") or 0),
            "4h":pct_from(candles,48,price),
            "1h":pct_from(candles,12,price),
            "15m":pct_from(candles,3,price),
            "5m":pct_from(candles,1,price),
        }
        funding=funding_map.get(symbol)
        oi_change=None
        pump_any = any(changes[k] >= cfg["growth_"+k] for k in ("24h","4h","1h","15m","5m"))
        near_any = any(changes[k] >= cfg["growth_"+k]*0.8 for k in ("24h","4h","1h","15m","5m"))
        if volume < cfg["min_volume"] or not near_any: return {"symbol":symbol,"_status":"not_candidate"}
        interval_names={"24h":"24 часа","4h":"4 часа","1h":"1 час","15m":"15 минут","5m":"5 минут"}
        triggers=[(changes[k]/cfg["growth_"+k],k) for k in ("24h","4h","1h","15m","5m")
                  if changes[k] >= cfg["growth_"+k]*0.8]
        trigger_ratio,trigger_period=max(triggers)
        trigger_reason=(f"Рост за {interval_names[trigger_period]}: "
                        f"{changes[trigger_period]:+.2f}% (порог {cfg['growth_'+trigger_period]:.2f}%)")
        try:
            oi=api("/futures/data/openInterestHist",{"symbol":symbol,"period":"15m","limit":2})
            if len(oi)>=2:
                old=float(oi[0].get("sumOpenInterestValue") or 0)
                new=float(oi[-1].get("sumOpenInterestValue") or 0)
                oi_change=((new/old)-1)*100 if old else None
        except Exception as e:
            log.warning("OI %s: %s",symbol,e)
        reasons=[]
        if rsi_now is not None and rsi_now>=cfg["rsi_level"]: reasons.append("RSI перегрет")
        if funding is not None and funding>=cfg["funding_level"]: reasons.append("Funding повышен")
        if oi_change is not None and oi_change>=cfg["oi_growth"]: reasons.append("Open Interest растёт")
        # Confirmed breakdown: last CLOSED 5m candle closes below prior candle low,
        # below EMA9, while RSI is falling versus the previous closed-candle RSI.
        breakdown = (len(closes)>=32 and e9 is not None and
                     closes[-1] < lows[-2] and closes[-1] < e9 and
                     rsi_now is not None and rsi_prev is not None and rsi_now < rsi_prev)
        if breakdown and pump_any and reasons:
            stage="SHORT SIGNAL"
        elif pump_any and reasons:
            stage="SHORT WATCH"
        elif pump_any:
            stage="PUMP DETECTED"
        else:
            stage="PUMP ANALYSIS"
        return {"symbol":symbol,"price":price,"volume":volume,**{
            "change_"+k: v for k,v in changes.items()},
            "rsi":rsi_now,"ema9":e9,"ema21":e21,"funding":funding,
            "oi_change":oi_change,"stage":stage,"reasons":", ".join(reasons) or "Ожидание подтверждений",
            "trigger_reason":trigger_reason,"_status":"candidate"}
    except Exception as e:
        log.warning("Analysis %s: %s",symbol,e)
        return {"symbol":symbol,"_status":"error"}

def scan():
    cfg=get_settings()
    tickers=api("/fapi/v1/ticker/24hr")
    info=api("/fapi/v1/exchangeInfo")
    valid={x["symbol"] for x in info["symbols"] if x.get("contractType")=="PERPETUAL"
           and x.get("quoteAsset")=="USDT" and x.get("status")=="TRADING"}
    ticker_map={x["symbol"]:x for x in tickers if x.get("symbol") in valid}
    try:
        premiums=api("/fapi/v1/premiumIndex")
        funding_map={x["symbol"]:float(x.get("lastFundingRate") or 0)
                     for x in premiums if x.get("symbol")}
    except Exception:
        funding_map={}
    results=[]
    checked_symbols=[]
    # One 5m candle request per USDT perpetual; concurrent requests keep the cycle practical.
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures=[pool.submit(analyze_symbol,sym,t,funding_map,cfg)
                 for sym,t in ticker_map.items()]
        for f in as_completed(futures):
            try:
                item=f.result()
                if not item or item.get("_status")=="error":
                    continue
                checked_symbols.append(item["symbol"])
                if item.get("_status")=="candidate":
                    results.append(item)
            except Exception as e:
                log.warning("Worker failed: %s",e)
    now=datetime.now(timezone.utc).isoformat()
    with conn() as c:
        for x in results:
            old=c.execute("SELECT detected_at FROM watchlist WHERE symbol=?",(x["symbol"],)).fetchone()
            detected=old["detected_at"] if old and old["detected_at"] else now
            c.execute("""INSERT INTO watchlist(symbol,price,change_24h,change_4h,change_1h,change_15m,change_5m,volume,rsi,ema9,ema21,funding,oi_change,stage,reasons,trigger_reason,detected_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(symbol) DO UPDATE SET price=excluded.price,change_24h=excluded.change_24h,
            change_4h=excluded.change_4h,change_1h=excluded.change_1h,change_15m=excluded.change_15m,
            change_5m=excluded.change_5m,volume=excluded.volume,rsi=excluded.rsi,ema9=excluded.ema9,
            ema21=excluded.ema21,funding=excluded.funding,oi_change=excluded.oi_change,
            stage=excluded.stage,reasons=excluded.reasons,trigger_reason=excluded.trigger_reason,updated_at=excluded.updated_at""",
            (x["symbol"],x["price"],x["change_24h"],x["change_4h"],x["change_1h"],
             x["change_15m"],x["change_5m"],x["volume"],x["rsi"],x["ema9"],x["ema21"],
             x["funding"],x["oi_change"],x["stage"],x["reasons"],x["trigger_reason"],detected,now))
            c.execute("""INSERT INTO observations(symbol,observed_at,price,change_24h,change_4h,change_1h,change_15m,change_5m,volume,rsi,ema9,ema21,funding,oi_change,stage)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (x["symbol"],now,x["price"],x["change_24h"],x["change_4h"],x["change_1h"],
             x["change_15m"],x["change_5m"],x["volume"],x["rsi"],x["ema9"],x["ema21"],
             x["funding"],x["oi_change"],x["stage"]))
        # Remove only symbols successfully analyzed in this cycle that no longer qualify.
        # Per-symbol API failures are excluded from checked_symbols and therefore preserved.
        active_symbols={x["symbol"] for x in results}
        for symbol in checked_symbols:
            if symbol not in active_symbols:
                c.execute("DELETE FROM watchlist WHERE symbol=?",(symbol,))
        # Remove legacy rows with no stage; observation history remains untouched.
        c.execute("DELETE FROM watchlist WHERE stage IS NULL OR stage=''")
        # Retain rolling 90-day observation history.
        cutoff=(datetime.now(timezone.utc)-timedelta(days=90)).isoformat()
        c.execute("DELETE FROM observations WHERE observed_at < ?",(cutoff,))
    set_runtime(last_scan=now,last_error=None,is_running=1,scanned=len(results),checked=len(ticker_map))

def scanner_loop():
    while not stop:
        started=time.monotonic()
        try: scan()
        except Exception as e:
            log.exception("Scan failed")
            set_runtime(last_error=str(e),is_running=1)
        cfg=get_settings()
        time.sleep(max(5,int(cfg["scan_interval"])-(time.monotonic()-started)))

@app.on_event("startup")
def startup():
    global stop
    stop=False
    init()
    import threading
    threading.Thread(target=scanner_loop,daemon=True).start()

@app.on_event("shutdown")
def shutdown():
    global stop
    stop=True

@app.get("/",response_class=HTMLResponse)
def home(request:Request):
    with conn() as c:
        rows=[dict(x) for x in c.execute("SELECT * FROM watchlist WHERE stage IS NOT NULL AND stage!='' ORDER BY CASE stage WHEN 'SHORT SIGNAL' THEN 0 WHEN 'SHORT WATCH' THEN 1 WHEN 'PUMP DETECTED' THEN 2 ELSE 3 END, change_24h DESC")]
        rt=dict(c.execute("SELECT * FROM runtime WHERE id=1").fetchone())
        history=c.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    labels={"SHORT SIGNAL":"Сигнал на возможный шорт","SHORT WATCH":"Наблюдение: возможен шорт",
            "PUMP DETECTED":"Памп подтверждён","PUMP ANALYSIS":"Анализ пампа"}
    return templates.TemplateResponse("index.html",{"request":request,"rows":rows,
        "runtime":rt,"history_count":history,"stage_labels":labels})

@app.post("/settings")
def save_settings(
    growth_24h:float=Form(...),growth_4h:float=Form(...),growth_1h:float=Form(...),
    growth_15m:float=Form(...),growth_5m:float=Form(...),min_volume:float=Form(...),
    rsi_level:float=Form(...),funding_level:float=Form(...),oi_growth:float=Form(...),
    scan_interval:int=Form(...)):
    vals=[growth_24h,growth_4h,growth_1h,growth_15m,growth_5m,min_volume,rsi_level,funding_level,oi_growth]
    if any(v<=0 for v in vals) or scan_interval<30 or scan_interval>3600:
        return JSONResponse({"error":"Все пороги должны быть положительными; интервал 30–3600 секунд"},400)
    with conn() as c:
        c.execute("""UPDATE settings SET growth_24h=?,growth_4h=?,growth_1h=?,growth_15m=?,growth_5m=?,
        min_volume=?,rsi_level=?,funding_level=?,oi_growth=?,scan_interval=? WHERE id=1""",
        (growth_24h,growth_4h,growth_1h,growth_15m,growth_5m,min_volume,rsi_level,funding_level/100,oi_growth,scan_interval))
    return RedirectResponse("/settings",303)

@app.get("/settings",response_class=HTMLResponse)
def settings_page(request:Request):
    return templates.TemplateResponse("settings.html",{"request":request,"settings":get_settings()})

@app.get("/coin/{symbol}",response_class=HTMLResponse)
def coin_detail(request:Request,symbol:str):
    symbol=symbol.upper()
    with conn() as c:
        item=c.execute("SELECT * FROM watchlist WHERE symbol=?",(symbol,)).fetchone()
        history=[dict(x) for x in c.execute(
            "SELECT * FROM observations WHERE symbol=? ORDER BY observed_at DESC LIMIT 288",(symbol,))]
    if not item:
        return HTMLResponse("Монета не найдена в текущем списке наблюдения",status_code=404)
    labels={"SHORT SIGNAL":"Сигнал на возможный шорт","SHORT WATCH":"Наблюдение: возможен шорт",
            "PUMP DETECTED":"Памп подтверждён","PUMP ANALYSIS":"Анализ пампа"}
    return templates.TemplateResponse("coin.html",{"request":request,"coin":dict(item),
        "history":history,"stage_labels":labels})

@app.post("/scan")
def manual_scan():
    try: scan()
    except Exception as e: set_runtime(last_error=str(e))
    return RedirectResponse("/",303)

@app.get("/history",response_class=HTMLResponse)
def history(request:Request):
    with conn() as c:
        rows=[dict(x) for x in c.execute("SELECT symbol,stage,MAX(observed_at) AS observed_at,COUNT(*) AS samples FROM observations GROUP BY symbol,stage ORDER BY observed_at DESC LIMIT 200")]
    return templates.TemplateResponse("history.html",{"request":request,"rows":rows})

@app.get("/health")
def health():
    with conn() as c:
        rt=dict(c.execute("SELECT * FROM runtime WHERE id=1").fetchone())
    return {"status":"ok","runtime":rt}
