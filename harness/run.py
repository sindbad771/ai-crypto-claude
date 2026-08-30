#!/usr/bin/env python3
"""Entrypoint. Refuses to measure anything until the prereg is signed and committed.

    python3 harness/run.py --check                      # signing status only
    python3 harness/run.py --candles ... --funding ... --schedule ... --out ...

The gate is not advisory: with the prereg unsigned, every path below this point
is unreachable.
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inputs import InputRefusal, load_candles, load_funding, load_ledger, load_schedule, parse_ts
from measure import calls_within, parse_duration, rolling_windows, run_window
from null_model import NullConfig, NullRefusal, build_duration_source, build_stack_sampler
from prereg_gate import PreregInconsistent, PreregUnsigned, audit, load_signed
from report import ReportRefusal, build_report, write_report
from verdict import rule

def iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


DEFAULT_PREREG = Path(__file__).resolve().parents[1] / "prereg" / "PREREG-btc-x4-random-entry-vs-direction-call.md"


def execute(prereg, candles_path, funding_path, schedule_path, out_path, seed):
    """Run the signed procedure end to end. Every refusal propagates."""
    rng = random.Random(seed)

    start_ts, end_ts = parse_ts(prereg.window_start), parse_ts(prereg.window_end)
    if end_ts <= start_ts:
        raise InputRefusal("signed window ends at or before it starts")

    ledger = load_ledger(prereg.ledger_path)
    if ledger.n_calls == 0:
        raise InputRefusal(
            "every ledger row is UNMEASURED (%d rows); there is nothing to measure: %s"
            % (len(ledger.unmeasured), ledger.unmeasured_reasons())
        )

    candles = load_candles(candles_path, start_ts, end_ts)
    funding = load_funding(funding_path, start_ts, end_ts)
    schedule = load_schedule(schedule_path, prereg.venue, prereg.product)

    durations, paired, duration_notes = build_duration_source(
        ledger, prereg.fallback_duration_rule
    )
    stack_sampler, stack_note = build_stack_sampler(ledger, prereg.stack_fraction_rule, rng)
    config = NullConfig(
        durations_s=durations,
        paired_durations=paired,
        stack_sampler=stack_sampler,
        block_length_candles=prereg.block_length_candles,
        leverage=prereg.leverage,
        n_trades=ledger.n_calls,
    )

    aggregate = run_window(
        label="aggregate",
        ledger_calls=ledger.calls,
        realized_total=ledger.realized_total_coins,
        candles=candles,
        funding=funding,
        schedule=schedule,
        config=config,
        start_ts=start_ts,
        end_ts=end_ts,
        n_paths=prereg.n_paths,
        rng=rng,
        ci_resamples=prereg.ci_resamples,
        call_block_length=prereg.call_block_length,
    )

    length_s = parse_duration(prereg.rolling_length)
    step_s = parse_duration(prereg.rolling_step)
    rolling = []
    skipped: list[str] = []
    for index, (sub_start, sub_end) in enumerate(
        rolling_windows(start_ts, end_ts, length_s, step_s), start=1
    ):
        sub_calls = calls_within(ledger, sub_start, sub_end)
        # §3.1 (A1): a sub-window draws its durations from its own calls, and one
        # carrying fewer than the signed floor renders UNMEASURED rather than
        # borrowing the whole ledger's D.
        if len(sub_calls) < prereg.subwindow_call_floor:
            skipped.append(
                "sub-window %d (%s → %s): UNMEASURED, %d measured calls < floor N_min=%d"
                % (
                    index,
                    iso(sub_start),
                    iso(sub_end),
                    len(sub_calls),
                    prereg.subwindow_call_floor,
                )
            )
            continue
        sub_config = NullConfig(
            durations_s=[c.duration_s for c in sub_calls],
            paired_durations=paired,
            stack_sampler=stack_sampler,
            block_length_candles=prereg.block_length_candles,
            leverage=prereg.leverage,
            n_trades=len(sub_calls),
        )
        rolling.append(
            run_window(
                label=f"sub-window {index}",
                ledger_calls=sub_calls,
                realized_total=sum(c.coin_result for c in sub_calls),
                candles=candles,
                funding=funding,
                schedule=schedule,
                config=sub_config,
                start_ts=sub_start,
                end_ts=sub_end,
                n_paths=prereg.n_paths,
                rng=rng,
                ci_resamples=prereg.ci_resamples,
                call_block_length=prereg.call_block_length,
            )
        )
    if not rolling:
        raise NullRefusal(
            "every rolling sub-window is UNMEASURED under the §3.1 floor (%d of them); "
            "a single-window P alone is structurally inadmissible under §5"
            % len(skipped)
        )

    ruling = rule(
        p=aggregate.p,
        ci_low=aggregate.ci_low,
        ci_high=aggregate.ci_high,
        rolling_ps=[w.p for w in rolling],
        dead_cut=prereg.dead_cut,
        clears_cut=prereg.clears_cut,
        scope_statement=prereg.scope_statement,
    )

    written = write_report(
        out_path,
        build_report(
            prereg=prereg,
            ledger=ledger,
            candles=candles,
            funding=funding,
            schedule=schedule,
            aggregate=aggregate,
            rolling=rolling,
            ruling=ruling,
            notes=duration_notes
            + [
                stack_note,
                "§4 cost model: liquidation books −margin exactly; the liquidation fee is "
                "extracted from that margin, not added on top, and the entry fee is charged "
                "against margin at entry, so the threshold is "
                "(1/L)·(1 − entry_fee/margin) − mmr − liquidation_fee (amendment A3)",
                "§4 fills as signed in the schedule: entry %s, exit %s, settlement %s"
                % (
                    schedule.null_entry_fee_type,
                    schedule.null_exit_fee_type,
                    schedule.settlement,
                ),
                f"RNG seed: {seed}",
            ],
            skipped_subwindows=skipped,
        ),
    )
    return ruling, written


def cmd_check(prereg_path: Path) -> int:
    missing, values = audit(prereg_path)
    print(f"prereg: {prereg_path}")
    if not missing:
        print("STATUS: fully signed — measurement is unblocked")
        return 0
    print(f"STATUS: UNSIGNED — {len(missing)} blocking field(s); measurement refused\n")
    for item in missing:
        print(f"  [ ] {item}")
    print("\nFields already fixed by the prereg (not operator-signable):")
    for key in ("asset", "leverage", "n_paths"):
        if key in values:
            print(f"  [x] {key} = {values[key]}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prereg", type=Path, default=DEFAULT_PREREG)
    parser.add_argument("--check", action="store_true", help="report signing status and exit")
    parser.add_argument("--candles", type=Path, help="OHLC CSV: ts,open,high,low,close")
    parser.add_argument("--funding", type=Path, help="funding CSV: ts,funding_rate")
    parser.add_argument("--schedule", type=Path, help="venue+product fee/margin JSON")
    parser.add_argument("--out", type=Path, help="report path (must not already exist)")
    parser.add_argument("--seed", type=int, default=None, help="RNG seed, recorded in the report")
    args = parser.parse_args(argv)

    if args.check:
        return cmd_check(args.prereg)

    try:
        prereg = load_signed(args.prereg)
    except PreregUnsigned as exc:
        print("REFUSED — prereg not signed. Nothing was measured.\n", file=sys.stderr)
        for item in exc.missing:
            print(f"  [ ] {item}", file=sys.stderr)
        return 2
    except PreregInconsistent as exc:
        print(f"REFUSED — {exc}", file=sys.stderr)
        return 2

    for name in ("candles", "funding", "schedule", "out"):
        if getattr(args, name) is None:
            print(f"REFUSED — --{name} is required; no input has a default", file=sys.stderr)
            return 2

    seed = args.seed if args.seed is not None else random.randrange(2**31)
    try:
        ruling, written = execute(
            prereg=prereg,
            candles_path=args.candles,
            funding_path=args.funding,
            schedule_path=args.schedule,
            out_path=args.out,
            seed=seed,
        )
    except (InputRefusal, NullRefusal, ReportRefusal, PreregInconsistent) as exc:
        print(f"REFUSED — {exc}", file=sys.stderr)
        return 3

    print(f"{ruling.verdict} — {ruling.condition}")
    print(f"report written to {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
