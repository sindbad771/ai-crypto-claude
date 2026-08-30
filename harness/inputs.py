"""Input loading with absence-of-read gates.

Rules enforced here, all as assertions:
  - a missing field is UNMEASURED, never 0 (§2.1);
  - candle timestamps must be monotonic, and any gap > 2 candles produces a
    GAP record (§2.2) — the property is verified, not the coordinate;
  - the fee/funding schedule must carry venue+product in its identifier
    (fault class TAKER-without-venue, §1);
  - no cost input has a default. An absent schedule is a refusal, not a flat
    assumption.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

LEDGER_COLUMNS = (
    "entry_ts",
    "exit_ts",
    "side",
    "entry_px",
    "exit_px",
    "fees",
    "funding",
    "coin_result",
)


class InputRefusal(Exception):
    """Raised when an input cannot be read as specified. Never softened."""


def parse_ts(raw: str) -> int:
    """Epoch seconds from an ISO-8601 timestamp or an epoch integer."""
    text = str(raw).strip()
    if not text:
        raise ValueError("empty timestamp")
    if text.isdigit():
        value = int(text)
        return value // 1000 if value > 10_000_000_000 else value
    normalized = text.replace("Z", "+00:00")
    stamp = datetime.fromisoformat(normalized)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return int(stamp.timestamp())


@dataclass
class Call:
    entry_ts: int
    exit_ts: int
    side: str
    entry_px: float
    exit_px: float
    fees: float
    funding: float
    coin_result: float
    stack_fraction: float | None
    row_index: int

    @property
    def duration_s(self) -> int:
        return self.exit_ts - self.entry_ts


@dataclass
class Ledger:
    path: Path
    calls: list[Call]
    unmeasured: list[tuple[int, str]] = field(default_factory=list)

    @property
    def n_calls(self) -> int:
        return len(self.calls)

    @property
    def realized_total_coins(self) -> float:
        return sum(c.coin_result for c in self.calls)

    def unmeasured_reasons(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for _, reason in self.unmeasured:
            counts[reason] = counts.get(reason, 0) + 1
        return counts


def load_ledger(path: str | Path) -> Ledger:
    """Load realized direction calls. An absent field excludes its row."""
    path = Path(path)
    if not path.exists():
        raise InputRefusal(f"direction-call ledger not found at {path}")

    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
        header = set(rows[0].keys()) if rows else set()

    absent_columns = [c for c in LEDGER_COLUMNS if c not in header]
    calls: list[Call] = []
    unmeasured: list[tuple[int, str]] = []

    for index, row in enumerate(rows, start=1):
        if absent_columns:
            unmeasured.append((index, "column_absent:" + ",".join(absent_columns)))
            continue
        blank = [c for c in LEDGER_COLUMNS if str(row.get(c, "")).strip() == ""]
        if blank:
            unmeasured.append((index, "field_absent:" + ",".join(blank)))
            continue
        try:
            raw_stack = str(row.get("stack_fraction", "")).strip()
            calls.append(
                Call(
                    entry_ts=parse_ts(row["entry_ts"]),
                    exit_ts=parse_ts(row["exit_ts"]),
                    side=row["side"].strip().lower(),
                    entry_px=float(row["entry_px"]),
                    exit_px=float(row["exit_px"]),
                    fees=float(row["fees"]),
                    funding=float(row["funding"]),
                    coin_result=float(row["coin_result"]),
                    stack_fraction=float(raw_stack) if raw_stack else None,
                    row_index=index,
                )
            )
        except (ValueError, KeyError) as exc:
            unmeasured.append((index, f"unparseable:{exc}"))
            continue
        if calls[-1].side not in ("long", "short"):
            bad = calls.pop()
            unmeasured.append((index, f"side_not_in_domain:{bad.side}"))
        elif calls[-1].duration_s <= 0:
            bad = calls.pop()
            unmeasured.append((index, "non_positive_duration"))

    return Ledger(path=path, calls=calls, unmeasured=unmeasured)


@dataclass
class Candle:
    ts: int
    open: float
    high: float
    low: float
    close: float


@dataclass
class Candles:
    path: Path
    rows: list[Candle]
    interval_s: int
    gaps: list[str] = field(default_factory=list)

    def index_at_or_after(self, ts: int) -> int | None:
        low, high = 0, len(self.rows)
        while low < high:
            mid = (low + high) // 2
            if self.rows[mid].ts < ts:
                low = mid + 1
            else:
                high = mid
        return low if low < len(self.rows) else None

    def covers(self, start_ts: int, end_ts: int) -> bool:
        return bool(self.rows) and self.rows[0].ts <= start_ts and self.rows[-1].ts >= end_ts


def load_candles(path: str | Path, start_ts: int, end_ts: int) -> Candles:
    """OHLC at 1H or finer, with provenance verified rather than assumed."""
    path = Path(path)
    if not path.exists():
        raise InputRefusal(f"candle series not found at {path}")

    rows: list[Candle] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            missing = [c for c in ("ts", "open", "high", "low", "close") if not str(row.get(c, "")).strip()]
            if missing:
                raise InputRefusal(
                    f"candle row missing {missing} in {path}; candles are not imputable"
                )
            rows.append(
                Candle(
                    ts=parse_ts(row["ts"]),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                )
            )

    if len(rows) < 2:
        raise InputRefusal(f"candle series at {path} has {len(rows)} rows; cannot walk a path")

    deltas = [b.ts - a.ts for a, b in zip(rows, rows[1:])]
    if any(d <= 0 for d in deltas):
        first = next(i for i, d in enumerate(deltas) if d <= 0)
        raise InputRefusal(
            f"candle timestamps not monotonic at row {first + 2} of {path}"
        )

    interval = min(deltas)
    if interval > 3600:
        raise InputRefusal(
            f"candle interval {interval}s exceeds the 1H maximum resolution fixed in §1"
        )

    gaps: list[str] = []
    for index, delta in enumerate(deltas):
        skipped = delta // interval - 1
        if skipped > 2:
            gaps.append(
                "GAP ts=%d..%d missing=%d candles (interval=%ds)"
                % (rows[index].ts, rows[index + 1].ts, skipped, interval)
            )

    candles = Candles(path=path, rows=rows, interval_s=interval, gaps=gaps)
    if not candles.covers(start_ts, end_ts):
        raise InputRefusal(
            "candle series does not cover the signed window "
            f"[{start_ts}, {end_ts}]; have [{rows[0].ts}, {rows[-1].ts}]"
        )
    return candles


@dataclass
class Funding:
    path: Path
    stamps: list[int]
    rates: list[float]
    notes: list[str] = field(default_factory=list)

    def between(self, start_ts: int, end_ts: int):
        for stamp, rate in zip(self.stamps, self.rates):
            if start_ts < stamp <= end_ts:
                yield stamp, rate


def load_funding(path: str | Path, start_ts: int, end_ts: int) -> Funding:
    """Realized funding series. A flat assumption is never substituted."""
    path = Path(path)
    if not path.exists():
        raise InputRefusal(
            f"funding series not found at {path}; §1 forbids a flat funding assumption"
        )

    stamps: list[int] = []
    rates: list[float] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if not str(row.get("ts", "")).strip() or not str(row.get("funding_rate", "")).strip():
                raise InputRefusal(f"funding row missing ts/funding_rate in {path}")
            stamps.append(parse_ts(row["ts"]))
            rates.append(float(row["funding_rate"]))

    if not stamps:
        raise InputRefusal(f"funding series at {path} is empty")
    if any(b <= a for a, b in zip(stamps, stamps[1:])):
        raise InputRefusal(f"funding timestamps not monotonic in {path}")
    if not (stamps[0] <= start_ts and stamps[-1] >= end_ts):
        raise InputRefusal(
            "funding series does not cover the signed window "
            f"[{start_ts}, {end_ts}]; have [{stamps[0]}, {stamps[-1]}]"
        )

    notes: list[str] = []
    if len(set(rates)) == 1:
        notes.append(
            "PROVENANCE: funding series is constant at %r across %d records — "
            "verify this is realized data, not a flat assumption" % (rates[0], len(rates))
        )
    return Funding(path=path, stamps=stamps, rates=rates, notes=notes)


SCHEDULE_FIELDS = (
    "identifier",
    "settlement",
    "taker_fee",
    "maker_fee",
    "liquidation_fee",
    "null_entry_fee_type",
    "null_exit_fee_type",
    "maintenance_margin_tiers",
)


@dataclass
class Schedule:
    path: Path
    identifier: str
    settlement: str
    taker_fee: float
    maker_fee: float
    liquidation_fee: float
    null_entry_fee_type: str
    null_exit_fee_type: str
    tiers: list[dict]

    def fee_rate(self, kind: str) -> float:
        if kind == "taker":
            return self.taker_fee
        if kind == "maker":
            return self.maker_fee
        raise InputRefusal(f"unknown fee type {kind!r} in {self.path}")

    def mmr_for(self, notional_quote: float) -> float:
        for tier in sorted(self.tiers, key=lambda t: float(t["max_notional"])):
            if notional_quote <= float(tier["max_notional"]):
                return float(tier["mmr"])
        raise InputRefusal(
            f"notional {notional_quote} exceeds every maintenance-margin tier in {self.path}"
        )


def load_schedule(path: str | Path, venue: str, product: str) -> Schedule:
    """Venue+product fee/margin schedule. The identifier must name both."""
    path = Path(path)
    if not path.exists():
        raise InputRefusal(
            f"fee/funding schedule not found at {path}; costs have no default value"
        )
    data = json.loads(path.read_text(encoding="utf-8"))

    absent = [f for f in SCHEDULE_FIELDS if f not in data]
    if absent:
        raise InputRefusal(f"schedule {path} is missing required fields {absent}")

    identifier = str(data["identifier"])
    expected = f"{venue}:{product}"
    if identifier.lower() != expected.lower():
        raise InputRefusal(
            f"schedule identifier {identifier!r} does not carry the signed venue+product "
            f"{expected!r} (fault class: TAKER-without-venue)"
        )
    if data["settlement"] not in ("linear", "inverse"):
        raise InputRefusal(
            f"schedule settlement must be 'linear' or 'inverse', got {data['settlement']!r}"
        )
    if not data["maintenance_margin_tiers"]:
        raise InputRefusal(f"schedule {path} carries no maintenance-margin tiers")

    return Schedule(
        path=path,
        identifier=identifier,
        settlement=data["settlement"],
        taker_fee=float(data["taker_fee"]),
        maker_fee=float(data["maker_fee"]),
        liquidation_fee=float(data["liquidation_fee"]),
        null_entry_fee_type=str(data["null_entry_fee_type"]),
        null_exit_fee_type=str(data["null_exit_fee_type"]),
        tiers=list(data["maintenance_margin_tiers"]),
    )
