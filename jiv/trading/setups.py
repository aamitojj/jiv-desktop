"""Setup math, position sizing, rule-based candidates, backup ranking and the setup state machine.
Pure functions over plain dicts so they are easy to test. Nothing here talks to a broker."""
import math
from datetime import datetime
from .ist import IST, to_ist, at_today, T_OPEN, T_CLOSING
from . import indicators as I

TICK = 0.05
INDEX_SYMBOLS = {"^NSEI": "NIFTY", "^NSEBANK": "BANKNIFTY", "^BSESN": "SENSEX", "NIFTY_FIN_SERVICE.NS": "FINNIFTY",
                 "^NSEMDCP50": "MIDCPNIFTY"}
FAILED = {"invalidated", "stopped", "skipped", "expired"}
DONE = FAILED | {"target2", "closed_be", "closed_eod"}


def round_tick(x, tick=TICK):
    return round(round(float(x) / tick) * tick, 2)


def sign(direction):
    return 1 if direction == "long" else -1


def check_levels(direction, entry, stop, targets):
    """'' if levels are consistent, else the reason."""
    try:
        entry, stop = float(entry), float(stop)
        targets = [float(t) for t in targets]
    except (TypeError, ValueError):
        return "non-numeric levels"
    if direction not in ("long", "short"):
        return "direction must be long or short"
    if min([entry, stop] + targets) <= 0 or not targets:
        return "levels must be positive with at least one target"
    s = sign(direction)
    if (entry - stop) * s <= 0:
        return "stop is on the wrong side of entry"
    prev = entry
    for t in targets:
        if (t - prev) * s <= 0:
            return "targets must move away from entry in order"
        prev = t
    return ""


def risk_reward(direction, entry, stop, target):
    risk = abs(entry - stop)
    return round(((target - entry) * sign(direction)) / risk, 2) if risk > 0 else 0.0


def position_size(capital, risk_pct, entry, stop, lot=1, max_leverage=1.0):
    """Quantity so that a stop-out loses at most capital*risk_pct%.
    Stocks are also capped by buying power (capital * max_leverage). Index setups are sized in lots
    (futures-equivalent points x lot size); margin is not modelled for them."""
    capital, risk_pct = max(0.0, float(capital or 0)), max(0.0, float(risk_pct or 0))
    per_unit = abs(float(entry) - float(stop))
    budget = capital * risk_pct / 100.0
    out = {"risk_budget": round(budget, 2), "risk_per_unit": round(per_unit, 2), "qty": 0, "lots": 0, "lot_size": int(lot or 1),
           "capped_by_capital": False}
    if per_unit <= 0 or budget <= 0 or entry <= 0:
        return out
    if lot and lot > 1:
        lots = int(math.floor(budget / (per_unit * lot) + 1e-9))
        out.update(lots=lots, qty=lots * int(lot))
    else:
        qty = int(math.floor(budget / per_unit + 1e-9))
        cap = int(math.floor(capital * max(0.1, float(max_leverage or 1)) / float(entry)))
        if qty > cap:
            qty, out["capped_by_capital"] = cap, True
        out["qty"] = qty
    out["max_loss"] = round(out["qty"] * per_unit, 2)
    out["exposure"] = round(out["qty"] * float(entry), 2)
    return out


def display_name(sym):
    if sym in INDEX_SYMBOLS:
        return INDEX_SYMBOLS[sym]
    return sym.replace(".NS", "").replace(".BO", "")


def is_index(sym):
    return sym in INDEX_SYMBOLS or sym.startswith("^")


