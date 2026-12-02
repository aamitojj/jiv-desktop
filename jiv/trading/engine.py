"""Trading engine: pre-market analysis, setups ready for 9:15, ranked backups with automatic promotion,
fast intraday monitoring, closing analysis and a post-close summary with a prep list for the next day.

ANALYSIS ONLY – this module never places orders. It has no broker order API; the user places orders by hand.
"""
import asyncio, json, time, re
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from . import ist as T
from . import setups as SU
from . import ai as AI
from .data import MarketData, norm_symbol, redact

DISCLAIMER = ("Analysis only – not financial advice. Jiv never places orders – you place every order yourself. "
              "Free market data can be delayed or wrong; check prices in Kite before acting.")

SETTING_KEYS = {  # config key -> engine name
    "trade_auto": "auto", "trade_watchlist": "watchlist", "trade_capital": "capital", "trade_risk_pct": "risk_pct",
    "trade_max_leverage": "max_leverage", "trade_primaries": "primaries", "trade_backups": "backups", "trade_min_rr": "min_rr",
    "trade_trigger_window_min": "trigger_window_min", "trade_no_entry_after": "no_entry_after", "trade_square_off": "square_off",
    "trade_poll_seconds": "poll_seconds", "trade_mode": "mode", "trade_ai_provider": "ai_provider", "trade_ai_models": "ai_models",
    "trade_ai_keys": "ai_keys", "trade_ai_base_url": "ai_base_url", "trade_ai_fallback": "ai_fallback", "trade_ai_timeout": "ai_timeout",
    "trade_data_source": "data_source", "trade_use_yfinance": "use_yfinance", "trade_kite_api_key": "kite_api_key",
    "trade_kite_api_secret": "kite_api_secret", "trade_kite_access_token": "kite_access_token", "trade_kite_token_date": "kite_token_date",
    "trade_lot_sizes": "lot_sizes", "trade_extra_holidays": "extra_holidays", "trade_news": "news", "trade_notify": "notify",
}
SECRET_SETTINGS = {"trade_ai_keys", "trade_kite_api_secret", "trade_kite_access_token"}
POS_WORDS = re.compile(r"\b(rall(?:y|ies)|surges?|jumps?|gains?|record high|rebounds?|bullish|soars?|climbs?|upbeat|rises?|higher|buying)\b", re.I)
NEG_WORDS = re.compile(r"\b(falls?|slumps?|plunges?|crash(?:es)?|declines?|drops?|bearish|sell[- ]?off|tumbles?|slides?|lower|fears?|selling|weak)\b", re.I)


def completed_daily(bars, now):
    """Drop today's still-forming daily bar (before 15:30) so 'previous day' levels are right."""
    if not bars:
        return bars
    now = T.to_ist(now)
    last_day = datetime.fromtimestamp(bars[-1]["t"], T.IST).date()
    if last_day >= now.date() and now.time() < T.T_CLOSE:
        return bars[:-1]
    return bars


def sentiment(cues, headlines, nifty_gap=None):
    """(-1..1 score, label, reasons) from global cues, VIX, headline words and the NIFTY gap."""
    by = {c["symbol"]: c for c in cues}
    reasons, score = [], 0.0
    us = [by[s]["change_pct"] for s in ("^GSPC", "^IXIC", "^DJI") if s in by]
    asia = [by[s]["change_pct"] for s in ("^N225", "^HSI") if s in by]
    if us:
        u = sum(us) / len(us); score += 0.4 * max(-1, min(1, u / 1.0)); reasons.append(f"US markets {u:+.2f}% overnight")
    if asia:
        a = sum(asia) / len(asia); score += 0.25 * max(-1, min(1, a / 1.0)); reasons.append(f"Asia {a:+.2f}%")
    if "^INDIAVIX" in by:
        v = by["^INDIAVIX"]["change_pct"]
        if abs(v) >= 5:
            score -= 0.1 if v > 0 else -0.05; reasons.append(f"India VIX {v:+.1f}%")
    if "CL=F" in by and abs(by["CL=F"]["change_pct"]) >= 2:
        score -= 0.05 * (1 if by["CL=F"]["change_pct"] > 0 else -1); reasons.append(f"crude {by['CL=F']['change_pct']:+.1f}%")
    pos = sum(len(POS_WORDS.findall(h["title"])) for h in headlines)
    neg = sum(len(NEG_WORDS.findall(h["title"])) for h in headlines)
    if pos + neg:
        n = (pos - neg) / (pos + neg); score += 0.15 * n; reasons.append(f"headlines {pos} positive / {neg} negative words")
    if nifty_gap is not None:
        score += 0.2 * max(-1, min(1, nifty_gap / 0.75)); reasons.append(f"NIFTY gap {nifty_gap:+.2f}%")
    score = max(-1.0, min(1.0, score))
    label = "Bullish" if score > 0.25 else "Mildly bullish" if score > 0.08 else "Bearish" if score < -0.25 else "Mildly bearish" if score < -0.08 else "Neutral"
    return round(score, 2), label, reasons


