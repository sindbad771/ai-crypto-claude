"""Proof that every gate can actually fail.

A check that cannot fail is decorative. Each test here drives one gate into its
refusal, and the signing tests also drive the gate into its pass state so the
gate is not merely a permanent 'no'.
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
REPO = HARNESS.parent
sys.path.insert(0, str(HARNESS))

import prereg_gate  # noqa: E402
import validate_inputs  # noqa: E402
from inputs import (  # noqa: E402
    InputRefusal,
    load_candles,
    load_funding,
    load_ledger,
    load_schedule,
)
from measure import (  # noqa: E402
    calls_overlap,
    percentile_of_sorted,
    quantile,
    require_admissible_call_resample,
    resample_call_totals,
)
from null_model import NullRefusal, build_duration_source, build_stack_sampler  # noqa: E402
from path_sim import liquidation_price, simulate_trade  # noqa: E402
from report import ReportRefusal, write_report  # noqa: E402
from verdict import CLEARS, DEAD, GRAY, rule  # noqa: E402

PREREG = REPO / "prereg" / "PREREG-btc-x4-random-entry-vs-direction-call.md"
SCOPE = "this test measures ENTRY selection conditional on a shared exit rule."

HOUR = 3600
WINDOW_START = "2024-01-01T00:00:00Z"
WINDOW_END = "2024-03-01T00:00:00Z"


def signed_text() -> str:
    """The committed draft with every OPERATOR-SIGN field filled."""
    text = PREREG.read_text(encoding="utf-8")
    replacements = [
        ("STATUS: DRAFT — NOT SIGNED.", "STATUS: SIGNED."),
        ("OPERATOR-SIGN: __________ (Binance / BingX / MEXC)", "Binance"),
        ("OPERATOR-SIGN: __________ (perp / spot-margin)", "perp"),
        (
            "OPERATOR-SIGN: start ________ end ________",
            f"start {WINDOW_START} end {WINDOW_END}",
        ),
        (
            "OPERATOR-SIGN: __________ (file/path of realized direction calls)",
            "/nonexistent/ledger.csv",
        ),
        (
            "OPERATOR-SIGN fixed-duration rule: __________",
            "fixed-duration rule: match each call's duration exactly, paired",
        ),
        ("OPERATOR-SIGN: ________ candles", "168 candles"),
        ("Sub-window floor N_min: OPERATOR-SIGN: ____ calls", "Sub-window floor N_min: 3 calls"),
        ("Call-set resamples B: OPERATOR-SIGN: ____", "Call-set resamples B: 1,000"),
        ("Call-block length: OPERATOR-SIGN: ____ calls", "Call-block length: 3 calls"),
        ("Stack fraction per trade: OPERATOR-SIGN: ________", "Stack fraction per trade: 0.1"),
        (
            "length OPERATOR-SIGN: ________, step OPERATOR-SIGN: ________,",
            "length 30d, step 15d,",
        ),
        ("| P ≥ OPERATOR-SIGN: ____", "| P ≥ 60"),
        ("| OPERATOR-SIGN: ____ < P < ____", "| 40 < P < 60"),
        ("| P ≤ OPERATOR-SIGN: ____", "| P ≤ 40"),
        ("- [ ]", "- [x]"),
    ]
    for old, new in replacements:
        text = text.replace(old, new)
    return text + "\nSigned by Aleksandr, 2026-08-30, 0f1e2d3c4b5a6978\n"


class TestPreregGate(unittest.TestCase):
    def test_committed_draft_is_unsigned(self):
        missing, _ = prereg_gate.audit(PREREG)
        self.assertTrue(missing, "the draft prereg must not read as signed")
        self.assertIn("§1 Venue: unsigned", missing)
        self.assertIn("STATUS line still reads DRAFT / NOT SIGNED", missing)

    def test_proposal_is_not_a_signature(self):
        """'(propose 168 …)' must never be read as a signed block length."""
        missing, values = prereg_gate.audit(PREREG)
        self.assertNotIn("block_length_candles", values)
        self.assertIn("§3.3 block length: unsigned", missing)
        self.assertNotIn("clears_cut", values)

    def test_fully_signed_text_passes_the_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signed.md"
            path.write_text(signed_text(), encoding="utf-8")
            missing, values = prereg_gate.audit(path)
            self.assertEqual(missing, [], f"unexpected blockers: {missing}")
            self.assertEqual(values["venue"], "Binance")
            self.assertEqual(values["product"], "perp")
            self.assertEqual(values["block_length_candles"], 168)
            self.assertEqual(values["subwindow_call_floor"], 3)
            self.assertEqual(values["ci_resamples"], 1000)
            self.assertEqual(values["call_block_length"], 3)
            self.assertEqual((values["dead_cut"], values["clears_cut"]), (40.0, 60.0))

    def test_status_line_alone_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signed.md"
            path.write_text(signed_text().replace("STATUS: SIGNED.", "STATUS: DRAFT."), "utf-8")
            missing, _ = prereg_gate.audit(path)
            self.assertEqual(missing, ["STATUS line still reads DRAFT / NOT SIGNED"])

    def test_unchecked_checklist_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signed.md"
            path.write_text(signed_text().replace("- [x] Venue", "- [ ] Venue"), "utf-8")
            missing, _ = prereg_gate.audit(path)
            self.assertIn("§8 checklist unchecked: Venue", missing)

    def test_contradictory_cut_lines_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signed.md"
            path.write_text(signed_text().replace("| P ≥ 60", "| P ≥ 30"), "utf-8")
            with self.assertRaises(prereg_gate.PreregInconsistent):
                prereg_gate.load_signed(path)

    def test_uncommitted_prereg_refuses(self):
        scratch = REPO / "prereg" / "_uncommitted_probe.md"
        scratch.write_text(signed_text(), encoding="utf-8")
        try:
            with self.assertRaises(prereg_gate.PreregInconsistent):
                prereg_gate.git_commit_of(scratch)
        finally:
            scratch.unlink()

    def test_committed_prereg_has_a_hash(self):
        self.assertRegex(prereg_gate.git_commit_of(PREREG), r"^[0-9a-f]{40}$")

    def test_scope_statement_is_extractable(self):
        self.assertIn(SCOPE, prereg_gate.scope_statement(PREREG.read_text(encoding="utf-8")))


class TestLedgerAbsenceGate(unittest.TestCase):
    header = ",".join(
        [
            "entry_ts",
            "exit_ts",
            "side",
            "entry_px",
            "exit_px",
            "fees",
            "funding",
            "coin_result",
            "stack_fraction",
        ]
    )

    def write(self, tmp: str, rows: list[str], header: str | None = None) -> Path:
        path = Path(tmp) / "ledger.csv"
        path.write_text("\n".join([header or self.header, *rows]) + "\n", encoding="utf-8")
        return path

    def test_blank_field_is_unmeasured_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(
                tmp,
                [
                    "2024-01-01T00:00:00Z,2024-01-02T00:00:00Z,long,40000,41000,0.001,0.0002,0.02,0.1",
                    "2024-01-03T00:00:00Z,2024-01-04T00:00:00Z,short,41000,40000,0.001,,0.01,0.1",
                ],
            )
            ledger = load_ledger(path)
            self.assertEqual(ledger.n_calls, 1)
            self.assertEqual(ledger.unmeasured_reasons(), {"field_absent:funding": 1})
            self.assertAlmostEqual(ledger.realized_total_coins, 0.02)

    def test_absent_column_unmeasures_every_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(
                tmp,
                ["2024-01-01T00:00:00Z,2024-01-02T00:00:00Z,long,40000,41000,0.001,0.02"],
                header="entry_ts,exit_ts,side,entry_px,exit_px,fees,coin_result",
            )
            ledger = load_ledger(path)
            self.assertEqual(ledger.n_calls, 0)
            self.assertEqual(ledger.unmeasured_reasons(), {"column_absent:funding": 1})

    def test_absent_ledger_refuses(self):
        with self.assertRaises(InputRefusal):
            load_ledger("/nonexistent/ledger.csv")


def write_candles(path: Path, start_ts: int, count: int, price=40000.0, drop: set[int] | None = None,
                  low_factor=0.995, interval=HOUR) -> Path:
    rows = ["ts,open,high,low,close"]
    for index in range(count):
        if drop and index in drop:
            continue
        px = price + index
        rows.append(
            "%d,%.2f,%.2f,%.2f,%.2f" % (start_ts + index * interval, px, px * 1.002, px * low_factor, px)
        )
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


class TestMarketDataProvenance(unittest.TestCase):
    def test_gap_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_candles(Path(tmp) / "c.csv", 0, 200, drop={50, 51, 52, 53})
            candles = load_candles(path, 0, 199 * HOUR)
            self.assertEqual(len(candles.gaps), 1)
            self.assertIn("missing=4", candles.gaps[0])

    def test_small_gap_is_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_candles(Path(tmp) / "c.csv", 0, 200, drop={50})
            self.assertEqual(load_candles(path, 0, 199 * HOUR).gaps, [])

    def test_non_monotonic_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.csv"
            path.write_text(
                "ts,open,high,low,close\n0,1,1,1,1\n7200,1,1,1,1\n3600,1,1,1,1\n", encoding="utf-8"
            )
            with self.assertRaises(InputRefusal):
                load_candles(path, 0, 7200)

    def test_coarser_than_1h_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_candles(Path(tmp) / "c.csv", 0, 10, interval=4 * HOUR)
            with self.assertRaises(InputRefusal):
                load_candles(path, 0, 9 * 4 * HOUR)

    def test_window_not_covered_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_candles(Path(tmp) / "c.csv", 0, 10)
            with self.assertRaises(InputRefusal):
                load_candles(path, 0, 10_000 * HOUR)

    def test_absent_funding_refuses_rather_than_assuming_flat(self):
        with self.assertRaises(InputRefusal) as ctx:
            load_funding("/nonexistent/funding.csv", 0, HOUR)
        self.assertIn("flat funding assumption", str(ctx.exception))

    def test_constant_funding_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.csv"
            path.write_text(
                "ts,funding_rate\n0,0.0001\n28800,0.0001\n57600,0.0001\n", encoding="utf-8"
            )
            funding = load_funding(path, 0, 57600)
            self.assertTrue(any("PROVENANCE" in note for note in funding.notes))


def write_schedule(path: Path, identifier="Binance:perp") -> Path:
    path.write_text(
        json.dumps(
            {
                "identifier": identifier,
                "settlement": "linear",
                "taker_fee": 0.0005,
                "maker_fee": 0.0002,
                "liquidation_fee": 0.005,
                "null_entry_fee_type": "taker",
                "null_exit_fee_type": "taker",
                "maintenance_margin_tiers": [{"max_notional": 1_000_000, "mmr": 0.005}],
            }
        ),
        encoding="utf-8",
    )
    return path


class TestScheduleGate(unittest.TestCase):
    def test_identifier_without_venue_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_schedule(Path(tmp) / "s.json", identifier="perp")
            with self.assertRaises(InputRefusal) as ctx:
                load_schedule(path, "Binance", "perp")
            self.assertIn("TAKER-without-venue", str(ctx.exception))

    def test_absent_schedule_refuses(self):
        with self.assertRaises(InputRefusal):
            load_schedule("/nonexistent/s.json", "Binance", "perp")

    def test_missing_field_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"
            path.write_text(json.dumps({"identifier": "Binance:perp"}), encoding="utf-8")
            with self.assertRaises(InputRefusal):
                load_schedule(path, "Binance", "perp")


class TestPathSimulation(unittest.TestCase):
    def build(self, tmp: str, low_factor: float):
        candles = load_candles(write_candles(Path(tmp) / "c.csv", 0, 100, low_factor=low_factor), 0, 99 * HOUR)
        funding_path = Path(tmp) / "f.csv"
        funding_path.write_text(
            "\n".join(["ts,funding_rate"] + ["%d,0.0001" % (i * 28800) for i in range(0, 13)]),
            encoding="utf-8",
        )
        funding = load_funding(funding_path, 0, 12 * 28800)
        schedule = load_schedule(write_schedule(Path(tmp) / "s.json"), "Binance", "perp")
        return candles, funding, schedule

    def test_liquidation_price_matches_leverage_and_tier(self):
        self.assertAlmostEqual(liquidation_price(100.0, "long", 4, 0.005), 75.5)
        self.assertAlmostEqual(liquidation_price(100.0, "short", 4, 0.005), 124.5)

    def test_intra_candle_low_liquidates_a_long(self):
        with tempfile.TemporaryDirectory() as tmp:
            candles, funding, schedule = self.build(tmp, low_factor=0.70)
            trade = simulate_trade(candles, funding, schedule, 0, 24 * HOUR, "long", 0.1, 4.0)
            self.assertTrue(trade.liquidated)
            self.assertEqual(trade.candles_walked, 1)

    def test_liquidation_loss_is_capped_at_the_posted_margin(self):
        """A3: −margin exactly. Margin + fee would bias the null toward CLEARS."""
        with tempfile.TemporaryDirectory() as tmp:
            candles, funding, schedule = self.build(tmp, low_factor=0.70)
            trade = simulate_trade(candles, funding, schedule, 0, 24 * HOUR, "long", 0.1, 4.0)
            self.assertAlmostEqual(trade.coin_pnl, -0.1, places=12)
            self.assertGreater(trade.fee_coins, 0.0)  # the entry fee was paid, inside the margin
            self.assertEqual(trade.funding_coins, 0.0)

    def test_fees_pull_the_liquidation_threshold_closer(self):
        """A3: the entry fee is charged against margin, so death arrives earlier."""
        bare = liquidation_price(100.0, "long", 4, 0.005)
        with_fees = liquidation_price(
            100.0, "long", 4, 0.005, liquidation_fee=0.005, entry_fee_ratio=0.002
        )
        self.assertGreater(with_fees, bare)
        self.assertAlmostEqual(with_fees, 100.0 * (1 - (0.25 * 0.998 - 0.005 - 0.005)), places=12)
        short_bare = liquidation_price(100.0, "short", 4, 0.005)
        short_fees = liquidation_price(
            100.0, "short", 4, 0.005, liquidation_fee=0.005, entry_fee_ratio=0.002
        )
        self.assertLess(short_fees, short_bare)

    def test_surviving_trade_pays_fees_and_funding(self):
        with tempfile.TemporaryDirectory() as tmp:
            candles, funding, schedule = self.build(tmp, low_factor=0.999)
            trade = simulate_trade(candles, funding, schedule, 0, 24 * HOUR, "long", 0.1, 4.0)
            self.assertFalse(trade.liquidated)
            self.assertGreater(trade.fee_coins, 0)
            self.assertNotEqual(trade.funding_coins, 0.0)
            self.assertEqual(trade.candles_walked, 24)

    def test_exit_beyond_series_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            candles, funding, schedule = self.build(tmp, low_factor=0.999)
            with self.assertRaises(IndexError):
                simulate_trade(candles, funding, schedule, 90, 100 * HOUR, "long", 0.1, 4.0)


class FakeLedger:
    def __init__(self, calls):
        self.calls = calls
        self.n_calls = len(calls)


class FakeCall:
    def __init__(self, duration_s, stack_fraction=None):
        self.duration_s = duration_s
        self.stack_fraction = stack_fraction


class TestNullConstructionRules(unittest.TestCase):
    def test_few_calls_without_a_recognized_fallback_refuse(self):
        ledger = FakeLedger([FakeCall(HOUR) for _ in range(3)])
        with self.assertRaises(NullRefusal):
            build_duration_source(ledger, "__________")

    def test_few_calls_with_the_signed_fallback_pair(self):
        ledger = FakeLedger([FakeCall(HOUR * i) for i in range(1, 4)])
        durations, paired, notes = build_duration_source(
            ledger, "match each call's duration exactly, paired"
        )
        self.assertTrue(paired)
        self.assertEqual(durations, [HOUR, 2 * HOUR, 3 * HOUR])
        self.assertTrue(notes)

    def test_unreadable_stack_rule_refuses(self):
        with self.assertRaises(NullRefusal):
            build_stack_sampler(FakeLedger([FakeCall(HOUR)]), "whatever feels right", random.Random(0))

    def test_realized_sizing_rule_needs_realized_sizes(self):
        ledger = FakeLedger([FakeCall(HOUR, None), FakeCall(HOUR, 0.2)])
        with self.assertRaises(NullRefusal) as ctx:
            build_stack_sampler(ledger, "match the direction calls' realized sizing", random.Random(0))
        self.assertIn("absent size is not 1.0", str(ctx.exception))


class CallStub:
    def __init__(self, entry_ts, exit_ts, coin_result):
        self.entry_ts = entry_ts
        self.exit_ts = exit_ts
        self.coin_result = coin_result


class TestTwoLevelCI(unittest.TestCase):
    """§5 (A2): the CI must be able to see ledger thinness, and to stay quiet."""

    NULL = [x / 100.0 for x in range(-500, 501)]

    def ci_of(self, coin_results, resamples=500, block=None, seed=1):
        rng = random.Random(seed)
        calls = [CallStub(i * 100, i * 100 + 50, r) for i, r in enumerate(coin_results)]
        ordered = sorted(self.NULL)
        totals = resample_call_totals(calls, resamples, block, rng)
        ps = [percentile_of_sorted(t, ordered) for t in totals]
        return quantile(ps, 0.05), quantile(ps, 0.95)

    def test_thin_ledger_widens_the_ci_until_the_cap_binds(self):
        low, high = self.ci_of([-2.0, -0.1, 0.15, 2.2])
        self.assertGreater(high - low, 40.0)
        ruling = rule((low + high) / 2, low, high, [50.0], 40, 60, SCOPE)
        self.assertEqual(ruling.verdict, GRAY)
        self.assertIn("forced GRAY", ruling.condition)

    def test_a_thick_consistent_ledger_leaves_the_cap_quiet(self):
        low, high = self.ci_of([0.001 + (i % 5) * 0.0002 for i in range(300)])
        self.assertLess(high - low, 40.0)

    def test_full_length_block_resample_is_degenerate(self):
        results = [0.1, -0.2, 0.3, -0.4]
        rng = random.Random(0)
        calls = [CallStub(i * 100, i * 100 + 50, r) for i, r in enumerate(results)]
        totals = resample_call_totals(calls, 25, len(results), rng)
        self.assertEqual(set(round(t, 9) for t in totals), {round(sum(results), 9)})

    def test_na_call_block_is_refused_when_calls_overlap(self):
        overlapping = [CallStub(0, 15, 0.0), CallStub(10, 20, 0.0)]
        with self.assertRaises(NullRefusal) as ctx:
            require_admissible_call_resample("aggregate", overlapping, None)
        self.assertIn("inadmissible", str(ctx.exception))
        self.assertTrue(require_admissible_call_resample("aggregate", overlapping, 3))
        self.assertFalse(
            require_admissible_call_resample("aggregate", [CallStub(0, 10, 0.0)], None)
        )

    def test_overlapping_calls_are_detected(self):
        self.assertFalse(calls_overlap([CallStub(0, 10, 0.0), CallStub(10, 20, 0.0)]))
        self.assertTrue(calls_overlap([CallStub(0, 15, 0.0), CallStub(10, 20, 0.0)]))

    def test_call_block_length_parses_both_forms(self):
        self.assertIsNone(prereg_gate._call_block_length("n/a"))
        self.assertEqual(prereg_gate._call_block_length("3 calls"), 3)


class TestVerdictMap(unittest.TestCase):
    def test_point_estimates(self):
        self.assertEqual(rule(75, 70, 80, [70, 75], 40, 60, SCOPE).verdict, CLEARS)
        self.assertEqual(rule(50, 45, 55, [48, 52], 40, 60, SCOPE).verdict, GRAY)
        self.assertEqual(rule(20, 15, 25, [18, 22], 40, 60, SCOPE).verdict, DEAD)

    def test_wide_ci_forces_gray_over_a_clearing_point(self):
        ruling = rule(75, 40, 95, [70, 75], 40, 60, SCOPE)
        self.assertEqual(ruling.verdict, GRAY)
        self.assertIn("forced GRAY", ruling.condition)

    def test_straddling_rolling_ps_force_gray(self):
        ruling = rule(75, 70, 80, [35, 90], 40, 60, SCOPE)
        self.assertEqual(ruling.verdict, GRAY)
        self.assertIn("straddles both cut lines", ruling.condition)

    def test_dead_verdict_carries_the_scope_statement(self):
        self.assertIn(SCOPE, rule(10, 5, 15, [8, 12], 40, 60, SCOPE).text)


class TestReportContract(unittest.TestCase):
    def test_refuses_to_overwrite_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.md"
            body = "liquidations: total=0\nscope statement\n"
            write_report(path, body)
            with self.assertRaises(ReportRefusal):
                write_report(path, body)

    def test_refuses_a_body_without_liquidation_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ReportRefusal) as ctx:
                write_report(Path(tmp) / "r.md", "scope statement only\n")
            self.assertIn("dead producer", str(ctx.exception))


class TestInputValidator(unittest.TestCase):
    """The pre-flight check refuses missing artifacts and passes real ones."""

    def test_nothing_supplied_refuses_all_four(self):
        self.assertEqual(validate_inputs.main([]), 1)

    def test_readable_artifacts_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candles = write_candles(root / "c.csv", 0, 200)
            funding = root / "f.csv"
            funding.write_text(
                "\n".join(["ts,funding_rate"] + ["%d,0.0001" % (i * 28800) for i in range(0, 25)]),
                encoding="utf-8",
            )
            schedule = write_schedule(root / "s.json")
            ledger = root / "l.csv"
            ledger.write_text(
                "entry_ts,exit_ts,side,entry_px,exit_px,fees,funding,coin_result,stack_fraction\n"
                "0,36000,long,40000,41000,0.0004,0.00005,0.02,0.1\n"
                "72000,108000,short,41000,40000,0.0004,0.00005,0.01,0.1\n",
                encoding="utf-8",
            )
            code = validate_inputs.main(
                [
                    "--ledger", str(ledger),
                    "--candles", str(candles),
                    "--funding", str(funding),
                    "--schedule", str(schedule),
                    "--window-start", "0",
                    "--window-end", str(190 * HOUR),
                    "--venue", "Binance",
                    "--product", "perp",
                ]
            )
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