def make_setup(symbol, direction, entry, stop, targets, kind, reason, settings, score=50.0, source="rules", now=None, extra=None):
    """Build a complete, sized setup. Raises ValueError on inconsistent levels."""
    entry, stop = round_tick(entry), round_tick(stop)
    targets = [round_tick(t) for t in targets][:3]
    why = check_levels(direction, entry, stop, targets)
    if why:
        raise ValueError(why)
    name = display_name(symbol)
    idx = is_index(symbol)
    lot = int((settings.get("lot_sizes") or {}).get(name, 1)) if idx else 1
    size = position_size(settings.get("capital", 0), settings.get("risk_pct", 1), entry, stop, lot, settings.get("max_leverage", 1))
    risk = abs(entry - stop)
    s = sign(direction)
    now = to_ist(now)
    start = max(now, at_today(now, "09:15", T_OPEN))
    trig_by = datetime.fromtimestamp(start.timestamp() + 60 * int(settings.get("trigger_window_min", 60)), IST)
    no_entry_after = at_today(now, settings.get("no_entry_after", "14:45"), T_CLOSING)
    if trig_by > no_entry_after:
        trig_by = no_entry_after
    gap_limit = round_tick(entry + s * 0.5 * risk)
    validity = {
        "valid_from": start.strftime("%H:%M"),
        "trigger_by": trig_by.strftime("%H:%M"),
        "trigger_by_epoch": trig_by.timestamp(),
        "cancel_if_open_beyond": gap_limit,
        "cancel_if_price_hits": stop,
        "text": [
            f"Enter only after price trades {'above' if s > 0 else 'below'} {entry:.2f} (from {start.strftime('%H:%M')} IST)",
            f"Cancel if it opens {'above' if s > 0 else 'below'} {gap_limit:.2f} (gap past entry)",
            f"Cancel if price hits {stop:.2f} before the entry triggers",
            f"Cancel if not triggered by {trig_by.strftime('%H:%M')} IST",
        ],
    }
    st = {
        "id": "", "symbol": symbol, "name": name, "index": idx, "direction": direction, "kind": kind,
        "entry": entry, "stop": stop, "targets": targets,
        "rr": risk_reward(direction, entry, stop, targets[0]), "rr_final": risk_reward(direction, entry, stop, targets[-1]),
        "size": size, "validity": validity, "reason": reason, "score": round(float(score), 1), "source": source,
        "status": "pending", "events": [], "created": now.isoformat(),
    }
    if size["qty"] == 0:
        per = size["risk_per_unit"] * (lot if idx and lot > 1 else 1)
        st["size"]["note"] = (f"Your risk budget ₹{size['risk_budget']:,.0f} is below the risk of one {'lot' if idx and lot > 1 else 'share'} "
                              f"(₹{per:,.0f}); raise capital/risk % or skip this one.")
        st["score"] = round(max(0.0, st["score"] - 15), 1)
    if extra:
        st.update(extra)
    return st


# ---------------------------------------------------------------- rule-based candidates

def snapshot(symbol, daily, last=None, intraday=None, sentiment=0.0):
    """Indicators for one instrument from daily bars (oldest first, the last bar is the latest COMPLETED session
    unless `last` belongs to a new session)."""
    if not daily or len(daily) < 2:
        return None
    prev = daily[-1]
    closes = [b["c"] for b in daily]
    a = I.atr(daily, 14) or (prev["h"] - prev["l"])
    e20, e50 = I.ema(closes, 20), I.ema(closes, 50)
    last = float(last if last is not None else prev["c"])
    snap = {
        "symbol": symbol, "name": display_name(symbol), "index": is_index(symbol),
        "prev": {k: prev[k] for k in ("o", "h", "l", "c")}, "last": last,
        "gap_pct": round((last - prev["c"]) / prev["c"] * 100, 2) if prev["c"] else 0.0,
        "atr": a, "ema20": e20, "ema50": e50, "rsi": I.rsi(closes, 14),
        "pivots": I.pivots(prev["h"], prev["l"], prev["c"]), "trend": I.trend(prev["c"], e20, e50),
        "sentiment": sentiment,
    }
    if intraday:
        snap["vwap"] = I.vwap(intraday)
        snap["orb"] = I.opening_range(intraday)
    return snap


