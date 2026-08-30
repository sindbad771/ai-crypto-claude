# Harness — random-entry null vs direction call (BTC ×4, both sides)

Implements the procedure in
[`prereg/PREREG-btc-x4-random-entry-vs-direction-call.md`](../prereg/PREREG-btc-x4-random-entry-vs-direction-call.md).

**Nothing here has been run against real data, and it cannot be: the prereg is
unsigned.** Every OPERATOR-SIGN field is still blank, and the gate refuses.

```
$ python3 harness/run.py --check
STATUS: UNSIGNED — 22 blocking field(s); measurement refused
```

Pure standard library — no numpy, no pandas, no network.

## Layout

| File | §  | What it enforces |
|------|----|------------------|
| `prereg_gate.py` | §1, §6, §8 | Parses the signed prereg. Refuses on any unfilled field, on an unchecked checklist item, on a missing signature line, on contradictory cut lines, and on an uncommitted ruling. A hint like `(propose 168 …)` is stripped before parsing, so a proposal can never be read as a signature. |
| `inputs.py` | §2 | Absence-of-read gates. A blank ledger field makes its row UNMEASURED (never 0); an absent column unmeasures every row. Candles must be monotonic, 1H or finer, and cover the window; gaps > 2 candles become GAP records. An absent funding series is a refusal, not a flat assumption; a constant series is flagged. The fee schedule's identifier must carry venue+product (fault class TAKER-without-venue). |
| `null_model.py` | §3 | Durations from empirical D (or the signed fallback when N_calls < 5), sides at p = 0.5, entries by block bootstrap over the signed block length, N_calls non-overlapping trades per path, redraws counted. |
| `path_sim.py` | §4 | Candle-by-candle walk. Liquidation tested every candle against the worst-case intra-candle extreme (LOW for a long, HIGH for a short) using the schedule's maintenance-margin tier, with the entry fee and liquidation-fee reserve inside the threshold and the loss capped at posted margin. A liquidated trade books its loss and ends — never resampled, never dropped. |
| `measure.py` | §5 | 10,000 paths per window, P by percentile of the realized total inside the null, two-level bootstrap CI (level 1 resamples the calls, level 2 places each resampled total against the same null), rolling sub-windows at the signed length and step. |
| `verdict.py` | §6 | The frozen three-valued map. Forced-GRAY caps (CI width > 40 pts; rolling P straddling both cut lines) are tested before the point estimate and cannot be overridden. A DEAD ruling carries the §0 scope statement verbatim. |
| `report.py` | §7 | The seven sections in order. Each asserted artifact is checked to exist as its field is written, the liquidation counts are consumed rather than merely produced, and an existing report is never overwritten. |
| `validate_inputs.py` | §2 | Pre-flight check on candidate input files: same loaders, no measurement. |
| `run.py` | — | Entrypoint. With the prereg unsigned, nothing below the gate is reachable. |

## What is still missing

[`DATA-REQUEST.md`](DATA-REQUEST.md) lists the four data artifacts and the
thirteen values to sign, with formats and acceptance rules. Check candidate
files before handing them over:

```bash
python3 harness/validate_inputs.py --ledger … --candles … --funding … \
  --schedule … --window-start … --window-end … --venue … --product …
```

That runs the §2 loaders and nothing else — no null, no path, no verdict.

## Running it, once the prereg is signed

```bash
python3 harness/run.py --check          # what is still blocking

python3 harness/run.py \
  --candles  data/btc_1h.csv \          # ts,open,high,low,close
  --funding  data/btc_funding.csv \     # ts,funding_rate
  --schedule data/binance_perp.json \
  --out      results/RESULT-<date>.md \
  --seed     <recorded in the report>
```

The ledger path is not a flag — it comes from the signed §2.1 field, so the
report cannot cite a ledger the ruling did not name.

## Tests

```bash
cd harness && python3 -m unittest discover -s tests -t .
```

51 tests. Each drives one gate into its refusal — a check that cannot fail is
decorative. The signing tests also drive the gate into its pass state, so it is
not merely a permanent "no". `tests/test_pipeline_smoke.py` runs §3–§7 end to
end on **fabricated** prices, funding and calls; it tests the machinery, never
the thesis.

## Operator-supplied schedule

§1 fixes the fee schedule and funding as data, so this harness reads them and
defaults nothing. The schedule JSON must carry every field:

