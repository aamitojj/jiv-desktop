"""Free market data with caching and graceful failure.

Order of sources:
  * history (daily / intraday bars): yfinance if it is installed, else Yahoo's public chart endpoint (no key, no card)
  * live quotes: Zerodha Kite Connect (READ-ONLY, only when the user has entered their own key + access token),
    otherwise Yahoo.  NSE's public site is used best-effort for the 9:08 pre-open price only.
Free data may be delayed; it is labelled with its source and time everywhere.

KiteReadOnly can call ONLY the endpoints in KITE_ALLOWED (quotes + the session-token exchange).
Any other path – including every order endpoint – raises before a request is made.
"""
import asyncio, hashlib, json, re, time
import xml.etree.ElementTree as ET
from pathlib import Path
import httpx

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
ALIASES = {"NIFTY": "^NSEI", "NIFTY50": "^NSEI", "NIFTY 50": "^NSEI", "BANKNIFTY": "^NSEBANK", "NIFTYBANK": "^NSEBANK",
           "NIFTY BANK": "^NSEBANK", "SENSEX": "^BSESN", "FINNIFTY": "NIFTY_FIN_SERVICE.NS", "INDIAVIX": "^INDIAVIX"}
KITE_NAMES = {"^NSEI": "NSE:NIFTY 50", "^NSEBANK": "NSE:NIFTY BANK", "^BSESN": "BSE:SENSEX",
              "NIFTY_FIN_SERVICE.NS": "NSE:NIFTY FIN SERVICE", "^INDIAVIX": "NSE:INDIA VIX"}
GLOBAL_CUES = [("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^DJI", "Dow Jones"), ("^N225", "Nikkei 225"),
               ("^HSI", "Hang Seng"), ("^INDIAVIX", "India VIX"), ("USDINR=X", "USD/INR"), ("CL=F", "Crude oil"), ("GC=F", "Gold")]
