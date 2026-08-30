"""Measurement (§5): P, its CI, and the rolling-window distribution of P."""

from __future__ import annotations

import random
import re
from bisect import bisect_left, bisect_right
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
    return percentile_of_sorted(value, sorted(sample))


def percentile_of_sorted(value: float, ordered: list[float]) -> float:
    """Same statistic against an already-sorted null, for the B-fold level 2."""
    if not ordered:
        raise NullRefusal("cannot locate a percentile inside an empty null distribution")
    below = bisect_left(ordered, value)
    equal = bisect_right(ordered, value) - below
    return 100.0 * (below + 0.5 * equal) / len(ordered)


def calls_overlap(calls: list) -> bool:
    """True if any two measured calls are open at the same time (§5 block rule)."""
    spans = sorted((c.entry_ts, c.exit_ts) for c in calls)
    return any(nxt[0] < cur[1] for cur, nxt in zip(spans, spans[1:]))


def require_admissible_call_resample(
    label: str, calls: list, block_length: int | None
) -> bool:
    """§5 block rule: n/a is a claim about the ledger, and it is checked."""
    overlapped = calls_overlap(calls)
    if overlapped and block_length is None:
        raise NullRefusal(
            "§5 block rule: %s carries calls that overlap in time, but the ruling signed "
            "n/a for the call-block length; an i.i.d. call resample is inadmissible here"
            % label
        )
    return overlapped


def resample_call_totals(
    calls: list, resamples: int, block_length: int | None, rng: random.Random
) -> list[float]:
    """Level 1: resample the call set, i.i.d. or moving-block, B times."""
    coins = [c.coin_result for c in sorted(calls, key=lambda c: c.entry_ts)]
    count = len(coins)
    if count == 0:
        raise NullRefusal("cannot resample an empty call set")

    totals: list[float] = []
    for _ in range(resamples):
        if block_length is None:
            picks = [coins[rng.randrange(count)] for _ in range(count)]
        else:
            length = min(block_length, count)
            picks = []
            while len(picks) < count:
                start = rng.randrange(count - length + 1)
                picks.extend(coins[start : start + length])
            picks = picks[:count]
        totals.append(sum(picks))
    return totals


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
    ci_resamples: int
    call_block_length: int | None
    calls_overlapped: bool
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
    ci_resamples: int,
    call_block_length: int | None,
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

    ordered = sorted(totals)
    p = percentile_of_sorted(realized_total, ordered)

    # §5 (A2): the CI resamples the CALLS and places each resampled realized
    # total against the same null. A null-only CI cannot see ledger thinness.
    overlapped = require_admissible_call_resample(label, ledger_calls, call_block_length)
    resampled_totals = resample_call_totals(ledger_calls, ci_resamples, call_block_length, rng)
    batch_ps = [percentile_of_sorted(total, ordered) for total in resampled_totals]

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
        ci_resamples=ci_resamples,
        call_block_length=call_block_length,
        calls_overlapped=overlapped,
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