```json
{
  "identifier": "Binance:perp",
  "settlement": "linear",
  "taker_fee": 0.0005,
  "maker_fee": 0.0002,
  "liquidation_fee": 0.005,
  "null_entry_fee_type": "taker",
  "null_exit_fee_type": "taker",
  "maintenance_margin_tiers": [{"max_notional": 1000000, "mmr": 0.005}]
}
```

`null_entry_fee_type` / `null_exit_fee_type` are operator choices, not the
harness's: whether a null trade is filled as taker or maker changes the cost
match, so the harness refuses rather than picking.

## Cost model, stated (§4 now fixes the booking; the rest is stated here)

§4 as amended (A3) fixes how a liquidation is booked. The prereg still does not
fix the arithmetic that turns a price path into coins, so it is stated here and
echoed into every report's §7 notes:

- `margin_coins = stack_fraction` of the baseline stack;
  `notional_quote = 4 × margin_coins × entry_px`.
- Liquidation price `entry_px × (1 ∓ b)` for long/short, with
  `b = (1/4)·(1 − entry_fee/margin) − mmr − liquidation_fee`; `mmr` from the
  schedule's tier for that notional. The entry fee is charged against margin at
  entry and the liquidation fee is held in reserve, so both pull the threshold
  marginally closer rather than being booked when the trade dies.
- **linear** settlement: coin PnL `= base_size × (exit − entry) × dir / exit_px`.
  **inverse**: `= notional_quote × (1/entry − 1/exit) × dir`. Which one applies
  is read from the schedule, never inferred from the product name.
- Fees charged on the notional at each leg, converted to coins at that leg's price.
- Funding charged at each realized funding stamp inside the hold, on the
  position's notional at that stamp's mark.
- A liquidation books `−margin_coins` exactly — the loss is capped at the
  posted margin, because on venue the liquidation fee comes out of that margin
  at the bankruptcy-adjusted price rather than on top of it. Booking margin +
  fee would overstate losses on *null* paths only (the call side carries
  realized ledger numbers), biasing the result toward CLEARS — toward the
  thesis under test, not against it.

Entries are taken at the entry candle's **open** and scheduled exits at a
candle **close**.

## Settled by amendment (see §9 of the prereg)

**A1 — rolling sub-window durations and floor.** A sub-window draws D from its
own measured calls, never from the whole-window ledger: borrowed durations
unmatch the null exactly where regime dependence is what rolling windows exist
to detect. A sub-window carrying fewer than the signed `N_min` calls renders
UNMEASURED, is excluded from the rolling P distribution, and is logged with its
count. On a thin ledger most sub-windows will be UNMEASURED; that is the honest
picture. If every sub-window falls below the floor, the run refuses rather than
reporting a single-window P.

**A3 — liquidation booking capped at margin.** See the cost model below. The
drafted `−margin − fee` double-counted, and because the call side carries
realized ledger numbers the overstatement fell on null paths alone: the bias ran
toward CLEARS, i.e. for the thesis under test. Fixed rather than signed as a
stated bias.

**A2 — the CI resamples the calls, not just the null.** The original §5 drew CI
batches from the null distribution alone. At 10,000 paths that CI collapses to a
few percentile points, so the 40-point forced-GRAY cap could not fire against
any realistic ledger — decorative green. The CI is now two-level: level 1
resamples the measured call set B times (moving-block over calls ordered by
entry_ts when any two calls overlap in time, i.i.d. otherwise) and recomputes
each resample's realized total; level 2 places each of those totals against the
same null, and the CI is the 5th–95th spread of the resulting percentiles. On a
single-digit ledger this is wide and the cap binds — the intended behaviour.

`n/a` for the call-block length is a *claim* that the calls do not overlap, and
the harness checks it: an overlapping ledger signed `n/a` is refused, not
silently resampled i.i.d.

**Block placement — confirmed, nothing further to sign.** A path samples a
block, takes a random phase inside it, and chains trades forward from there,
moving to a freshly sampled block when the current one is exhausted or a
placement collides. This keeps within-block serial dependence, which is the
point of a block bootstrap; sampling a block and then one uniform entry inside
it would collapse back to the i.i.d. draw §3.3 forbids. The only signature this
needs is the block length itself (§3.3).

No open questions remain. What blocks the run now is signature, not design.

## What this harness does not do

It does not fill any OPERATOR-SIGN field, propose values into the ruling, or
carry defaults for venue, product, window, ledger, block length, sizing,
rolling geometry or cut lines. Scaffold only.
