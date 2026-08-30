"""End-to-end smoke test of the harness on FABRICATED data.

This is a test of the machinery, not a measurement of the thesis: the prices,
funding and calls below are synthetic and the prereg object is built in memory,
never read from the signed ruling. It exists to prove the §3–§7 pipeline runs,
that liquidation counts and redraw counts reach the report (no dead producer),
and that the sections appear in the frozen order.
"""

from __future__ import annotations

import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS))

from null_model import NullRefusal  # noqa: E402
from prereg_gate import SignedPrereg  # noqa: E402
from run import execute  # noqa: E402

HOUR = 3600
START = 1704067200  # 2024-01-01T00:00:00Z
CANDLES = 24 * 90
SCOPE = (
    "this test measures ENTRY selection conditional on a shared exit rule. It does not "
    "measure the exit rule, the combined system, or sizing. A DEAD verdict here is a "
    "claim about entries only."
)


def fabricate(tmp: Path, overlap: bool = False) -> tuple[Path, Path, Path]:
    rng = random.Random(7)
    price = 42000.0
    candle_lines = ["ts,open,high,low,close"]
    prices = []
    for index in range(CANDLES):
        drift = math.sin(index / 90.0) * 40
        price = max(1000.0, price + drift + rng.gauss(0, 60))
        high, low = price * 1.004, price * 0.996
        candle_lines.append(
            "%d,%.2f,%.2f,%.2f,%.2f" % (START + index * HOUR, price, high, low, price)
        )
        prices.append(price)
    candles = tmp / "candles.csv"
    candles.write_text("\n".join(candle_lines) + "\n", encoding="utf-8")

    funding_lines = ["ts,funding_rate"]
    for index in range(0, CANDLES, 8):
        funding_lines.append("%d,%.6f" % (START + index * HOUR, rng.gauss(0.0001, 0.00005)))
    funding = tmp / "funding.csv"
    funding.write_text("\n".join(funding_lines) + "\n", encoding="utf-8")

    ledger_lines = [
        "entry_ts,exit_ts,side,entry_px,exit_px,fees,funding,coin_result,stack_fraction"
    ]
    for call in range(12):
        # In overlap mode calls are paired so each odd call opens while the
        # previous one is still open — the §5 block rule's trigger condition.
        entry_index = 40 + (call // 2) * 160 + (call % 2) * 24 if overlap else 40 + call * 160
        exit_index = entry_index + 48
        entry_px, exit_px = prices[entry_index], prices[exit_index]
        side = "long" if call % 2 == 0 else "short"
        direction = 1 if side == "long" else -1
        coin = 0.1 * 4 * direction * (exit_px - entry_px) / exit_px - 0.0004
        ledger_lines.append(
            "%d,%d,%s,%.2f,%.2f,%.6f,%.6f,%.6f,0.1"
            % (
                START + entry_index * HOUR,
                START + exit_index * HOUR,
                side,
                entry_px,
                exit_px,
                0.0004,
                0.00005,
                coin,
            )
        )
    ledger_lines.append(
        "%d,,short,42000,41000,0.0004,0.00005,0.01,0.1" % (START + 100 * HOUR)
    )  # UNMEASURED: absent exit_ts, never imputed
    ledger = tmp / "ledger.csv"
    ledger.write_text("\n".join(ledger_lines) + "\n", encoding="utf-8")

    schedule = tmp / "schedule.json"
    schedule.write_text(
        json.dumps(
            {
                "identifier": "Binance:perp",
                "settlement": "linear",
                "taker_fee": 0.0005,
                "maker_fee": 0.0002,
                "liquidation_fee": 0.005,
                "null_entry_fee_type": "taker",
                "null_exit_fee_type": "taker",
                "maintenance_margin_tiers": [{"max_notional": 5_000_000, "mmr": 0.005}],
            }
        ),
        encoding="utf-8",
    )
    return candles, funding, schedule, ledger


class TestPipelineSmoke(unittest.TestCase):
    def test_full_procedure_produces_a_contract_shaped_report(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            candles, funding, schedule, ledger = fabricate(tmp)
            prereg = SignedPrereg(
                path=tmp / "fabricated-prereg.md",
                commit="0" * 40,
                asset="BTC",
                venue="Binance",
                product="perp",
                leverage=4.0,
                window_start="2024-01-01T00:00:00Z",
                window_end="2024-03-29T00:00:00Z",
                ledger_path=str(ledger),
                fallback_duration_rule="match each call's duration exactly, paired",
                block_length_candles=168,
                stack_fraction_rule="0.1",
                subwindow_call_floor=3,
                ci_resamples=200,
                call_block_length=None,
                rolling_length="30d",
                rolling_step="15d",
                dead_cut=40.0,
                clears_cut=60.0,
                n_paths=60,  # the frozen 10,000 is for the real run; this only exercises the code
                signature_line="fabricated fixture — not a signature",
                scope_statement=SCOPE,
            )
            prereg.path.write_text("fabricated fixture\n", encoding="utf-8")

            out = tmp / "report.md"
            ruling, written = execute(
                prereg=prereg,
                candles_path=candles,
                funding_path=funding,
                schedule_path=schedule,
                out_path=out,
                seed=11,
            )

            body = written.read_text(encoding="utf-8")
            headings = [line for line in body.splitlines() if line.startswith("## ")]
            self.assertEqual(
                headings,
                [
                    "## 1. Header",
                    "## 2. UNMEASURED ledger rows",
                    "## 3. Null distribution",
                    "## 4. P with CI, and side diagnostics",
                    "## 5. Verdict",
                    "## 6. Scope statement (§0, verbatim)",
                    "## 7. GAP records, redraws, provenance notes",
                ],
            )
            self.assertIn("- N_calls (measured): 12", body)
            self.assertIn("field_absent:exit_ts: 1", body)
            self.assertIn("liquidations: total=", body)
            self.assertIn("Block-bootstrap redraws", body)
            self.assertIn("Long-only null sub-distribution", body)
            self.assertIn("Short-only null sub-distribution", body)
            self.assertIn(SCOPE, body)
            self.assertIn(ruling.verdict, {"CLEARS", "GRAY", "DEAD"})
            self.assertIn("Triggered condition:", body)
            self.assertIn("Rolling sub-windows:", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestRollingFloor(unittest.TestCase):
    """§3.1 (A1): sub-windows draw their own durations, or render UNMEASURED."""

    def build(self, tmp: Path, floor: int, overlap: bool = False):
        candles, funding, schedule, ledger = fabricate(tmp, overlap=overlap)
        prereg = SignedPrereg(
            path=tmp / "fabricated-prereg.md",
            commit="0" * 40,
            asset="BTC",
            venue="Binance",
            product="perp",
            leverage=4.0,
            window_start="2024-01-01T00:00:00Z",
            window_end="2024-03-29T00:00:00Z",
            ledger_path=str(ledger),
            fallback_duration_rule="match each call's duration exactly, paired",
            block_length_candles=168,
            stack_fraction_rule="0.1",
            subwindow_call_floor=floor,
            ci_resamples=200,
            call_block_length=None,
            rolling_length="30d",
            rolling_step="15d",
            dead_cut=40.0,
            clears_cut=60.0,
            n_paths=40,
            signature_line="fabricated fixture — not a signature",
            scope_statement=SCOPE,
        )
        prereg.path.write_text("fabricated fixture\n", encoding="utf-8")
        return prereg, candles, funding, schedule

    def test_thin_subwindows_render_unmeasured_and_are_logged(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            prereg, candles, funding, schedule = self.build(tmp, floor=5)
            _, written = execute(
                prereg=prereg,
                candles_path=candles,
                funding_path=funding,
                schedule_path=schedule,
                out_path=tmp / "r.md",
                seed=5,
            )
            body = written.read_text(encoding="utf-8")
            self.assertIn("- UNMEASURED sub-windows: 3", body)
            self.assertIn("measured calls < floor N_min=5", body)
            self.assertIn("Rolling sub-windows: 1", body)

    def test_overlapping_calls_with_na_block_length_refuse(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            prereg, candles, funding, schedule = self.build(tmp, floor=3, overlap=True)
            with self.assertRaises(NullRefusal) as ctx:
                execute(
                    prereg=prereg,
                    candles_path=candles,
                    funding_path=funding,
                    schedule_path=schedule,
                    out_path=tmp / "r.md",
                    seed=5,
                )
            self.assertIn("overlap in time", str(ctx.exception))

    def test_every_subwindow_below_the_floor_refuses(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            prereg, candles, funding, schedule = self.build(tmp, floor=9)
            with self.assertRaises(NullRefusal) as ctx:
                execute(
                    prereg=prereg,
                    candles_path=candles,
                    funding_path=funding,
                    schedule_path=schedule,
                    out_path=tmp / "r.md",
                    seed=5,
                )
            self.assertIn("every rolling sub-window is UNMEASURED", str(ctx.exception))

    def test_subwindow_durations_come_from_its_own_calls(self):
        import run as run_module

        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            prereg, candles, funding, schedule = self.build(tmp, floor=3)
            captured: list[dict] = []
            original = run_module.run_window

            def spy(**kwargs):
                captured.append(kwargs)
                return original(**kwargs)

            run_module.run_window = spy
            try:
                execute(
                    prereg=prereg,
                    candles_path=candles,
                    funding_path=funding,
                    schedule_path=schedule,
                    out_path=tmp / "r.md",
                    seed=5,
                )
            finally:
                run_module.run_window = original

            subs = [k for k in captured if k["label"].startswith("sub-window")]
            self.assertTrue(subs)
            for kwargs in subs:
                own = sorted(c.duration_s for c in kwargs["ledger_calls"])
                self.assertEqual(sorted(kwargs["config"].durations_s), own)
            aggregate = captured[0]
            self.assertGreater(
                len(aggregate["config"].durations_s), len(subs[0]["config"].durations_s)
            )
