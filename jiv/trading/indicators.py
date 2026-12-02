"""Plain-Python technical indicators (no numpy/pandas). Bars are dicts: t (epoch s), o, h, l, c, v."""
from datetime import datetime
from .ist import IST, T_OPEN


def ema(values, n):
    vals = [float(v) for v in values if v is not None]
    if len(vals) < n or n <= 0:
        return None
    k = 2.0 / (n + 1)
    e = sum(vals[:n]) / n
    for v in vals[n:]:
        e = v * k + e * (1 - k)
    return e


def rsi(closes, n=14):
    c = [float(v) for v in closes if v is not None]
    if len(c) < n + 1:
        return None
    gains = [max(0.0, c[i] - c[i - 1]) for i in range(1, len(c))]
    losses = [max(0.0, c[i - 1] - c[i]) for i in range(1, len(c))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return 100.0 - 100.0 / (1 + ag / al)


def atr(bars, n=14):
    if len(bars) < n + 1:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["h"], bars[i]["l"], bars[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    a = sum(trs[:n]) / n
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def pivots(h, l, c):
    p = (h + l + c) / 3.0
    return {"P": p, "R1": 2 * p - l, "S1": 2 * p - h, "R2": p + (h - l), "S2": p - (h - l),
            "R3": h + 2 * (p - l), "S3": l - 2 * (h - p)}


def vwap(bars):
    """Session VWAP. Index bars carry no volume on free feeds: falls back to the mean typical price."""
    if not bars:
        return None
    pv = sum((b["h"] + b["l"] + b["c"]) / 3.0 * (b.get("v") or 0) for b in bars)
    vol = sum((b.get("v") or 0) for b in bars)
    if vol > 0:
        return pv / vol
    return sum((b["h"] + b["l"] + b["c"]) / 3.0 for b in bars) / len(bars)


def bar_time(b):
    return datetime.fromtimestamp(b["t"], IST)


def today_bars(bars, day):
    return [b for b in bars if bar_time(b).date() == day]


def opening_range(bars, minutes=15):
    """High/low of the first `minutes` from 9:15 IST (bars of one session). None until that range is complete."""
    if not bars:
        return None
    d = bar_time(bars[0]).date()
    start = datetime.combine(d, T_OPEN, IST).timestamp()
    end = start + minutes * 60
    rng = [b for b in bars if start <= b["t"] < end]
    if not rng or bars[-1]["t"] < end - 60:
        return None
    return {"high": max(b["h"] for b in rng), "low": min(b["l"] for b in rng), "minutes": minutes}


def trend(close, e20, e50):
    if None in (close, e20, e50):
        return "unknown"
    if close > e20 > e50:
        return "up"
    if close < e20 < e50:
        return "down"
    return "range"
