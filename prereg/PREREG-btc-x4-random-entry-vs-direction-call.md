# PREREG — RANDOM-ENTRY NULL vs DIRECTION CALL, BTC ×4, BOTH SIDES

STATUS: DRAFT — NOT SIGNED. No measurement may run until every OPERATOR-SIGN field
is filled and this file is committed. Outcomes non-revisable after first run.
One-ruling-one-commit: signing this file is one commit; results are a separate commit.

---

## 0. CLAIM UNDER TEST

Thesis (as stated by operator): "random entry beats the direction call ×4."

Rendered claim: the realized coin outcome of the desk's direction calls at ×4
leverage does not exceed the outcome distribution of cost-matched,
duration-matched random entries on the same instrument, both sides.

SCOPE STATEMENT (mandatory, verbatim in report): this test measures ENTRY
selection conditional on a shared exit rule. It does not measure the exit rule,
the combined system, or sizing. A DEAD verdict here is a claim about entries only.

---

## 1. DIMENSIONS (identifier-dimension gate — all fields required)

| Dimension    | Value                                   | Source            |
|--------------|-----------------------------------------|-------------------|
| Asset        | BTC                                     | fixed             |
| Venue        | OPERATOR-SIGN: __________ (Binance / BingX / MEXC) | operator |
| Product      | OPERATOR-SIGN: __________ (perp / spot-margin)     | operator |
| Side         | BOTH (null draws long/short; see §3.2)  | fixed by operator |
| Leverage     | ×4 notional                             | fixed by operator |
| Denomination | coins vs inception baseline (NOT USD)   | desk law          |
| Candle res   | 1H minimum for path simulation          | fixed             |
| Window       | OPERATOR-SIGN: start ________ end ________ | operator       |
| Fee schedule | actual venue taker+maker for signed venue/product, with venue+product in the identifier (fault class: TAKER-without-venue) | data |
| Funding      | historical realized funding series, per-venue, per-product; NEVER flat assumption | data |

HARD GATE: harness must refuse to run if any dimension field is empty.
A check that cannot fail is decorative — implement as assertion, not comment.

---

## 2. INPUTS

### 2.1 Direction-call ledger
- Source: OPERATOR-SIGN: __________ (file/path of realized direction calls)
- Required columns per call: entry_ts, exit_ts, side, entry_px, exit_px,
  realized fees, realized funding, coin result.
- Missing column ≠ zero. Absence-of-read gate: any absent field renders the
  row UNMEASURED and excludes it with a logged count. Never impute 0.
- N_calls computed from ledger, reported in output header.

### 2.2 Market data
- OHLC candles, 1H or finer, signed venue/product, full window.
- Funding rate series, same venue/product, full window.
- Provenance check at load: verify timestamps monotonic, no gaps > 2 candles
  without a logged GAP record. Verify the property, not the coordinate.

---

## 3. NULL CONSTRUCTION (match everything except the signal)

### 3.1 Duration matching
- Extract empirical duration distribution D from the direction-call ledger
  (exit_ts − entry_ts per call).