class TradingEngine:
    def __init__(self, cfg, base_dir, data=None, clock=None, transport=None):
        self.cfg = cfg
        self.dir = Path(base_dir) / "trading"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.clock = clock or T.now_ist
        self.transport = transport
        self.data = data or MarketData(self.dir / "cache", self.settings, transport)
        self.lock = asyncio.Lock()
        self.busy = ""
        self.log = deque(maxlen=200)
        self._seen = {}
        self._last_tick = 0.0
        self._task = None
        self.state = self._load(self.clock().date().isoformat())

    # ------------------------------------------------------------ settings / persistence
    def settings(self):
        s = {name: self.cfg.get(key) for key, name in SETTING_KEYS.items()}
        s["watchlist"] = [norm_symbol(x) for x in (s.get("watchlist") or []) if norm_symbol(x)][:40]
        s["poll_seconds"] = max(3, int(s.get("poll_seconds") or 10))
        s["extra_holidays"] = s.get("extra_holidays") or []
        return s

    def secrets(self):
        s = self.settings()
        return list((s.get("ai_keys") or {}).values()) + [s.get("kite_api_secret"), s.get("kite_access_token")]

    def _path(self, day):
        return self.dir / f"day-{day}.json"

    def _blank(self, day):
        return {"date": day, "phases_done": [], "premarket": None, "setups": {}, "slots": [], "alerts": [], "closing": None,
                "post_close": None, "mode_used": None, "ai": None, "orb_added": False, "squareoff_alerted": False, "seq": 0,
                "checked": []}

    def _load(self, day):
        p = self._path(day)
        try:
            if p.exists():
                st = json.loads(p.read_text("utf-8"))
                return {**self._blank(day), **st}
        except Exception:
            pass
        return self._blank(day)

    def save(self):
        try:
            tmp = self._path(self.state["date"]).with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, indent=1), "utf-8")
            tmp.replace(self._path(self.state["date"]))
        except Exception as e:
            self.note(f"could not save trading state: {e}")

    def _roll_day(self, now):
        day = now.date().isoformat()
        if self.state["date"] != day:
            self.state = self._load(day)
            self._seen, self._last_tick = {}, 0.0

    def note(self, msg):
        self.log.append(f"{self.clock().strftime('%H:%M:%S')} {redact(msg, self.secrets())}")

    def alert(self, kind, text, level="info", setup=None):
        self.state["seq"] += 1
        a = {"id": self.state["seq"], "t": self.clock().strftime("%H:%M:%S"), "kind": kind, "level": level,
             "text": redact(text, self.secrets()), "setup": setup}
        self.state["alerts"].append(a)
        self.state["alerts"] = self.state["alerts"][-300:]
        return a

    # ------------------------------------------------------------ helpers
    async def _daily_all(self, syms, now):
        out = {}
        async def one(s):
            try:
                out[s] = completed_daily(await self.data.daily(s), now)
            except Exception as e:
                self.note(f"{s}: no daily data ({e})")
        await asyncio.gather(*(one(s) for s in syms))
        return out

    def _q(self, symbol):
        return (self._quotes or {}).get(symbol)

    _quotes = None

    async def _ai_setups(self, s, snaps, cues, headlines, sent_label, rules, now):
        n = s["primaries"] * (1 + s["backups"])
        snaps_ok = [x for x in snaps if x]
        def validate(obj):
            good, bad = AI.validate_setups(obj, snaps_ok, s, now)
            obj["_rejected"] = bad
            if not good:
                raise AI.TechnicalFailure("no AI setup passed the rules-engine checks" + (f" ({bad[0]})" if bad else ""))
            obj["_valid"] = good
            return obj
        st = dict(s, _validate=validate)
        info = {"provider": None, "attempts": [], "rejected": [], "market_view": "", "status": ""}
        try:
            obj, tag, attempts = await AI.run_chain(st, self.cfg.get, AI.SYSTEM,
                                                    AI.setups_prompt(snaps_ok, cues, headlines, sent_label, n, rules),
                                                    int(s.get("ai_timeout") or 120), self.transport, self.note)
            for x in obj["_valid"]:
                x["source"] = "ai · " + tag
            info.update(provider=tag, attempts=attempts, rejected=obj["_rejected"], market_view=str(obj.get("market_view") or "")[:1200],
                        status="ok")
            return obj["_valid"], info
        except AI.Refused as e:
            info.update(status="refused", attempts=getattr(e, "attempts", []), provider=getattr(e, "provider", None),
                        message=f"The AI declined ({str(e)[:200]}). Jiv does not retry or reroute a refusal; showing rules-engine setups.")
        except AI.TechnicalFailure as e:
            info.update(status="failed", attempts=getattr(e, "attempts", []),
                        message="AI unavailable or its output was unusable; using the rules engine. " + redact(str(e), self.secrets())[:300])
        return None, info

    # ------------------------------------------------------------ phases
    async def run_phase(self, name, force=False):
        fn = {"premarket": self.premarket, "open": self.open, "closing": self.closing, "post_close": self.post_close,
              "monitor": self.tick}.get(name)
        if not fn:
            raise ValueError(f"unknown phase {name}")
        async with self.lock:
            self._roll_day(self.clock())
            self.busy = name
            try:
                await fn(force=force) if name != "monitor" else await fn()
            finally:
                self.busy = ""
                self.save()

    async def premarket(self, force=False):
        t0 = time.time()
        s, now = self.settings(), self.clock()
        syms = s["watchlist"]
        if not syms:
            self.alert("error", "Your watchlist is empty – add symbols under Trading → Settings.", "warn"); return
        cue_task = asyncio.create_task(self.data.global_cues())
        news_task = asyncio.create_task(self.data.news() if s.get("news", True) else asyncio.sleep(0, []))
        pre_task = asyncio.create_task(self.data.nse_preopen() if T.window(now, s["extra_holidays"]) in ("pre_open", "open") else asyncio.sleep(0, {}))
        daily = await self._daily_all(syms, now)
        live = {}
        if T.window(now, s["extra_holidays"]) in ("open", "closing", "post_close"):
            live = await self.data.quotes(syms)
        cues, headlines, pre = [], [], {}
        for name, task in (("cues", cue_task), ("news", news_task), ("preopen", pre_task)):
            try:
                v = await task
                if name == "cues": cues = v or []
                elif name == "news": headlines = v or []
                else: pre = v or {}
            except Exception as e:
                self.note(f"{name} unavailable: {e}")
        nifty_gap = None
        rows, snaps = [], []
        for sym in syms:
            bars = daily.get(sym)
            if not bars:
                rows.append({"symbol": sym, "name": SU.display_name(sym), "error": "no data"}); continue
            last, src = bars[-1]["c"], "previous close"
            if sym in pre:
                last, src = pre[sym]["iep"], "NSE pre-open price"
            elif sym in live and live[sym].get("open"):
                last, src = live[sym]["open"], "today's open"
            snap = SU.snapshot(sym, bars, last)
            if not snap:
                continue
            snap["price_source"] = src
            snaps.append(snap)
            if sym == "^NSEI" and src != "previous close":
                nifty_gap = snap["gap_pct"]
            pv = snap["pivots"]
            rows.append({"symbol": sym, "name": snap["name"], "last": round(snap["last"], 2), "price_source": src,
                         "gap_pct": snap["gap_pct"] if src != "previous close" else None,
                         "gap": ("gap up" if snap["gap_pct"] > 0.3 else "gap down" if snap["gap_pct"] < -0.3 else "flat") if src != "previous close" else "known at 9:08–9:15",
                         "trend": snap["trend"], "rsi": round(snap["rsi"], 1) if snap["rsi"] is not None else None,
                         "atr": round(snap["atr"], 2), "pdh": snap["prev"]["h"], "pdl": snap["prev"]["l"], "pdc": snap["prev"]["c"],
                         "levels": {k: round(v, 2) for k, v in pv.items()}})
        score, label, reasons = sentiment(cues, headlines, nifty_gap)
        for sn in snaps:
            sn["sentiment"] = score
        rules = []
        for sn in snaps:
            rules += SU.candidates(sn, s, now)
        rules.sort(key=lambda x: -x["score"])
        mode, ai_info, chosen = s.get("mode") or "rules", None, rules
        if mode == "ai" and snaps:
            got, ai_info = await self._ai_setups(s, snaps, cues, headlines, label, rules, now)
            if got:
                extra = [r for r in rules if not any(r["symbol"] == g["symbol"] and r["direction"] == g["direction"] for g in got)]
                chosen = got + extra             # AI order first, rules fill the remaining backups
        by_id, slots = SU.build_plan(chosen, s["primaries"], s["backups"], keep_order=(mode == "ai" and ai_info and ai_info.get("status") == "ok"))
        self.state.update(setups=by_id, slots=slots, orb_added=False, squareoff_alerted=False, checked=[],
                          mode_used=("ai" if ai_info and ai_info.get("status") == "ok" else "rules"), ai=ai_info)
        self.state["premarket"] = {
            "at": now.strftime("%H:%M:%S"), "took_ms": int((time.time() - t0) * 1000), "rows": rows,
            "global_cues": cues, "headlines": headlines[:10],
            "sentiment": {"score": score, "label": label, "reasons": reasons},
            "data_note": "Yahoo/NSE free data; can be delayed. Gaps are final only after the 9:08 pre-open match.",
            "errors": dict(list(self.data.last_errors.items())[-10:]),
        }
        if "premarket" not in self.state["phases_done"]:
            self.state["phases_done"].append("premarket")
        self.alert("premarket", f"Pre-market analysis ready ({label}); {len(slots)} primary setups with backups precomputed.", "info")
        if ai_info and ai_info.get("status") in ("refused", "failed"):
            self.alert("ai", ai_info["message"], "warn")

    async def open(self, force=False):
        if "premarket" not in self.state["phases_done"] or force:
            await self.premarket(force=force)
        if "open" not in self.state["phases_done"]:
            self.state["phases_done"].append("open")
        live = [self.state["setups"][sl["active"]] for sl in self.state["slots"] if sl.get("active")]
        self.alert("open", "Market open – " + (", ".join(f"{x['name']} {x['direction']} above/below {x['entry']}" for x in live[:5]) or "no setups"),
                   "success")
        await self.tick()

    def _watch_ids(self):
        ids = []
        for sl in self.state["slots"]:
            if sl.get("active"):
                ids.append(sl["active"])
            ids += [i for i in sl["queue"] if self.state["setups"].get(i, {}).get("status") == "pending"]
        return ids

    def _extremes(self, sym, q):
        """High/low since the previous check (whole day on the first check)."""
        last = float(q["last"])
        hi = lo = last
        seen = self._seen.get(sym)
        dh, dl = q.get("day_high"), q.get("day_low")
        if dh is not None and (seen is None or dh > seen[0]):
            hi = max(hi, float(dh))
        if dl is not None and (seen is None or dl < seen[1]):
            lo = min(lo, float(dl))
        self._seen[sym] = (max(dh or last, seen[0] if seen else 0), min(dl or last, seen[1] if seen else 1e18))
        return {"last": last, "open": q.get("open"), "high": hi, "low": lo}

    MSG = {"triggered": ("Entry triggered", "success"), "target1": ("Target 1 hit – consider booking part and moving the stop to cost", "success"),
           "target2": ("Final target hit", "success"), "stopped": ("Stop loss hit", "danger"), "breakeven_exit": ("Back to cost after T1 – exit at breakeven", "warn"),
           "gap_past_entry": ("Invalidated – opened past the entry (gap)", "warn"), "gap_past_stop": ("Invalidated – opened beyond the stop", "warn"),
           "stop_before_trigger": ("Invalidated – stop level hit before entry", "warn"), "trigger_window_expired": ("Invalidated – not triggered in time", "warn")}

    async def tick(self):
        """One monitoring pass: quotes -> state machine -> alerts -> backup promotion."""
        now = self.clock()
        self._last_tick = time.time()
        ids = self._watch_ids()
        if not ids:
            return
        setups = self.state["setups"]
        syms = sorted({setups[i]["symbol"] for i in ids})
        quotes = await self.data.quotes(syms, ttl=1.0)
        self._quotes = quotes
        ext = {sym: self._extremes(sym, q) for sym, q in quotes.items() if q.get("last") is not None}
        checked = set(self.state.get("checked") or [])
        active = {sl["active"]: sl for sl in self.state["slots"] if sl.get("active")}
        for i in ids:
            st = setups[i]
            q = ext.get(st["symbol"])
            if not q:
                continue
            evs = SU.evaluate(st, q, now, first=i not in checked)
            checked.add(i)
            st["last_price"] = q["last"]
            if not evs:
                continue
            st["events"] += [{"t": now.strftime("%H:%M:%S"), "e": e} for e in evs]
            if i in active:
                for e in evs:
                    msg, lvl = self.MSG.get(e, (e, "info"))
                    self.alert(e, f"{st['name']} {st['direction'].upper()} (slot {active[i]['slot']}): {msg}. Price {q['last']:.2f}"
                               + (f" – {st.get('fail_reason')}" if st["status"] in SU.FAILED and st.get("fail_reason") else ""), lvl, i)
        self.state["checked"] = sorted(checked)
        # promotion: a failed active setup hands over to its next valid backup immediately
        for sl in self.state["slots"]:
            a = setups.get(sl.get("active") or "")
            if a and a["status"] in SU.FAILED:
                nxt = SU.promote(sl, setups, lambda sym: ext.get(sym), now)
                if nxt:
                    self.alert("promoted", f"Slot {sl['slot']}: {a['name']} failed ({a.get('fail_reason', a['status'])}). "
                               f"Backup promoted → {nxt['name']} {nxt['direction'].upper()} entry {nxt['entry']} SL {nxt['stop']} "
                               f"targets {' / '.join(str(t) for t in nxt['targets'])}.", "warn", nxt["id"])
                else:
                    self.alert("no_backup", f"Slot {sl['slot']}: {a['name']} failed and no valid backup is left.", "danger")
        await self._maybe_orb(now)
        sq = T.at_today(now, self.settings().get("square_off") or "15:10", T.T_CLOSING)
        if now >= sq and not self.state["squareoff_alerted"]:
            open_pos = [setups[sl["active"]]["name"] for sl in self.state["slots"] if sl.get("active") and setups[sl["active"]]["status"] in ("triggered", "target1")]
            if open_pos:
                self.alert("square_off", "Square-off time: close intraday (MIS) positions in " + ", ".join(open_pos) + " – Zerodha auto-squares MIS around 15:20.", "warn")
            self.state["squareoff_alerted"] = True

    async def _maybe_orb(self, now):
        """After 9:30 add opening-range-breakout setups as extra backups (once a day)."""
        if self.state["orb_added"] or now.time() < datetime.strptime("09:31", "%H:%M").time() or now.time() >= T.T_CLOSING:
            return
        self.state["orb_added"] = True
        s = self.settings()
        try:
            daily = await self._daily_all(s["watchlist"], now)
            new = []
            for sym in s["watchlist"]:
                try:
                    intra = await self.data.intraday(sym, "5m")
                except Exception:
                    continue
                q = (self._quotes or {}).get(sym)
                snap = SU.snapshot(sym, daily.get(sym), q["last"] if q else (intra[-1]["c"] if intra else None), intra)
                if not snap or not snap.get("orb"):
                    continue
                for c in SU.candidates(snap, s, now):
                    if c["kind"].startswith("orb") and not any(x["symbol"] == c["symbol"] and x["kind"] == c["kind"] for x in self.state["setups"].values()):
                        new.append(c)
            new.sort(key=lambda x: -x["score"])
            added = 0
            for c in new:
                slots = [sl for sl in self.state["slots"] if len(sl["queue"]) < s["backups"] + 2]
                if not slots:
                    break
                sl = min(slots, key=lambda x: len([i for i in x["queue"] if self.state["setups"][i]["status"] == "pending"]))
                c["id"] = f"O{len(self.state['setups']) + 1}"
                c["role"] = f"ORB backup for slot {sl['slot']}"
                self.state["setups"][c["id"]] = c
                sl["queue"].append(c["id"])
                added += 1
                if sl.get("active") is None:            # slot had run out: revive it
                    sl["queue"].remove(c["id"]); sl["active"] = c["id"]
            if added:
                self.alert("orb", f"Opening range set: {added} ORB setup(s) added as backups.", "info")
        except Exception as e:
            self.note(f"ORB scan failed: {e}")

    def _outcome_r(self, st):
        s = SU.sign(st["direction"])
        risk = abs(st["entry"] - st["stop"]) or 1
        last = st.get("last_price")
        return {"stopped": -1.0, "target2": round((st["rr"] + st["rr_final"]) / 2, 2), "closed_be": round(st["rr"] / 2, 2),
                "target1": round(st["rr"] / 2 + (((last or st["entry"]) - st["entry"]) * s / risk) / 2, 2),
                "triggered": round(((last or st["entry"]) - st["entry"]) * s / risk, 2)}.get(st["status"])

    def results(self):
        out = []
        for sl in self.state["slots"]:
            for i in sl["history"] + ([sl["active"]] if sl.get("active") else []):
                st = self.state["setups"].get(i)
                if not st:
                    continue
                r = self._outcome_r(st)
                out.append({"slot": sl["slot"], "id": i, "name": st["name"], "direction": st["direction"], "status": st["status"],
                            "r": r, "rupees": round(r * st["size"].get("max_loss", 0), 0) if r is not None else None,
                            "reason": st.get("fail_reason", "")})
        return out

    async def _day_review(self, now, s):
        syms = s["watchlist"]
        quotes = await self.data.quotes(syms, ttl=5)
        daily = await self._daily_all(syms, now)
        rows = []
        for sym in syms:
            q = quotes.get(sym)
            if not q or q.get("last") is None:
                continue
            try:
                intra = await self.data.intraday(sym, "5m", ttl=60)
            except Exception:
                intra = []
            from .indicators import vwap
            vw = vwap(intra) if intra else None
            hi, lo, last = q.get("day_high") or q["last"], q.get("day_low") or q["last"], q["last"]
            prev = (daily.get(sym) or [{}])[-1].get("c") if now.time() < T.T_CLOSE else None
            prev = prev or q.get("prev_close")
            pos = (last - lo) / (hi - lo) * 100 if hi and lo and hi > lo else 50
            rows.append({"symbol": sym, "name": SU.display_name(sym), "last": round(last, 2),
                         "change_pct": round((last - prev) / prev * 100, 2) if prev else None,
                         "vs_vwap": (None if vw is None else ("above" if last > vw else "below")), "vwap": round(vw, 2) if vw else None,
                         "range_pos": round(pos), "day_high": hi, "day_low": lo,
                         "note": "closing near the high – strength" if pos >= 80 else "closing near the low – weakness" if pos <= 20 else "mid-range"})
        return rows

    async def _ai_review(self, kind, payload, s):
        if (s.get("mode") or "rules") != "ai":
            return None
        try:
            obj, tag, attempts = await AI.run_chain(s, self.cfg.get, AI.SYSTEM, AI.review_prompt(kind, payload),
                                                    int(s.get("ai_timeout") or 120), self.transport, self.note)
            return {"provider": tag, "summary": str(obj.get("summary") or "")[:1500],
                    "next_day": [str(x)[:200] for x in (obj.get("next_day") or [])][:10] if isinstance(obj.get("next_day"), list) else []}
        except AI.Refused as e:
            return {"status": "refused", "message": f"The AI declined; not retried. ({str(e)[:160]})"}
        except AI.TechnicalFailure as e:
            return {"status": "failed", "message": "AI review unavailable: " + redact(str(e), self.secrets())[:200]}

    async def closing(self, force=False):
        s, now = self.settings(), self.clock()
        rows = await self._day_review(now, s)
        res = self.results()
        tot = sum(r["r"] for r in res if r["r"] is not None)
        self.state["closing"] = {"at": now.strftime("%H:%M:%S"), "rows": rows, "results": res, "total_r": round(tot, 2),
                                 "ai": await self._ai_review("closing", {"rows": rows, "results": res}, s)}
        if "closing" not in self.state["phases_done"]:
            self.state["phases_done"].append("closing")
        self.alert("closing", f"Closing analysis ready: {len(rows)} instruments, setups so far {tot:+.2f}R (hypothetical).", "info")

    async def post_close(self, force=False):
        s, now = self.settings(), self.clock()
        session_over = now.time() >= T.T_CLOSE or not T.is_trading_day(now, s["extra_holidays"])
        for sl in self.state["slots"]:
            st = self.state["setups"].get(sl.get("active") or "")
            if session_over and st and st["status"] == "pending":       # a manual run mid-day must not expire live setups
                st["status"] = "expired"; st["fail_reason"] = "day ended before the entry triggered"
        res = self.results()
        tot_r = sum(r["r"] for r in res if r["r"] is not None)
        tot_rs = sum(r["rupees"] for r in res if r["rupees"] is not None)
        rows = (self.state.get("closing") or {}).get("rows") or await self._day_review(now, s)
        # next-day prep: today's session is complete now -> fresh levels and candidate setups for tomorrow
        if session_over:
            nxt = T.next_trading_day(now, s["extra_holidays"])
            tomorrow = datetime.combine(nxt, T.T_PREOPEN, T.IST)
        else:                                  # before the close: completed sessions only, prep for the next session to start
            nxt = now.date() if now.time() < T.T_OPEN else T.next_trading_day(now, s["extra_holidays"])
            tomorrow = now
        daily = await self._daily_all(s["watchlist"], tomorrow)
        prep, cands = [], []
        for sym in s["watchlist"]:
            bars = daily.get(sym)
            snap = SU.snapshot(sym, bars) if bars else None
            if not snap:
                continue
            pv = snap["pivots"]
            bias = {"up": "long bias above pivot", "down": "short bias below pivot"}.get(snap["trend"], "range – trade the breaks only")
            prep.append({"name": snap["name"], "bias": bias, "pdh": snap["prev"]["h"], "pdl": snap["prev"]["l"], "pdc": snap["prev"]["c"],
                         "pivot": round(pv["P"], 2), "r1": round(pv["R1"], 2), "s1": round(pv["S1"], 2), "atr": round(snap["atr"], 2),
                         "watch": f"Above {snap['prev']['h']:.2f} → strength; below {snap['prev']['l']:.2f} → weakness"})
            cands += SU.candidates(snap, s, tomorrow)
        cands.sort(key=lambda x: -x["score"])
        checklist = ["Check global cues and GIFT Nifty before 9:00", "Jiv runs the pre-market scan at 9:00 and freezes setups by 9:15",
                     "Keep risk per trade at %.1f%% (₹%s)" % (float(s.get("risk_pct") or 1), f"{float(s.get('capital') or 0) * float(s.get('risk_pct') or 1) / 100:,.0f}"),
                     "No new entries after %s; square off MIS by %s" % (s.get("no_entry_after") or "14:45", s.get("square_off") or "15:10")]
        self.state["post_close"] = {"at": now.strftime("%H:%M:%S"), "results": res, "total_r": round(tot_r, 2), "total_rupees": round(tot_rs),
                                    "rows": rows, "next_day": nxt.isoformat(), "prep": prep, "checklist": checklist,
                                    "candidates": [{k: c[k] for k in ("name", "direction", "entry", "stop", "targets", "rr", "reason", "score")} for c in cands[:8]],
                                    "basis": "Hypothetical: every active setup taken as planned, half booked at T1 and the rest at the final target or stop.",
                                    "ai": await self._ai_review("post-close", {"results": res, "prep": prep}, s)}
        if "post_close" not in self.state["phases_done"]:
            self.state["phases_done"].append("post_close")
        self.alert("post_close", f"Post-close summary ready: {tot_r:+.2f}R (≈₹{tot_rs:,.0f}, hypothetical). Prep list for {nxt.strftime('%a %d %b')} is in Reports.", "info")

    # ------------------------------------------------------------ scheduler
    async def step(self):
        now = self.clock()
        self._roll_day(now)
        s = self.settings()
        if s.get("auto"):
            for ph in T.due_phases(now, self.state["phases_done"], s["extra_holidays"]):
                try:
                    await self.run_phase(ph)
                except Exception as e:
                    self.note(f"{ph} failed: {e}")
                    self.alert("error", f"{ph} failed: {e}", "danger")
                    self.state["phases_done"].append(ph)      # do not hammer a failing source every second
        if ("open" in self.state["phases_done"] and T.monitoring_window(now, s["extra_holidays"])
                and time.time() - self._last_tick >= s["poll_seconds"] and not self.lock.locked()):
            try:
                await self.run_phase("monitor")
            except Exception as e:
                self.note(f"monitor failed: {e}")

    async def loop(self):
        while True:
            try:
                await self.step()
            except Exception as e:
                self.note(f"scheduler: {e}")
            await asyncio.sleep(1.0)

    def start(self):
        if not self._task:
            self._task = asyncio.create_task(self.loop())

    # ------------------------------------------------------------ public view
    def public_state(self, since=0):
        s = self.settings()
        now = self.clock()
        setups = self.state["setups"]
        slots = []
        for sl in self.state["slots"]:
            slots.append({**sl, "active_setup": setups.get(sl.get("active") or ""),
                          "backups": [setups[i] for i in sl["queue"] if i in setups],
                          "past": [setups[i] for i in sl["history"] if i in setups]})
        for st in setups.values():
            st["order_text"] = SU.order_text(st)
        keys = s.get("ai_keys") or {}
        return {
            "session": T.session(now, s["extra_holidays"]), "disclaimer": DISCLAIMER, "busy": self.busy,
            "settings": {**{k: v for k, v in s.items() if k not in ("ai_keys", "kite_api_secret", "kite_access_token")},
                         "ai_keys_set": {k: bool(v) for k, v in keys.items()},
                         "kite_secret_set": bool(s.get("kite_api_secret")), "kite_token_set": bool(s.get("kite_access_token"))},
            "providers": {k: {kk: vv for kk, vv in v.items()} for k, v in AI.PROVIDERS.items()},
            "date": self.state["date"], "phases_done": self.state["phases_done"], "mode_used": self.state["mode_used"],
            "ai": self.state["ai"], "slots": slots, "premarket": self.state["premarket"], "closing": self.state["closing"],
            "post_close": self.state["post_close"], "alerts": [a for a in self.state["alerts"] if a["id"] > since][-100:],
            "alert_seq": self.state["seq"], "log": list(self.log)[-30:],
            "data_sources": {"history": self.data.source_used.get("history", "Yahoo Finance / yfinance"),
                             "quotes": "Zerodha Kite (read-only)" if self.data.kite() else "Yahoo Finance (free, may be delayed)"},
        }