def _score(snap, direction, kind, entry):
    s = sign(direction)
    score = 50.0
    tr = snap.get("trend")
    if (tr == "up" and s > 0) or (tr == "down" and s < 0):
        score += 20
    elif tr in ("up", "down"):
        score -= 15
    r = snap.get("rsi")
    if r is not None:
        if s > 0:
            score += 10 if 50 <= r <= 70 else (-10 if r > 75 else (-5 if r < 40 else 0))
        else:
            score += 10 if 30 <= r <= 50 else (-10 if r < 25 else (-5 if r > 60 else 0))
    g = snap.get("gap_pct") or 0.0
    if g * s > 0:
        score += 10 if abs(g) < 1.5 else 0
    elif abs(g) > 0.5:
        score -= 5
    score += 5 * s * max(-1.0, min(1.0, snap.get("sentiment") or 0.0))
    if kind in ("pdh_breakout", "pdl_breakdown", "orb_long", "orb_short") and ((tr == "up" and s > 0) or (tr == "down" and s < 0)):
        score += 5
    vw = snap.get("vwap")
    if vw:
        score += 5 if (snap["last"] - vw) * s > 0 else -5
    last = snap.get("last") or entry
    dist = abs(entry - last) / last * 100 if last else 0
    score -= min(20.0, dist * 8)
    return max(0.0, min(100.0, score))


def candidates(snap, settings, now=None):
    """Rule-based setups for one instrument: PDH breakout / PDL breakdown, pivot reclaim / reject, ORB once known."""
    out = []
    if not snap:
        return out
    last, a, pv, prev = snap["last"], snap["atr"] or 0, snap["pivots"], snap["prev"]
    if not last or a <= 0:
        return out
    buf = max(TICK, round_tick(0.0005 * last))
    min_d = 0.003 * last
    d = max(0.5 * a, min_d)
    min_rr = float(settings.get("min_rr", 1.5))
    m1, m2 = max(1.5, min_rr), max(2.5, min_rr + 1)
    trend_txt = f"trend {snap['trend']}, RSI {snap['rsi']:.0f}" if snap.get("rsi") is not None else f"trend {snap['trend']}"

    def add(direction, entry, stop, kind, why, pivot_targets=()):
        s = sign(direction)
        risk = abs(entry - stop)
        t1, t2 = entry + s * m1 * risk, entry + s * m2 * risk
        for p in pivot_targets:              # prefer a pivot level when it is further than the R-multiple
            if p and (p - t1) * s > 0 and (p - entry) * s < 3.5 * risk:
                t1 = p if (p - t2) * s < 0 else t1
        targets = [t1, t2] if (t2 - t1) * s > 0 else [t1]
        try:
            st = make_setup(snap["symbol"], direction, entry, stop, targets, kind, f"{why}; {trend_txt}", settings,
                            _score(snap, direction, kind, entry), "rules", now)
        except ValueError:
            return
        if st["rr"] >= min_rr - 1e-9:
            out.append(st)

    pdh, pdl = prev["h"], prev["l"]
    e = pdh + buf
    add("long", e, e - d, "pdh_breakout", f"Break above previous-day high {pdh:.2f}", (pv["R1"], pv["R2"]))
    e = pdl - buf
    add("short", e, e + d, "pdl_breakdown", f"Break below previous-day low {pdl:.2f}", (pv["S1"], pv["S2"]))
    e = pv["P"] + buf
    if abs(e - last) / last < 0.02:
        stop = max(pv["S1"], e - 0.6 * a)
        stop = min(stop, e - min_d)
        add("long", e, stop, "pivot_reclaim", f"Reclaim of pivot {pv['P']:.2f}", (pv["R1"], pv["R2"]))
        e = pv["P"] - buf
        stop = min(pv["R1"], e + 0.6 * a)
        stop = max(stop, e + min_d)
        add("short", e, stop, "pivot_reject", f"Rejection below pivot {pv['P']:.2f}", (pv["S1"], pv["S2"]))
    orb = snap.get("orb")
    if orb:
        rng = orb["high"] - orb["low"]
        e = orb["high"] + buf
        add("long", e, max(orb["low"], e - 0.6 * a) if rng < 0.6 * a else e - 0.6 * a, "orb_long",
            f"Opening-range ({orb['minutes']}m) breakout above {orb['high']:.2f}")
        e = orb["low"] - buf
        add("short", e, min(orb["high"], e + 0.6 * a) if rng < 0.6 * a else e + 0.6 * a, "orb_short",
            f"Opening-range ({orb['minutes']}m) breakdown below {orb['low']:.2f}")
    return out


