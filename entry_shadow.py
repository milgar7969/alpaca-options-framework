"""
Entry-filter shadow (observe-only).

Tests three candidate entry filters found by mining the trade + BAR logs
(train Jun-Sep 2026, holdout Oct 1 - Nov 25 2026):

  push   : SPY moved >= PUSH_MIN dollars in the trade's direction over the
           last 5 one-minute closes (same window as momentum ROC5).
  band   : strike is between BAND_MIN and BAND_MAX dollars OTM from SPY.
  extreme: SPY is at the session extreme -- top EXTREME_PCT of the day's
           close range for calls, bottom EXTREME_PCT for puts.

Like orb_filter.check_shadow(), this NEVER blocks a trade. For every entry
the real bot takes it logs one ENTRY_SHADOW line and appends a row to
logs/entry_shadow_YYYY-MM-DD.csv, so the flags can later be joined to
logs/trades_YYYY-MM-DD.csv (same symbol, entry a few seconds later).

Safety: every call from main.py is wrapped in try/except, and this module
does no I/O beyond logging + a CSV append.
"""

import collections
import csv
import datetime
import logging
import os

import config

logger = logging.getLogger(__name__)

PUSH_MIN    = 0.43   # $ SPY move over last 5 closes, in trade direction
BAND_MIN    = 0.50   # $ strike distance OTM, lower edge
BAND_MAX    = 1.60   # $ strike distance OTM, upper edge
EXTREME_PCT = 0.07   # within top/bottom 7% of the session's close range

_RTH_OPEN  = datetime.time(9, 30)
_RTH_CLOSE = datetime.time(16, 0)


class EntryShadow:
    def __init__(self):
        self._closes = collections.deque(maxlen=6)   # last 6 closes → 5-bar change
        self._day    = None
        self._hi     = None    # session high of 1-min closes (RTH, today only)
        self._lo     = None

    # ── bar feed ──────────────────────────────────────────────────────────────
    def on_bar(self, bar):
        """Call on every SPY 1-min bar (bar has .t tz-aware and .close)."""
        t = bar.t.astimezone(config.ET)
        self._closes.append(bar.close)
        if not (_RTH_OPEN <= t.time() < _RTH_CLOSE):
            return
        if t.date() != self._day:
            self._day, self._hi, self._lo = t.date(), bar.close, bar.close
        else:
            self._hi = max(self._hi, bar.close)
            self._lo = min(self._lo, bar.close)

    def preseed(self, bars):
        """Warm up from startup seed bars; only today's RTH bars set the range."""
        for b in bars:
            self.on_bar(b)
        logger.info("ENTRY_SHADOW | preseeded %d bars | session hi/lo=%s/%s",
                    len(bars), self._hi, self._lo)

    # ── entry check ─────────────────────────────────────────────────────────
    def check_shadow(self, side: str, symbol: str, strike: float, spy: float) -> bool:
        """Log the three flags for an entry the real bot is taking. Always True."""
        sgn = 1 if side == "call" else -1

        push = None
        if len(self._closes) >= 6:
            push = sgn * (self._closes[-1] - self._closes[-6])
        dist = sgn * (strike - spy)

        range_pos = None
        if self._hi is not None and self._hi > self._lo:
            rp = (spy - self._lo) / (self._hi - self._lo)
            range_pos = rp if side == "call" else 1 - rp

        f_push    = push is not None and push >= PUSH_MIN
        f_band    = BAND_MIN <= dist <= BAND_MAX
        f_extreme = range_pos is not None and range_pos >= 1 - EXTREME_PCT
        f_combo   = f_push and f_band
        n_pass    = int(f_push) + int(f_band) + int(f_extreme)

        def fmt(x):
            return "NA" if x is None else f"{x:.3f}"

        logger.info(
            "ENTRY_SHADOW | %s side=%s | push=%s %s | dist=%.2f %s | range_pos=%s %s | "
            "push+band=%s | passes=%d/3 — trade allowed (shadow mode)",
            symbol, side,
            fmt(push), "PASS" if f_push else "FAIL",
            dist, "PASS" if f_band else "FAIL",
            fmt(range_pos), "PASS" if f_extreme else "FAIL",
            "PASS" if f_combo else "FAIL", n_pass,
        )
        self._append_csv(symbol, side, strike, spy, push, dist, range_pos,
                         f_push, f_band, f_extreme, f_combo, n_pass)
        return True   # shadow mode — never blocks

    def _append_csv(self, symbol, side, strike, spy, push, dist, range_pos,
                    f_push, f_band, f_extreme, f_combo, n_pass):
        try:
            now = datetime.datetime.now(tz=config.ET)
            path = os.path.join(config.LOG_DIR, f"entry_shadow_{now:%Y-%m-%d}.csv")
            new = not os.path.exists(path)
            with open(path, "a", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "symbol", "side", "strike", "spy", "push",
                                "dist", "range_pos", "pass_push", "pass_band",
                                "pass_extreme", "pass_push_band", "passes"])
                w.writerow([now.isoformat(), symbol, side, f"{strike:.2f}", f"{spy:.2f}",
                            "" if push is None else f"{push:.3f}", f"{dist:.3f}",
                            "" if range_pos is None else f"{range_pos:.3f}",
                            int(f_push), int(f_band), int(f_extreme), int(f_combo), n_pass])
        except OSError as e:
            logger.error("ENTRY_SHADOW csv append failed (ignored): %s", e)
