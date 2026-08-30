"""Measurement (§5): P, its CI, and the rolling-window distribution of P."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

from inputs import Candles, Funding, Ledger, Schedule
from null_model import NullConfig, NullRefusal, PathResult, draw_path

DURATION_UNITS = {"h": 3600, "d": 86400, "w": 604800}


def parse_duration(text: str) -> int:
    """'90d' / '30 d' / '168h' -> seconds. An unparseable rule is a refusal."""
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([hdw])\w*\s*", text.strip(), re.I)
    if match is None:
        raise NullRefusal(
            f"cannot read {text!r} as a duration; sign it as e.g. '90d', '12w' or '720h'"
        )
    return int(float(match.group(1)) * DURATION_UNITS[match.group(2).lower()])


def percentile_of(value: float, sample: list[float]) -> float:
    """Percentile of `value` within `sample`, ties counted at half weight."""
    if not sample:
        raise NullRefusal("cannot locate a percentile inside an empty null distribution")
    below = sum(1 for x in sample if x < value)
    equal = sum(1 for x in sample if x == value)
    return 100.0 * (below + 0.5 * equal) / len(sample)


def quantile(sample: list[float], q: float) -> float:
    ordered = sorted(sample)
    if not ordered:
        raise NullRefusal("empty sample has no quantile")
    position = q * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


@dataclass
class WindowResult:
    label: str
    start_ts: int
    end_ts: int
    n_calls: int
    realized_total_coins: float
    null_totals: list[float]
    p: float
    ci_low: float
    ci_high: float
    liquidations_per_path: list[int]
    redraws_total: int
    long_only_totals: list[float]
    short_only_totals: list[float]
    notes: list[str] = field(default_factory=list)

    @property
    def ci_width(self) -> float:
        return self.ci_high - self.ci_low

    @property
    def liquidations_total(self) -> int:
        return sum(self.liquidations_per_path)


def run_window(
    label: str,
    ledger_calls: list,
    realized_total: float,
    candles: Candles,
    funding: Funding,
    schedule: Schedule,
    config: NullConfig,
    start_ts: int,
    end_ts: int,
    n_paths: int,
    rng: random.Random,
    ci_batches: int = 200,
) -> WindowResult:
    """The full §3–§5 procedure over one window."""
    first_index = candles.index_at_or_after(start_ts)
    last_index = candles.index_at_or_after(end_ts)
    if first_index is None:
        raise NullRefusal(f"window {label} starts beyond the candle series")
    if last_index is None:
        last_index = len(candles.rows) - 1

    totals: list[float] = []
    longs: list[float] = []
    shorts: list[float] = []
    liquidations: list[int] = []
    redraws = 0

    for _ in range(n_paths):
        path: PathResult = draw_path(
            candles=candles,
            funding=funding,
            schedule=schedule,
            config=config,
            rng=rng,
            first_index=first_index,
            last_index=last_index,
        )
        totals.append(path.total_coins)
        longs.append(path.side_total("long"))
        shorts.append(path.side_total("short"))
        liquidations.append(path.liquidations)
        redraws += path.redraws

    p = percentile_of(realized_total, totals)

    batch_ps: list[float] = []
    for _ in range(ci_batches):
        batch = [totals[rng.randrange(len(totals))] for _ in range(len(totals))]
        batch_ps.append(percentile_of(realized_total, batch))

    return WindowResult(
        label=label,
        start_ts=start_ts,
        end_ts=end_ts,
        n_calls=len(ledger_calls),
        realized_total_coins=realized_total,
        null_totals=totals,
        p=p,
        ci_low=quantile(batch_ps, 0.05),
        ci_high=quantile(batch_ps, 0.95),
        liquidations_per_path=liquidations,
        redraws_total=redraws,
        long_only_totals=longs,
        short_only_totals=shorts,
    )


def rolling_windows(start_ts: int, end_ts: int, length_s: int, step_s: int):
    """Sub-window bounds. A single window is structurally inadmissible (§5)."""
    if length_s <= 0 or step_s <= 0:
        raise NullRefusal("rolling window length and step must both be positive")
    if length_s > end_ts - start_ts:
        raise NullRefusal(
            "signed rolling length %ds exceeds the signed window of %ds"
            % (length_s, end_ts - start_ts)
        )
    cursor = start_ts
    while cursor + length_s <= end_ts:
        yield cursor, cursor + length_s
        cursor += step_s


def calls_within(ledger: Ledger, start_ts: int, end_ts: int) -> list:
    return [c for c in ledger.calls if c.entry_ts >= start_ts and c.exit_ts <= end_ts]
