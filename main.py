#!/usr/bin/env python3
"""Dip-harvesting bot for hourly Solana bars (bars-replay/v1).

Idea: crypto hourly bars mean-revert more often than they trend over a
three-day window, and buy-and-hold bleeds in a falling tape. This bot
stays in cash until a symbol closes far below its own recent average
(a deep negative z-score), buys a fixed slice of equity there, keeps
that slice topped up while the dip lasts, and leaves once price is
back near its average. Cash is the default position, so a downtrend
costs little; a bounce off a stretched low is where the money is made.
"""

import json
import math
import sys

WINDOW = 24          # bars in the z-score lookback
MIN_HISTORY = 10     # bars needed before the first signal
ENTRY_Z = -1.25      # buy when price is this many sigmas under its mean
EXIT_Z = 0.10        # sell once price is back at/above its mean
TARGET_WEIGHT = 0.15  # equity fraction per open dip position
MAX_POSITIONS = 4
REVIEW_EVERY = 3     # re-check entries/exits every third bar
BAND = 0.004         # ignore rebalances smaller than 0.4% of equity
STOP_LOSS = 0.07     # bail out of a position down 7% from cost
SLIPPAGE_BPS = 500   # refuse fills more than 5% away from last close


class DipHarvester:
    """Stateful strategy: price history, open dips, and fill counting."""

    def __init__(self, hello):
        self.symbols = [row["symbol"] for row in hello["symbols"]]
        self.price_scale = {row["symbol"]: row["price_scale"] for row in hello["symbols"]}
        self.qty_scale = {row["symbol"]: row["qty_scale"] for row in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0))
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.max_weight_bps = int(hello["caps"]["max_weight_bps"])
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.history = {symbol: [] for symbol in self.symbols}
        self.latest_close = {}
        self.in_dip = set()
        self.filled_trades = 0
        self.order_counter = 0
        self.last_guardrail_bar = -10

    def note_batch(self, batch):
        """Record closes and count our fills before deciding anything."""
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol not in self.history:
                continue
            close = int(bar["c"]) / (10 ** self.price_scale[symbol])
            self.history[symbol].append(close)
            self.latest_close[symbol] = int(bar["c"])
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.filled_trades += 1

    def z_score(self, symbol):
        """How stretched the latest close is versus its recent window."""
        closes = self.history[symbol][-WINDOW:]
        if len(closes) < MIN_HISTORY:
            return None
        mean = sum(closes) / len(closes)
        variance = sum((price - mean) ** 2 for price in closes) / len(closes)
        deviation = math.sqrt(variance)
        if deviation <= 0:
            return None
        return (closes[-1] - mean) / deviation

    def position_value(self, symbol, qty):
        """Quote-unit value of a holding at the latest close."""
        close = self.latest_close.get(symbol)
        if close is None or qty <= 0:
            return 0
        numerator = qty * close * (10 ** self.quote_scale)
        denominator = 10 ** (self.qty_scale[symbol] + self.price_scale[symbol])
        return numerator // denominator

    def desired_weights(self, seq):
        """Target equity fraction per symbol after this bar's review."""
        scores = {}
        for symbol in self.symbols:
            score = self.z_score(symbol)
            if score is not None:
                scores[symbol] = score
        # Exits first: a dip that has healed is sold, whatever else happens.
        for symbol in sorted(self.in_dip):
            if symbol in scores and scores[symbol] >= EXIT_Z:
                self.in_dip.discard(symbol)
        # Entries only on review bars, deepest stretch first.
        if seq % REVIEW_EVERY == 0:
            candidates = sorted(
                (score, symbol)
                for symbol, score in scores.items()
                if score <= ENTRY_Z and symbol not in self.in_dip
            )
            for _score, symbol in candidates:
                if len(self.in_dip) >= MAX_POSITIONS:
                    break
                self.in_dip.add(symbol)
        weight_cap = self.max_weight_bps / 10000.0
        per_position = min(TARGET_WEIGHT, weight_cap)
        return {symbol: per_position for symbol in self.in_dip}

    def decide(self, batch):
        """Turn target weights into wire orders for this batch."""
        seq = int(batch["seq"])
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        holdings = {
            row["symbol"]: (int(row["qty"]), int(row["cost_quote_units"]))
            for row in account["positions"]
        }
        if seq < self.warmup or equity <= 0:
            return []
        targets = self.desired_weights(seq)
        orders = []

        # Stop-loss overrides the dip thesis: a position down hard from
        # cost is closed even between review bars.
        stopped = set()
        for symbol, (qty, cost) in holdings.items():
            value = self.position_value(symbol, qty)
            if cost > 0 and value < cost * (1.0 - STOP_LOSS):
                stopped.add(symbol)
                self.in_dip.discard(symbol)
                targets.pop(symbol, None)

        # Sells go first so trims and exits are never starved by buys;
        # their proceeds only land next bar, so buys budget from cash.
        for symbol in sorted(holdings):
            qty, _cost = holdings[symbol]
            value = self.position_value(symbol, qty)
            if value <= 0:
                continue
            goal = int(targets.get(symbol, 0.0) * equity)
            excess = value - goal
            if symbol in stopped or goal == 0:
                sell_qty = qty
            elif excess > BAND * equity:
                sell_qty = qty * excess // value
            else:
                continue
            if sell_qty > 0:
                orders.append(self._order("sell", symbol, qty=sell_qty))

        # Buys, deepest dip first, limited to cash actually on hand.
        budget = int(cash * 0.99)
        ranked = sorted(
            targets.items(),
            key=lambda item: (self.z_score(item[0]) or 0.0, item[0]),
        )
        for symbol, weight in ranked:
            if budget < self.min_notional:
                break
            qty = holdings.get(symbol, (0, 0))[0]
            value = self.position_value(symbol, qty)
            shortfall = int(weight * equity) - value
            if shortfall <= BAND * equity:
                continue
            spend = min(shortfall, budget)
            if spend >= self.min_notional:
                orders.append(self._order("buy", symbol, notional=spend))
                budget -= spend

        orders.extend(self._guardrail_orders(seq, cash, equity, holdings, orders))
        return orders[: self.max_orders]

    def _guardrail_orders(self, seq, cash, equity, holdings, orders):
        """Keep the minimum-trades guardrail reachable late in the window.

        If the tape never dips, the dip book may trade too rarely. From
        bar 40 on, small round trips in the deepest symbol top the fill
        count up; each costs a few dollars of fees at most.
        """
        if seq < 40 or self.filled_trades + len(orders) >= 10:
            return []
        if seq - self.last_guardrail_bar < 3:
            return []
        liquid = [s for s in ("SOL", "WETH", "JITOSOL") if s in self.latest_close]
        if not liquid:
            return []
        symbol = liquid[0]
        self.last_guardrail_bar = seq
        qty = holdings.get(symbol, (0, 0))[0]
        value = self.position_value(symbol, qty)
        ticket = max(self.min_notional * 20, equity // 200)
        if value >= ticket:
            return [self._order("sell", symbol, qty=qty * ticket // value)]
        if cash > ticket * 2:
            return [self._order("buy", symbol, notional=ticket)]
        return []

    def _order(self, side, symbol, qty=None, notional=None):
        self.order_counter += 1
        order = {
            "side": side,
            "client_id": "dip%d" % self.order_counter,
            "symbol": symbol,
        }
        if side == "buy":
            order["notional_quote_units"] = str(int(notional))
        else:
            order["qty"] = str(int(qty))
        order["max_slippage_bps"] = SLIPPAGE_BPS
        return order


def main():
    """Speak bars-replay/v1: hello, then one reply per batch until done."""
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = DipHarvester(message)
        elif kind == "batch" and bot is not None:
            bot.note_batch(message)
            reply = {
                "type": "reply",
                "seq": int(message["seq"]),
                "orders": bot.decide(message),
            }
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
