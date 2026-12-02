"""Indian market clock (IST, UTC+05:30, no DST) and NSE trading-day logic.

A fixed offset is used on purpose: Windows' embedded Python has no tz database (zoneinfo
would need the tzdata package), and India has no daylight saving time.
"""
from datetime import datetime, timedelta, timezone, date, time

IST = timezone(timedelta(hours=5, minutes=30), "IST")

# NSE equity / F&O trading holidays (weekday closures). Source: NSE circulars
# NSE/CMTR/71775 (12 Dec 2025) and NSE/CMTR/72260 (15 Jan 2026 added).
# 2027: NSE had not published its list when this was written (Dec 2026); only Republic Day is
# included. Add more under Trading -> Settings -> Extra holidays.
NSE_HOLIDAYS = {
    "2026-01-15", "2026-01-26", "2026-03-03", "2026-03-26", "2026-03-31", "2026-04-03",
    "2026-04-14", "2026-05-01", "2026-05-28", "2026-06-26", "2026-09-14", "2026-10-02",
    "2026-10-20", "2026-11-10", "2026-11-24", "2026-12-25",
    "2027-01-26",
}
HOLIDAY_YEARS_KNOWN = {2026}

T_PREOPEN, T_ORDER_END, T_OPEN = time(9, 0), time(9, 8), time(9, 15)
T_CLOSING, T_CLOSE, T_POST_END = time(15, 0), time(15, 30), time(16, 0)

# phase name -> time it is due on a trading day
EVENTS = [("premarket", T_PREOPEN), ("open", T_OPEN), ("closing", T_CLOSING), ("post_close", T_CLOSE)]

WINDOW_LABELS = {
    "weekend": "Weekend – market closed",
    "holiday": "NSE holiday – market closed",
    "pre_market": "Before pre-open",
    "pre_open": "Pre-open session (9:00–9:15)",
    "open": "Market open",
    "closing": "Closing window (15:00–15:30)",
    "post_close": "Post-close (15:30–16:00)",
    "closed": "Market closed",
}


def now_ist():
    return datetime.now(IST)


def to_ist(dt=None):
    """Aware datetimes are converted; naive ones are taken as already IST."""
    if dt is None:
        return now_ist()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _holidays(extra=()):
    return NSE_HOLIDAYS | {str(x).strip() for x in (extra or []) if str(x).strip()}


def is_trading_day(d, extra_holidays=()):
    if isinstance(d, datetime):
        d = to_ist(d).date()
    return d.weekday() < 5 and d.isoformat() not in _holidays(extra_holidays)


def next_trading_day(d, extra_holidays=()):
    if isinstance(d, datetime):
        d = to_ist(d).date()
    n = d + timedelta(days=1)
    for _ in range(30):
        if is_trading_day(n, extra_holidays):
            return n
        n += timedelta(days=1)
    return n


def window(dt=None, extra_holidays=()):
    dt = to_ist(dt)
    d, t = dt.date(), dt.time()
    if d.weekday() >= 5:
        return "weekend"
    if not is_trading_day(d, extra_holidays):
        return "holiday"
    if t < T_PREOPEN:
        return "pre_market"
    if t < T_OPEN:
        return "pre_open"
    if t < T_CLOSING:
        return "open"
    if t < T_CLOSE:
        return "closing"
    if t < T_POST_END:
        return "post_close"
    return "closed"


def monitoring_window(dt=None, extra_holidays=()):
    """True while live prices should be watched (9:15–15:30 on a trading day)."""
    return window(dt, extra_holidays) in ("open", "closing")


def next_event(dt=None, extra_holidays=()):
    dt = to_ist(dt)
    d = dt.date()
    for _ in range(40):
        if is_trading_day(d, extra_holidays):
            for name, t in EVENTS:
                at = datetime.combine(d, t, IST)
                if at > dt:
                    return {"name": name, "at": at.isoformat(), "in_seconds": int((at - dt).total_seconds())}
        d += timedelta(days=1)
    return None


def due_phases(dt=None, done=(), extra_holidays=()):
    """Phases that should run now (in order) and have not run today.
    premarket/open only make sense before 15:00; closing/post_close can catch up later the same day."""
    dt = to_ist(dt)
    if not is_trading_day(dt, extra_holidays):
        return []
    t, done, out = dt.time(), set(done or ()), []
    if T_PREOPEN <= t < T_CLOSING:
        if "premarket" not in done:
            out.append("premarket")
        if t >= T_OPEN and "open" not in done:
            out.append("open")
    if t >= T_CLOSING and "closing" not in done:
        out.append("closing")
    if t >= T_CLOSE and "post_close" not in done:
        out.append("post_close")
    return out


def session(dt=None, extra_holidays=()):
    dt = to_ist(dt)
    w = window(dt, extra_holidays)
    sub = ""
    if w == "pre_open":
        sub = "order entry (9:00–9:08)" if dt.time() < T_ORDER_END else "order matching / buffer (9:08–9:15)"
    info = {
        "now": dt.isoformat(), "epoch": dt.timestamp(), "date": dt.date().isoformat(), "time": dt.strftime("%H:%M:%S"),
        "window": w, "label": WINDOW_LABELS[w], "sub": sub,
        "trading_day": is_trading_day(dt, extra_holidays),
        "monitoring": w in ("open", "closing"),
        "next_event": next_event(dt, extra_holidays),
        "next_trading_day": next_trading_day(dt, extra_holidays).isoformat(),
    }
    if dt.year not in HOLIDAY_YEARS_KNOWN:
        info["holiday_note"] = f"NSE's {dt.year} holiday list is not built in yet; add closures under Settings → Extra holidays."
    return info


def parse_hhmm(s, default):
    try:
        h, m = str(s).split(":")[:2]
        return time(int(h), int(m))
    except Exception:
        return default


def at_today(dt, hhmm, default):
    dt = to_ist(dt)
    return datetime.combine(dt.date(), parse_hhmm(hhmm, default), IST)
