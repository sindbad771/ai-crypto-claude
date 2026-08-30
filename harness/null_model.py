"""Null construction (§3): match everything except the signal.

Durations come from the ledger, sides are coin flips, entries are drawn by
block bootstrap — never i.i.d. uniform — and every null trade pays the same
realized costs the calls paid.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from inputs import Candles, Funding, Ledger, Schedule
from path_sim import Trade, simulate_trade


class NullRefusal(Exception):
    """Raised when the null cannot be built as signed. Never defaulted around."""


@dataclass
class PathResult:
    total_coins: float
    trades: list[Trade]
    sides: list[str]
    redraws: int

    @property
    def liquidations(self) -> int:
        return sum(1 for t in self.trades if t.liquidated)

    def side_total(self, side: str) -> float:
        """Long-only / short-only diagnostic sub-total (§3.2, not verdict-bearing)."""
        return sum(t.coin_pnl for t, s in zip(self.trades, self.sides) if s == side)


@dataclass
class NullConfig:
    """Everything here traces to a signed prereg field."""

    durations_s: list[int]
    paired_durations: bool
    stack_sampler: callable
    block_length_candles: int
    leverage: float
    n_trades: int
    notes: list[str] = field(default_factory=list)


def build_duration_source(ledger: Ledger, fallback_rule: str) -> tuple[list[int], bool, list[str]]:
    """Empirical duration distribution D, or the signed fallback if N_calls < 5."""
    durations = [c.duration_s for c in ledger.calls]
    notes: list[str] = []
    if ledger.n_calls >= 5:
        return durations, False, ["§3.1 durations drawn with replacement from empirical D"]

    rule = fallback_rule.strip().lower()
    if "pair" in rule and "exact" in rule:
        notes.append(
            "§3.1 N_calls=%d < 5: signed fallback applied — each null trade takes the "
            "matching call's duration, paired" % ledger.n_calls
        )
        return durations, True, notes
    raise NullRefusal(
        "§3.1 N_calls=%d < 5 and the signed fallback rule %r is not one this harness "
        "implements ('match each call's duration exactly, paired'); no default exists"
        % (ledger.n_calls, fallback_rule)
    )


def build_stack_sampler(ledger: Ledger, rule: str, rng: random.Random):
    """Stack fraction per trade, from the signed rule only."""
    text = rule.strip()
    try:
        fixed = float(text.rstrip("%")) / (100.0 if text.endswith("%") else 1.0)
    except ValueError:
        fixed = None
    if fixed is not None:
        if not 0 < fixed <= 1:
            raise NullRefusal(f"§3.5 signed stack fraction {fixed} is outside (0, 1]")
        return (lambda: fixed), f"§3.5 fixed stack fraction {fixed} per trade"

    lowered = text.lower()
    if "match" in lowered or "sample" in lowered or "realized" in lowered:
        sizes = [c.stack_fraction for c in ledger.calls if c.stack_fraction is not None]
        if len(sizes) != ledger.n_calls:
            raise NullRefusal(
                "§3.5 signed rule matches the calls' realized sizing, but %d of %d measured "
                "rows carry no stack_fraction; absent size is not 1.0"
                % (ledger.n_calls - len(sizes), ledger.n_calls)
            )
        return (lambda: rng.choice(sizes)), (
            "§3.5 stack fraction sampled from the %d realized call sizes" % len(sizes)
        )
    raise NullRefusal(
        f"§3.5 signed stack fraction rule {rule!r} is not one this harness implements; "
        "sign a number or a rule naming the realized sizing"
    )


def _overlaps(placed: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(start < p_end and p_start < end for p_start, p_end in placed)


def draw_path(
    candles: Candles,
    funding: Funding,
    schedule: Schedule,
    config: NullConfig,
    rng: random.Random,
    first_index: int,
    last_index: int,
) -> PathResult:
    """One null path: N_calls non-overlapping trades placed by block bootstrap."""
    block = config.block_length_candles
    if last_index - first_index + 1 < block:
        raise NullRefusal(
            "§3.3 block length %d candles exceeds the window's %d candles"
            % (block, last_index - first_index + 1)
        )

    block_starts = list(range(first_index, last_index - block + 2))
    placed: list[tuple[int, int]] = []
    trades: list[Trade] = []
    sides: list[str] = []
    redraws = 0
    attempts = 0
    max_attempts = 200 * config.n_trades

    while len(trades) < config.n_trades:
        attempts += 1
        if attempts > max_attempts:
            raise NullRefusal(
                "could not place %d non-overlapping trades in the window after %d block "
                "draws; the window is too short for the ledger's durations"
                % (config.n_trades, attempts)
            )
        block_start = rng.choice(block_starts)
        cursor = block_start + rng.randrange(block)
        block_end = block_start + block

        while len(trades) < config.n_trades and cursor < block_end:
            slot = len(trades)
            duration_s = (
                config.durations_s[slot]
                if config.paired_durations
                else rng.choice(config.durations_s)
            )
            span = max(1, duration_s // candles.interval_s)
            if cursor + span > last_index:
                redraws += 1
                break
            if _overlaps(placed, cursor, cursor + span):
                redraws += 1
                break
            side = "long" if rng.random() < 0.5 else "short"
            try:
                trade = simulate_trade(
                    candles=candles,
                    funding=funding,
                    schedule=schedule,
                    entry_index=cursor,
                    duration_s=duration_s,
                    side=side,
                    stack_fraction=config.stack_sampler(),
                    leverage=config.leverage,
                )
            except IndexError:
                redraws += 1
                break
            placed.append((cursor, cursor + span))
            trades.append(trade)
            sides.append(side)
            cursor = cursor + span + 1

    return PathResult(
        total_coins=sum(t.coin_pnl for t in trades),
        trades=trades,
        sides=sides,
        redraws=redraws,
    )