NEWS_FEEDS = [
    ("Google News", "https://news.google.com/rss/search?q=Nifty+OR+Sensex+stock+market+India&hl=en-IN&gl=IN&ceid=IN:en"),
    ("Economic Times", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
]


def norm_symbol(s):
    s = str(s or "").strip().upper()
    if not s:
        return ""
    if s in ALIASES:
        return ALIASES[s]
    if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO") or "=" in s:
        return s
    if s.startswith("NSE:"):
        return s[4:] + ".NS"
    if s.startswith("BSE:"):
        return s[4:] + ".BO"
    return re.sub(r"[^A-Z0-9&_\-]", "", s) + ".NS"


def kite_name(sym):
    if sym in KITE_NAMES:
        return KITE_NAMES[sym]
    if sym.endswith(".BO"):
        return "BSE:" + sym[:-3]
    return "NSE:" + sym.replace(".NS", "")


def redact(text, secrets):
    t = str(text or "")
    for s in secrets or []:
        if s and len(str(s)) >= 4:
            t = t.replace(str(s), "••••")
    return t


class DataError(Exception):
    pass


# ---------------------------------------------------------------- Kite (read-only)

KITE_ROOT = "https://api.kite.trade"
KITE_ALLOWED = {("GET", "/quote"), ("GET", "/quote/ltp"), ("GET", "/quote/ohlc"), ("POST", "/session/token")}


class KiteReadOnly:
    """Quotes only. There is deliberately no method for orders, GTT, positions changes or funds transfer."""

    def __init__(self, api_key, access_token="", transport=None, timeout=8.0):
        self.api_key, self.access_token = (api_key or "").strip(), (access_token or "").strip()
        self.transport, self.timeout = transport, timeout

    @property
    def ready(self):
        return bool(self.api_key and self.access_token)

    async def _request(self, method, path, params=None, data=None):
        if (method.upper(), path) not in KITE_ALLOWED:
            raise PermissionError(f"Jiv's Kite client is read-only: {method} {path} is not allowed")
        headers = {"X-Kite-Version": "3"}
        if self.access_token:
            headers["Authorization"] = f"token {self.api_key}:{self.access_token}"
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as c:
            r = await c.request(method.upper(), KITE_ROOT + path, params=params, data=data, headers=headers)
        try:
            body = r.json()
        except Exception:
            body = {}
        if r.status_code >= 400 or body.get("status") == "error":
            msg = redact(body.get("message") or r.text[:200], [self.api_key, self.access_token])
            raise DataError(f"Kite {r.status_code}: {msg}")
        return body.get("data") or {}

    async def exchange_token(self, request_token, api_secret):
        """Turn the request_token from Kite's login redirect into an access token (valid until ~6 AM next day)."""
        checksum = hashlib.sha256((self.api_key + request_token.strip() + api_secret.strip()).encode()).hexdigest()
        d = await self._request("POST", "/session/token", data={"api_key": self.api_key, "request_token": request_token.strip(),
                                                                 "checksum": checksum})
        self.access_token = d.get("access_token", "")
        return self.access_token

    async def quotes(self, symbols):
        names = {kite_name(s): s for s in symbols}
        d = await self._request("GET", "/quote/ohlc", params=[("i", n) for n in names])
        out = {}
        for n, q in d.items():
            sym = names.get(n)
            if not sym:
                continue
            o = q.get("ohlc") or {}
            out[sym] = {"last": q.get("last_price"), "open": o.get("open"), "day_high": o.get("high"), "day_low": o.get("low"),
                        "prev_close": o.get("close"), "ts": time.time(), "source": "Zerodha Kite (read-only)"}
        return out


# ---------------------------------------------------------------- Yahoo / yfinance

def _bars_from_chart(res):
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    bars = []
    for i, t in enumerate(ts):
        try:
            o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        except (KeyError, IndexError):
            continue
        if None in (o, h, l, c):
            continue
        bars.append({"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float((q.get("volume") or [0] * len(ts))[i] or 0)})
    return bars


class MarketData:
    def __init__(self, cache_dir, settings_fn=dict, transport=None):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.settings_fn, self.transport = settings_fn, transport
        self.mem = {}
        self.last_errors = {}
        self.source_used = {}

    # -- cache helpers
    def _mget(self, key, ttl):
        v = self.mem.get(key)
        return v[1] if v and time.time() - v[0] < ttl else None

    def _mput(self, key, val):
        self.mem[key] = (time.time(), val)

    def _disk(self, key):
        return self.cache_dir / (re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".json")

    def _dget(self, key, ttl):
        p = self._disk(key)
        try:
            if p.exists() and (ttl is None or time.time() - p.stat().st_mtime < ttl):
                return json.loads(p.read_text("utf-8"))
        except Exception:
            pass
        return None

    def _dput(self, key, val):
        try:
            self._disk(key).write_text(json.dumps(val), "utf-8")
        except Exception:
            pass

    async def _get_json(self, url, params=None, timeout=10.0, headers=None):
        async with httpx.AsyncClient(timeout=timeout, transport=self.transport, headers={**UA, **(headers or {})},
                                     follow_redirects=True) as c:
            r = await c.get(url, params=params)
            r.raise_for_status()
            return r.json()

    async def chart(self, sym, rng="1y", interval="1d"):
        d = await self._get_json(YAHOO + sym, params={"range": rng, "interval": interval, "includePrePost": "false"})
        res = ((d.get("chart") or {}).get("result") or [None])[0]
        if not res:
            raise DataError(f"no data for {sym}")
        return res

    def _yf_history(self, sym, period, interval):
        import yfinance as yf          # optional; not bundled
        df = yf.Ticker(sym).history(period=period, interval=interval, auto_adjust=False)
        bars = []
        for idx, row in df.iterrows():
            bars.append({"t": int(idx.timestamp()), "o": float(row["Open"]), "h": float(row["High"]), "l": float(row["Low"]),
                         "c": float(row["Close"]), "v": float(row.get("Volume", 0) or 0)})
        return bars

    async def daily(self, sym, force=False):
        """~1 year of daily bars, oldest first. Cached on disk for 6 h; a stale copy is used if every source fails."""
        key = f"daily_{sym}"
        if not force:
            c = self._dget(key, 6 * 3600)
            if c:
                return c
        bars, err = None, None
        if self.settings_fn().get("use_yfinance", True):
            try:
                bars = await asyncio.to_thread(self._yf_history, sym, "1y", "1d")
                self.source_used["history"] = "yfinance"
            except ImportError:
                pass
            except Exception as e:
                err = e
        if not bars:
            try:
                bars = _bars_from_chart(await self.chart(sym, "1y", "1d"))
                self.source_used["history"] = "Yahoo Finance chart API"
            except Exception as e:
                err = e
        if bars:
            self._dput(key, bars)
            return bars
        stale = self._dget(key, None)
        self.last_errors[sym] = f"daily data: {err}"
        if stale:
            return stale
        raise DataError(f"{sym}: {err}")

    async def intraday(self, sym, interval="5m", ttl=20):
        key = f"intra_{sym}_{interval}"
        c = self._mget(key, ttl)
        if c is not None:
            return c
        res = await self.chart(sym, "1d", interval)
        bars = _bars_from_chart(res)
        self._mput(key, bars)
        return bars

    async def _yahoo_quote(self, sym):
        res = await self.chart(sym, "1d", "1m")
        m = res.get("meta") or {}
        bars = _bars_from_chart(res)
        return {"last": m.get("regularMarketPrice"), "open": bars[0]["o"] if bars else None,
                "day_high": m.get("regularMarketDayHigh"), "day_low": m.get("regularMarketDayLow"),
                "prev_close": m.get("chartPreviousClose") or m.get("previousClose"),
                "ts": m.get("regularMarketTime") or time.time(), "source": "Yahoo Finance (may be delayed)"}

    def kite(self):
        s = self.settings_fn()
        if s.get("data_source", "auto") == "yahoo":
            return None
        k = KiteReadOnly(s.get("kite_api_key", ""), s.get("kite_access_token", ""), self.transport)
        return k if k.ready else None

    async def quotes(self, symbols, ttl=2.0):
        """{sym: quote}. Missing symbols are simply absent (errors kept in last_errors)."""
        symbols = list(dict.fromkeys(symbols))
        out, need = {}, []
        for s in symbols:
            c = self._mget("q_" + s, ttl)
            if c:
                out[s] = c
            else:
                need.append(s)
        if not need:
            return out
        k = self.kite()
        if k:
            try:
                got = await k.quotes(need)
                for s, q in got.items():
                    self._mput("q_" + s, q); out[s] = q
                need = [s for s in need if s not in got]
            except Exception as e:
                self.last_errors["kite"] = str(e)
        async def one(s):
            try:
                q = await self._yahoo_quote(s)
                if q.get("last") is not None:
                    self._mput("q_" + s, q); out[s] = q
            except Exception as e:
                self.last_errors[s] = f"quote: {e}"
        await asyncio.gather(*(one(s) for s in need))
        return out

    async def global_cues(self):
        c = self._mget("cues", 300)
        if c:
            return c
        async def one(sym, name):
            try:
                res = await self.chart(sym, "5d", "1d")
                m = res.get("meta") or {}
                closes = [b["c"] for b in _bars_from_chart(res)]
                last = m.get("regularMarketPrice") or (closes[-1] if closes else None)
                prev = closes[-2] if len(closes) >= 2 else m.get("chartPreviousClose")
                if last and prev:
                    return {"symbol": sym, "name": name, "last": round(last, 2), "change_pct": round((last - prev) / prev * 100, 2)}
            except Exception as e:
                self.last_errors[sym] = str(e)
            return None
        res = [r for r in await asyncio.gather(*(one(s, n) for s, n in GLOBAL_CUES)) if r]
        self._mput("cues", res)
        return res

    async def news(self, limit=10):
        c = self._mget("news", 600)
        if c is not None:
            return c
        items = []
        async with httpx.AsyncClient(timeout=8.0, transport=self.transport, headers=UA, follow_redirects=True) as cl:
            for src, url in NEWS_FEEDS:
                try:
                    r = await cl.get(url)
                    r.raise_for_status()
                    if b"<!DOCTYPE" in r.content.upper() or b"<!ENTITY" in r.content.upper():
                        continue
                    root = ET.fromstring(r.content)  # nosec B314
                    for it in root.iter("item"):
                        t = (it.findtext("title") or "").strip()
                        if t:
                            items.append({"title": t, "link": (it.findtext("link") or "").strip(), "source": src,
                                          "published": (it.findtext("pubDate") or "").strip()})
                        if sum(1 for x in items if x["source"] == src) >= limit:
                            break
                except Exception as e:
                    self.last_errors["news_" + src] = str(e)
        seen, out = set(), []
        for it in items:
            k = it["title"].lower()[:80]
            if k not in seen:
                seen.add(k); out.append(it)
        self._mput("news", out[:limit])
        return out[:limit]

    async def nse_preopen(self):
        """Best effort: NSE's public pre-open page (needs a cookie from the home page and often blocks scripts)."""
        c = self._mget("preopen", 30)
        if c is not None:
            return c
        out = {}
        try:
            async with httpx.AsyncClient(timeout=8.0, transport=self.transport, follow_redirects=True,
                                         headers={**UA, "Accept": "application/json", "Referer": "https://www.nseindia.com/"}) as cl:
                await cl.get("https://www.nseindia.com/")
                for key in ("NIFTY", "FO"):
                    r = await cl.get("https://www.nseindia.com/api/market-data-pre-open", params={"key": key})
                    r.raise_for_status()
                    for row in r.json().get("data", []):
                        md = row.get("metadata") or {}
                        sym = md.get("symbol")
                        if sym and md.get("iep"):
                            out[sym + ".NS"] = {"iep": float(md["iep"]), "prev_close": float(md.get("previousClose") or 0),
                                                "change_pct": float(md.get("pChange") or 0)}
        except Exception as e:
            self.last_errors["nse_preopen"] = str(e)
        self._mput("preopen", out)
        return out