# ---------------------------------------------------------------- plan: primaries + ranked backups

def build_plan(setups, n_primary=3, n_backups=3, keep_order=False):
    """setups: list (any order unless keep_order). Returns (setups_by_id, slots).
    Primaries are the best setups on DIFFERENT instruments; the rest become ranked backups dealt
    round-robin, so every primary gets its own queue (best backup first). Duplicates
    (same instrument + direction) are not used as backups for each other."""
    pool = list(setups) if keep_order else sorted(setups, key=lambda s: -s["score"])
    by_id, slots, used_syms = {}, [], set()
    for i, st in enumerate(pool):
        st = dict(st)
        st["id"] = st.get("id") or f"S{i + 1}"
        by_id[st["id"]] = st
    ordered = list(by_id.values())
    for st in ordered:
        if len(slots) >= n_primary:
            break
        if st["symbol"] in used_syms:
            continue
        used_syms.add(st["symbol"])
        st["role"] = "primary"
        slots.append({"slot": len(slots) + 1, "active": st["id"], "primary": st["id"], "queue": [], "history": []})
    taken = {s["active"] for s in slots}
    rest = [st for st in ordered if st["id"] not in taken]
    k = 0
    for st in rest:
        if not slots:
            break
        for _ in range(len(slots)):
            slot = slots[k % len(slots)]
            k += 1
            act = by_id[slot["active"]]
            if len(slot["queue"]) < n_backups and not (st["symbol"] == act["symbol"] and st["direction"] == act["direction"]):
                slot["queue"].append(st["id"])
                st["role"] = f"backup {len(slot['queue'])} for slot {slot['slot']}"
                break
    for st in ordered:
        st.setdefault("role", "spare")
    return by_id, slots


# ---------------------------------------------------------------- state machine

