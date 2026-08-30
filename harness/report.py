"""Output contract (§7).

Sections appear in the frozen order. Every artifact the report asserts is
verified to exist at the moment its field is written (briefing-surface fault
class), the liquidation counts produced by §4 are consumed here rather than
left dangling (no dead producer), and an existing report is never overwritten
— results are non-revisable once they exist.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timezone
from pathlib import Path

from measure import WindowResult
from verdict import Ruling


class ReportRefusal(Exception):
    """Raised when the report cannot be written truthfully."""


def _ts(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _verify(label: str, path: Path | str) -> str:
    """Validation at the point the field is read, not at the top of the run."""
    resolved = Path(path)
    if not resolved.exists():
        raise ReportRefusal(
            f"report asserts {label} at {resolved}, which does not exist at write time"
        )
    return str(resolved)


def _summarize(sample: list[float]) -> str:
    if not sample:
        return "n=0"
    ordered = sorted(sample)
    return (
        "n=%d  min=%.6f  p05=%.6f  median=%.6f  mean=%.6f  p95=%.6f  max=%.6f"
        % (
            len(ordered),
            ordered[0],
            ordered[int(0.05 * (len(ordered) - 1))],
            statistics.median(ordered),
            statistics.fmean(ordered),
            ordered[int(0.95 * (len(ordered) - 1))],
            ordered[-1],
        )
    )


def build_report(
    prereg,
    ledger,
    candles,
    funding,
    schedule,
    aggregate: WindowResult,
    rolling: list[WindowResult],
    ruling: Ruling,
    notes: list[str],
    skipped_subwindows: list[str],
) -> str:
    lines: list[str] = []
    add = lines.append

    add("# RESULT — RANDOM-ENTRY NULL vs DIRECTION CALL")
    add("")
    add("## 1. Header")
    add("")
    add(f"- Prereg: {_verify('the prereg', prereg.path)}")
    add(f"- Prereg commit: {prereg.commit}")
    add(f"- Prereg signature: {prereg.signature_line}")
    add(f"- Asset: {prereg.asset}")
    add(f"- Venue: {prereg.venue}")
    add(f"- Product: {prereg.product}")
    add(f"- Identifier: {prereg.identifier}")
    add("- Side: BOTH (null draws long/short at p=0.5)")
    add(f"- Leverage: ×{prereg.leverage:g} notional")
    add("- Denomination: coins vs inception baseline (NOT USD)")
    add(f"- Candle resolution: {candles.interval_s}s from {_verify('the candle series', candles.path)}")
    add(f"- Window: {prereg.window_start} → {prereg.window_end}")
    add(f"- Fee schedule: {_verify('the fee schedule', schedule.path)} (identifier {schedule.identifier}, settlement {schedule.settlement})")
    add(f"- Funding series: {_verify('the funding series', funding.path)} ({len(funding.stamps)} realized records)")
    add(f"- Direction-call ledger: {_verify('the ledger', ledger.path)}")
    add(f"- N_calls (measured): {ledger.n_calls}")
    add(f"- N_paths per window: {len(aggregate.null_totals)}")
    add("")

    add("## 2. UNMEASURED ledger rows")
    add("")
    add(f"- UNMEASURED rows: {len(ledger.unmeasured)} (excluded, never imputed to 0)")
    reasons = ledger.unmeasured_reasons()
    if reasons:
        for reason, count in sorted(reasons.items()):
            add(f"  - {reason}: {count}")
    else:
        add("  - none")
    add("")

    add("## 3. Null distribution")
    add("")
    add(f"- Aggregate window {_ts(aggregate.start_ts)} → {_ts(aggregate.end_ts)}")
    add(f"  - null total coins: {_summarize(aggregate.null_totals)}")
    add(f"  - realized call total coins: {aggregate.realized_total_coins:.6f}")
    liq = aggregate.liquidations_per_path
    add(
        "  - liquidations: total=%d  mean/path=%.3f  max/path=%d  paths with ≥1=%d"
        % (sum(liq), statistics.fmean(liq) if liq else 0.0, max(liq) if liq else 0, sum(1 for x in liq if x))
    )
    add("  - liquidated trades are booked in the totals above; none dropped, none resampled")
    add("")
    if rolling:
        add(f"- Rolling sub-windows: {len(rolling)} of length {prereg.rolling_length}, step {prereg.rolling_step}")
        for window in rolling:
            rliq = window.liquidations_per_path
            add(
                "  - %s  %s → %s  N_calls=%d  P=%.1f  CI90=[%.1f, %.1f]  liq_total=%d"
                % (
                    window.label,
                    _ts(window.start_ts),
                    _ts(window.end_ts),
                    window.n_calls,
                    window.p,
                    window.ci_low,
                    window.ci_high,
                    sum(rliq),
                )
            )
    else:
        add("- Rolling sub-windows: none produced")
    add(f"- UNMEASURED sub-windows: {len(skipped_subwindows)} (excluded from the rolling P distribution)")
    for skipped in skipped_subwindows:
        add(f"  - {skipped}")
    if not skipped_subwindows:
        add("  - none")
    add("")

    add("## 4. P with CI, and side diagnostics")
    add("")
    add(f"- P (aggregate) = {aggregate.p:.1f}")
    add(f"- 90% CI of P = [{aggregate.ci_low:.1f}, {aggregate.ci_high:.1f}] (width {aggregate.ci_width:.1f} pts)")
    add(
        "  - two-level bootstrap: B=%d call-set resamples, %s; calls overlap in time: %s"
        % (
            aggregate.ci_resamples,
            (
                "moving-block over calls (L=%d)" % aggregate.call_block_length
                if aggregate.call_block_length is not None
                else "i.i.d. call resample"
            ),
            "yes" if aggregate.calls_overlapped else "no",
        )
    )
    if rolling:
        rolling_ps = [w.p for w in rolling]
        add(
            "- Rolling P: n=%d  min=%.1f  median=%.1f  max=%.1f"
            % (len(rolling_ps), min(rolling_ps), statistics.median(rolling_ps), max(rolling_ps))
        )
    add(f"- Long-only null sub-distribution (diagnostic, not verdict-bearing): {_summarize(aggregate.long_only_totals)}")
    add(f"- Short-only null sub-distribution (diagnostic, not verdict-bearing): {_summarize(aggregate.short_only_totals)}")
    add("")

    add("## 5. Verdict")
    add("")
    add(f"- Cut lines as signed: DEAD ≤ {prereg.dead_cut:g}, CLEARS ≥ {prereg.clears_cut:g}")
    add(f"- Triggered condition: {ruling.condition}")
    add(f"- VERDICT: {ruling.text}")
    add("")

    add("## 6. Scope statement (§0, verbatim)")
    add("")
    add(prereg.scope_statement)
    add("")

    add("## 7. GAP records, redraws, provenance notes")
    add("")
    add(f"- GAP records: {len(candles.gaps)}")
    for gap in candles.gaps:
        add(f"  - {gap}")
    if not candles.gaps:
        add("  - none")
    add(f"- Block-bootstrap redraws (aggregate window): {aggregate.redraws_total}")
    if rolling:
        add(f"- Block-bootstrap redraws (rolling total): {sum(w.redraws_total for w in rolling)}")
    for note in list(funding.notes) + list(notes):
        add(f"- {note}")
    add("")

    return "\n".join(lines)


def write_report(path: str | Path, body: str) -> Path:
    """Write once. An existing report is never revised in place."""
    path = Path(path)
    if path.exists():
        raise ReportRefusal(
            f"{path} already exists; results are non-revisable — write a new file instead"
        )
    if "liquidations: total=" not in body:
        raise ReportRefusal("report omits the §4 liquidation counts (dead producer)")
    if "SCOPE STATEMENT" not in body and "scope statement" not in body.lower():
        raise ReportRefusal("report omits the §0 scope statement")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path
