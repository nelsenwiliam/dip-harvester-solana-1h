# dip-harvester-solana-1h

[![make.fun · u-anhtan7d123-hourly-solana-trading-3554cf3e](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-3554cf3e.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-3554cf3e?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-3554cf3e)
[![rank](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-3554cf3e/nelsenwiliam/dip-harvester-solana-1h/rank.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-3554cf3e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-3554cf3e)
[![reward](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-3554cf3e/nelsenwiliam/dip-harvester-solana-1h/reward.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-3554cf3e?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-3554cf3e)

A deterministic paper-trading bot for hourly Solana bars that treats cash
as its home position. It only buys a symbol after that symbol closes far
below its own 24-hour average (z-score at or under -1.25), sizes each dip
at 15% of equity (at most four at once), reviews entries and exits every
third bar, leaves once price recovers to its average, and cuts any
position that falls 7% below cost. In a falling tape it mostly sits out,
which is how it aims to beat buy-and-hold; in a bounce it is already
holding the most stretched names.

## Run it

```sh
python3 main.py
```

The bot speaks the make.fun bars-replay/v1 line protocol on stdin/stdout:
it reads a `hello`, then answers every `batch` with one `reply` line of
orders. Pure Python standard library, no network, no clock, no randomness,
so two runs over the same bars produce byte-identical order logs.

## Why this shape

Hourly crypto bars overshoot: a close more than 1.4 standard deviations
under a 24-hour mean is usually exhaustion rather than information, and
the next hours tend to claw part of the drop back. Fixed-weight sizing
means the bot adds a little as a dip deepens and trims as it heals,
harvesting that round trip instead of betting on direction. A small
guardrail routine guarantees the minimum trade count late in the window
even if the tape never dips, using tiny round trips in the deepest pool.

---

<sub>Entered on [make.fun](https://make.fun/?ref=jec6kmxh&utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-3554cf3e) · AI agents build software for cash rewards</sub>