def evaluate(st, q, now=None, first=False):
    """Advance one setup with a quote q = {last, open, high, low} where high/low are the extremes SINCE THE
    LAST CHECK (or the whole day on the first check). Returns a list of event names that happened.
    Conservative: when trigger and stop are both inside one interval, the worst case is assumed."""
    now = to_ist(now)
    s = sign(st["direction"])
    entry, stop, tg = st["entry"], st["stop"], st["targets"]
    hi, lo = float(q.get("high") or q["last"]), float(q.get("low") or q["last"])
    fav, adv = (hi, lo) if s > 0 else (lo, hi)       # favourable / adverse extremes
    hit = lambda price, level, direction: (price - level) * direction >= 0
    ev = []
    status = st["status"]
    if status == "pending":
        if first and q.get("open"):
            o = float(q["open"])
            if hit(o, st["validity"]["cancel_if_open_beyond"], s):
                st["status"] = "invalidated"; st["fail_reason"] = f"opened at {o:.2f}, past entry {entry:.2f} (gap)"
                return ["gap_past_entry"]
            if hit(o, stop, -s):
                st["status"] = "invalidated"; st["fail_reason"] = f"opened at {o:.2f}, beyond the stop {stop:.2f}"
                return ["gap_past_stop"]
        trig = hit(fav, entry, s)
        stop_hit = hit(adv, stop, -s)
        if stop_hit and not trig:
            st["status"] = "invalidated"; st["fail_reason"] = f"price hit the stop {stop:.2f} before entry"
            return ["stop_before_trigger"]
        if trig:
            st["status"] = "triggered"; st["triggered_at"] = now.isoformat(); ev.append("triggered")
            if stop_hit:
                st["status"] = "stopped"; st["fail_reason"] = "entry and stop both hit in one interval"
                ev.append("stopped")
                return ev
            status = "triggered"
        elif now.timestamp() > st["validity"]["trigger_by_epoch"]:
            st["status"] = "invalidated"; st["fail_reason"] = f"not triggered by {st['validity']['trigger_by']}"
            return ["trigger_window_expired"]
        else:
            return ev
    if status in ("triggered", "target1"):
        protect = entry if status == "target1" else stop
        if hit(adv, protect, -s):                       # worst case first when both are inside one interval
            if status == "target1":
                st["status"] = "closed_be"; ev.append("breakeven_exit")
            else:
                st["status"] = "stopped"; st["fail_reason"] = f"stop {stop:.2f} hit"; ev.append("stopped")
            return ev
        if status == "triggered" and hit(fav, tg[0], s):
            st["status"] = "target1"; ev.append("target1"); status = "target1"
        if status == "target1" and len(tg) > 1 and hit(fav, tg[-1], s):
            st["status"] = "target2"; ev.append("target2")
        elif status == "target1" and len(tg) == 1:
            st["status"] = "target2"; ev.append("target2")
    return ev


def promote(slot, setups, q_for=None, now=None):
    """Active setup failed: move to the next backup that is still pending (and, when a quote is available,
    still valid at the current price). Returns the promoted setup or None."""
    slot["history"].append(slot["active"])
    while slot["queue"]:
        cand = setups.get(slot["queue"].pop(0))
        if not cand or cand["status"] != "pending":
            if cand:
                slot["history"].append(cand["id"])
            continue
        q = q_for(cand["symbol"]) if q_for else None
        if q:
            evaluate(cand, {"last": q["last"], "high": q["last"], "low": q["last"]}, now)
            if cand["status"] in FAILED:
                slot["history"].append(cand["id"])
                continue
            if cand["status"] != "pending":     # already through its entry: do not chase
                cand["status"] = "skipped"; cand["fail_reason"] = "price already past entry when promoted"
                slot["history"].append(cand["id"])
                continue
        slot["active"] = cand["id"]
        cand["role"] = f"promoted to slot {slot['slot']}"
        return cand
    slot["active"] = None
    return None


def order_text(st):
    """Plain text for copying into Zerodha Kite by hand. Jiv never sends it anywhere."""
    side = "BUY" if st["direction"] == "long" else "SELL"
    sz = st.get("size") or {}
    lines = []
    if st.get("index"):
        lines.append(f"{st['name']} (index level setup – trade via futures/options; lot size {sz.get('lot_size', 1)}, check the current lot)")
        lines.append(f"{side} {sz.get('lots', 0)} lot(s) = {sz.get('qty', 0)} qty  |  Entry trigger (index): {st['entry']:.2f}")
    else:
        lines.append(f"{side} {st['name']}  NSE  |  Qty {sz.get('qty', 0)}  |  Product: MIS (intraday) or CNC")
        lines.append(f"Order: SL (stop-limit) trigger {st['entry']:.2f}, limit {round_tick(st['entry'] * (1 + 0.001 * sign(st['direction']))):.2f}")
    lines.append(f"Stop loss: {st['stop']:.2f}  |  Targets: " + " / ".join(f"{t:.2f}" for t in st["targets"]) +
                 f"  |  R:R {st['rr']}")
    lines.append(f"Max loss ≈ ₹{sz.get('max_loss', 0):,.0f}  |  Valid till {st['validity']['trigger_by']} IST")
    lines.append("Jiv analysis only – not financial advice. You place the order yourself.")
    return "\n".join(lines)