- Each random trade draws its holding duration from D (sample with replacement).
- If N_calls < 5, durations are too few to form D: fall back to
  OPERATOR-SIGN fixed-duration rule: __________ (e.g. "match each call's
  duration exactly, paired") — operator must choose, harness refuses default.
- Rolling sub-windows form their own D from that sub-window's own measured
  calls, never from the whole-window ledger. Whole-ledger durations would make
  a sub-window's null hold positions the desk never held in that regime, and
  regime dependence is the thing rolling windows exist to detect.
- Sub-window floor N_min: OPERATOR-SIGN: ____ calls (propose 3). A sub-window
  carrying fewer than N_min measured calls renders UNMEASURED and is excluded
  from the rolling P distribution with a logged count — never silently
  included, never smoothed over with foreign durations. Many UNMEASURED
  sub-windows on a thin ledger is the honest picture, not a fault.

### 3.2 Side assignment (BOTH-side rule)
- Each random trade draws side ∈ {long, short} with p = 0.5, independent.
- Report additionally the long-only and short-only sub-distributions as
  diagnostics (not verdict-bearing; verdict uses the both-side null).
- Rationale: the direction call claims to pick side; a coin-flip side IS the
  null for a side-picking signal.

### 3.3 Entry timestamps — block bootstrap
- Draw entry timestamps via block bootstrap over the window.
- Block length: OPERATOR-SIGN: ________ candles (propose 168 = 1 week at 1H;
  operator confirms or replaces).
- No uniform i.i.d. sampling. Naive bootstrap is inadmissible per desk law.

### 3.4 Trade count per path
- Each null path contains exactly N_calls trades (same count as ledger).
- Trades within a path may not overlap in time; redraw on collision, log
  redraw count.

### 3.5 Costs
- Every null trade pays: entry fee + exit fee (signed schedule) + funding
  accrued from the historical series over its actual holding interval at
  ×4 notional.
- Fees/funding computed on notional = 4 × allocated stack fraction.
- Stack fraction per trade: OPERATOR-SIGN: ________ (propose: match the
  direction calls' realized sizing; if sizes varied, sample from realized
  size distribution).

---

## 4. PATH SIMULATION (no endpoint arithmetic)

- Walk candles from entry to scheduled exit.
- Liquidation check every candle: at ×4 isolated, adverse excursion of
  ~25% minus maintenance margin buffer triggers liquidation.
  - Maintenance margin: use signed venue's actual tier for the notional.
  - Intra-candle: test against candle HIGH (short) / LOW (long) — worst case.
  - Liquidated path books a total loss capped at the posted margin; the
    liquidation fee is extracted from that margin at the bankruptcy-adjusted
    price, not added on top of it. Booking margin + fee overstates the loss on
    NULL paths only — the call side carries realized ledger numbers — so the
    bias runs toward CLEARS, in favour of the thesis under test. A bias that
    flatters the claim under test cannot be waved through as conservative.
  - The entry fee is deducted from margin at entry, so the liquidation
    threshold is computed on margin net of that fee and of the liquidation-fee
    reserve: adverse fraction = (1/leverage)·(1 − entry_fee/margin) − mmr −
    liquidation_fee. Liquidation therefore arrives marginally earlier than the
    bare 1/leverage − mmr line, and no cost is booked twice.
  - Trade ends at liquidation.
- Liquidated trades are NOT resampled and NOT dropped. Dropping resurrects
  dead paths and overstates the null (named failure mode; assert against it:
  output must report liquidation count per path, and the count must be
  consumed by the report — no dead producer).

---

## 5. MEASUREMENT

- N_paths = 10,000 null paths.
- Per path: total coin outcome (net of all costs) across its N_calls trades.
- Statistic: percentile P of the direction-call ledger's realized total coin
  outcome within the null distribution.
- Rolling windows: repeat the entire procedure over rolling sub-windows,
  length OPERATOR-SIGN: ________, step OPERATOR-SIGN: ________, each drawing
  its durations from its own calls under the §3.1 floor.
  Report distribution of P across sub-windows, and the UNMEASURED sub-window
  count beside it. Single-window P alone is structurally inadmissible.
- Effective sample size: report N_calls and the two-level bootstrap CI of P.
  - Level 1 (ledger): resample the measured call set with replacement and
    recompute each resample's realized total coin outcome.
    Call-set resamples B: OPERATOR-SIGN: ____ (propose 1,000).
  - Level 1 block rule: if any two measured calls overlap in time, the call
    resample must be a moving-block resample over calls ordered by entry_ts.
    Call-block length: OPERATOR-SIGN: ____ calls (propose 3), or the literal
    n/a asserting the calls do not overlap. The harness refuses an i.i.d. call
    resample when it detects overlap, so n/a is a checkable claim about the
    ledger, not a formality.
  - Level 2 (null): place each resampled realized total against the same null
    distribution, giving one percentile per resample.
  - CI of P = the 5th–95th percentile spread of those B percentiles.
  - If the 90% CI of P spans more than 40 percentile points, verdict is capped
    at GRAY regardless of point estimate. This cap is mechanical, not judgment.
  - Superseded (A2): the original instrument re-drew batches from the NULL
    only. At N_paths = 10,000 that CI collapses to a few percentile points and
    the 40-point cap can essentially never fire — a check that cannot fail is
    decorative. The cap's intent is to catch ledger thinness, so the instrument
    must resample the calls. On a single-digit ledger this CI is wide and the
    cap binds; that is the correct behaviour, not a nuisance.

---

## 6. VERDICT MAP (freeze before first run)

Three-valued. Never collapse to binary.

| Condition (on P, aggregate window)              | Verdict |
|--------------------------------------------------|---------|
| P ≥ OPERATOR-SIGN: ____ (propose 60)             | CLEARS — call adds coins over noise |
| OPERATOR-SIGN: ____ < P < ____ (propose 40–60)   | GRAY    |
| P ≤ OPERATOR-SIGN: ____ (propose 40)             | DEAD — thesis supported: random ≥ call |
| CI width > 40 pts (any P)                        | GRAY (forced) |
| Rolling-window P distribution straddles both cut lines | GRAY (forced) |

- GRAY is a reportable terminal outcome, not a failure.
- DEAD verdict text must include the scope statement from §0 verbatim.
- No safeguard, caveat, or re-run may be added after results exist
  (terminal conclusions recruiting safeguards — named fault class).

---

## 7. OUTPUT CONTRACT

Report must contain, in order:
1. Header: all §1 dimensions, N_calls, prereg commit hash.
2. UNMEASURED ledger rows count + reasons.
3. Null distribution summary (aggregate + rolling), UNMEASURED sub-window
   count + reasons, liquidation counts.
4. P with CI. Long-only / short-only diagnostic sub-distributions.
5. Verdict from §6 map, mechanical, with triggered condition named.
6. Scope statement (§0).
7. GAP records and redraw counts.

Every asserted artifact in the report must be verified to exist at write time
(briefing-surface fault class). Validation at the point each field is read.

---

## 8. OPERATOR-SIGN CHECKLIST (blocks execution)

- [ ] Venue
- [ ] Product
- [ ] Window (start, end)
- [ ] Direction-call ledger path
- [ ] Fallback duration rule (if N_calls < 5)
- [ ] Block length
- [ ] Stack fraction rule
- [ ] Rolling window length + step
- [ ] Rolling sub-window call floor (N_min)
- [ ] Call-set resamples B
- [ ] Call-block length (or n/a, asserting calls do not overlap)
- [ ] Verdict cut lines (three values)
- [ ] Signature line: signed by Aleksandr, date, commit hash

SOVEREIGN may fill nothing on this checklist. Scaffold only.

---

## 9. AMENDMENT LOG (pre-run only)

Amendments are admissible only while no results exist. Once the first run
produces a result, §6 forbids adding safeguards, caveats or re-runs, and this
log closes. One amendment, one commit.

- **A1 — rolling sub-window duration source and floor (§3.1, §5, §7, §8).**
  Whole-ledger D inside a sub-window unmatched the null exactly where regime
  dependence matters; sub-window-own D degenerates on one or two calls. Signed
  resolution: sub-window-own D with an N_min floor, sub-windows below it
  rendered UNMEASURED and logged.

- **A2 — two-level CI replaces the null-only CI (§5, §8).** As drafted, §5
  re-drew CI batches from the null distribution alone, so at N_paths = 10,000
  the CI collapsed to a few percentile points and the 40-point forced-GRAY cap
  could not fire against any realistic ledger. The cap was decorative: green by
  construction. The cap exists to catch ledger thinness, so the CI now
  resamples the call set (moving-block when calls overlap in time) and places
  each resampled realized total against the same null.

- **A3 — liquidation booking capped at margin (§4).** The drafted booking of
  −margin − liquidation fee double-counted: on venue, the fee is taken out of
  the margin at the bankruptcy-adjusted price, so the total loss is the margin.
  The overstatement fell on null paths only and therefore biased toward CLEARS
  — for the thesis under test, not against it. Fixed rather than signed as a
  stated bias. The entry fee is now modelled where it is actually charged
  (against margin at entry), which pulls the liquidation threshold marginally
  closer instead of being booked on top of a liquidated trade.
