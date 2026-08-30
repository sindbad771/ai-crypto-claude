#!/usr/bin/env python3
"""Check candidate input files against the §2 gates without measuring anything.

    python3 harness/validate_inputs.py --ledger L.csv --candles C.csv \
        --funding F.csv --schedule S.json \
        --window-start 2025-01-01T00:00:00Z --window-end 2025-12-31T00:00:00Z

Runs exactly the loaders the real run uses, so a file that passes here will not
be rejected later for a format reason. It builds no null, walks no path and
produces no verdict — passing this says the inputs are readable, nothing more.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inputs import (  # noqa: E402
    InputRefusal,
    load_candles,
    load_funding,
    load_ledger,
    load_schedule,
    parse_ts,
)

OK, BAD = "PASS", "REFUSED"


def report(label: str, status: str, lines: list[str]) -> bool:
    print(f"[{status:>8}] {label}")
    for line in lines:
        print(f"           {line}")
    print()
    return status == OK


def check_ledger(path: str | None) -> bool:
    if path is None:
        return report("ledger", BAD, ["not supplied"])
    try:
        ledger = load_ledger(path)
    except InputRefusal as exc:
        return report("ledger", BAD, [str(exc)])

    lines = [
        f"measured calls (N_calls): {ledger.n_calls}",
        f"UNMEASURED rows: {len(ledger.unmeasured)}",
    ]
    for reason, count in sorted(ledger.unmeasured_reasons().items()):
        lines.append(f"  - {reason}: {count}")
    if ledger.n_calls:
        durations = sorted(c.duration_s / 3600 for c in ledger.calls)
        sides = [c.side for c in ledger.calls]
        lines += [
            "realized total coins: %.8f" % ledger.realized_total_coins,
            "duration hours: min=%.1f median=%.1f max=%.1f"
            % (durations[0], statistics.median(durations), durations[-1]),
            "sides: %d long / %d short" % (sides.count("long"), sides.count("short")),
            "window spanned: %d → %d (epoch s)"
            % (min(c.entry_ts for c in ledger.calls), max(c.exit_ts for c in ledger.calls)),
            "stack_fraction present on %d of %d measured rows"
            % (sum(1 for c in ledger.calls if c.stack_fraction is not None), ledger.n_calls),
        ]
        if ledger.n_calls < 5:
            lines.append("NOTE: N_calls < 5 — the §3.1 signed fallback duration rule applies")
        overlapping = sorted((c.entry_ts, c.exit_ts) for c in ledger.calls)
        if any(nxt[0] < cur[1] for cur, nxt in zip(overlapping, overlapping[1:])):
            lines.append("NOTE: calls overlap in time — §5 requires a signed call-block length")
        else:
            lines.append("calls do not overlap in time — n/a is admissible for the call-block length")
    return report("ledger", OK if ledger.n_calls else BAD, lines)


def check_candles(path: str | None, start_ts: int | None, end_ts: int | None) -> bool:
    if path is None:
        return report("candles", BAD, ["not supplied"])
    if start_ts is None or end_ts is None:
        return report("candles", BAD, ["--window-start / --window-end are required to check coverage"])
    try:
        candles = load_candles(path, start_ts, end_ts)
    except InputRefusal as exc:
        return report("candles", BAD, [str(exc)])
    lines = [
        f"rows: {len(candles.rows)}",
        f"interval: {candles.interval_s}s",
        f"span: {candles.rows[0].ts} → {candles.rows[-1].ts} (epoch s)",
        f"GAP records: {len(candles.gaps)}",
    ]
    lines += [f"  - {gap}" for gap in candles.gaps[:5]]
    if len(candles.gaps) > 5:
        lines.append(f"  - … {len(candles.gaps) - 5} more")
    return report("candles", OK, lines)


def check_funding(path: str | None, start_ts: int | None, end_ts: int | None) -> bool:
    if path is None:
        return report("funding", BAD, ["not supplied"])
    if start_ts is None or end_ts is None:
        return report("funding", BAD, ["--window-start / --window-end are required to check coverage"])
    try:
        funding = load_funding(path, start_ts, end_ts)
    except InputRefusal as exc:
        return report("funding", BAD, [str(exc)])
    rates = funding.rates
    lines = [
        f"records: {len(rates)}",
        f"span: {funding.stamps[0]} → {funding.stamps[-1]} (epoch s)",
        "rate: min=%.8f median=%.8f max=%.8f" % (min(rates), statistics.median(rates), max(rates)),
    ]
    lines += funding.notes
    return report("funding", OK, lines)


def check_schedule(path: str | None, venue: str | None, product: str | None) -> bool:
    if path is None:
        return report("schedule", BAD, ["not supplied"])
    if not venue or not product:
        return report("schedule", BAD, ["--venue and --product are required to check the identifier"])
    try:
        schedule = load_schedule(path, venue, product)
    except InputRefusal as exc:
        return report("schedule", BAD, [str(exc)])
    return report(
        "schedule",
        OK,
        [
            f"identifier: {schedule.identifier}",
            f"settlement: {schedule.settlement}",
            "fees: taker=%s maker=%s liquidation=%s"
            % (schedule.taker_fee, schedule.maker_fee, schedule.liquidation_fee),
            "null fills: entry=%s exit=%s"
            % (schedule.null_entry_fee_type, schedule.null_exit_fee_type),
            f"maintenance-margin tiers: {len(schedule.tiers)}",
        ],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger")
    parser.add_argument("--candles")
    parser.add_argument("--funding")
    parser.add_argument("--schedule")
    parser.add_argument("--window-start")
    parser.add_argument("--window-end")
    parser.add_argument("--venue")
    parser.add_argument("--product")
    args = parser.parse_args(argv)

    start_ts = parse_ts(args.window_start) if args.window_start else None
    end_ts = parse_ts(args.window_end) if args.window_end else None

    print("Input check only — no null is built, no path is walked, no verdict is produced.\n")
    results = [
        check_ledger(args.ledger),
        check_candles(args.candles, start_ts, end_ts),
        check_funding(args.funding, start_ts, end_ts),
        check_schedule(args.schedule, args.venue, args.product),
    ]
    passed = sum(results)
    print(f"{passed} of 4 artifacts readable.")
    if passed < 4:
        print("Signing is still blocked on the refused artifacts above.")
    return 0 if passed == 4 else 1


if __name__ == "__main__":
    raise SystemExit(main())
