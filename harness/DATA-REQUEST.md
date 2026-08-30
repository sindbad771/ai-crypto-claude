# What is still missing, and exactly what to bring

Status: the prereg is unsigned (28 blocking fields) and the four data artifacts
do not exist in either repo. Neither `sindbad771/ai-crypto-claude` nor
`sindbad771/gm-trading-system` contains a BTC direction-call ledger, 1H candles,
a realized funding series, or a venue fee/margin schedule. This file is the
complete list of what to bring.

**Rule that governs all of it: a blank is a blank.** Do not fill a gap with 0,
with a guess, or with a value carried from a neighbouring row. The harness
excludes incomplete rows and reports the count. A ledger of 40 calls where 12
are honestly incomplete is worth more than 40 rows where 12 were patched.

Check anything before you hand it over:

```bash
python3 harness/validate_inputs.py \
  --ledger data/btc_calls.csv --candles data/btc_1h.csv \
  --funding data/btc_funding.csv --schedule data/venue.json \
  --window-start 2025-01-01T00:00:00Z --window-end 2025-12-31T00:00:00Z \
  --venue Binance --product perp
```

It runs the same loaders the real run uses and builds no null, walks no path
and produces no verdict. Passing it means the files are readable — not that the
thesis has been tested.

---

## 1. Direction-call ledger — the one that decides whether this is answerable

CSV, one row per **closed** direction call on BTC. This is the desk's realized
calls, not a strategy backtest: the C5/PT4H Pine exports in the GM repo are
machine signals and cannot stand in for it.

| Column | Meaning | Units |
|---|---|---|
| `entry_ts` | when the position opened | ISO-8601 UTC (`2025-03-04T11:00:00Z`) or epoch seconds |
| `exit_ts` | when it closed | same |
| `side` | the call's direction | exactly `long` or `short` |
| `entry_px` | fill price at entry | quote (USDT/USDC) |
| `exit_px` | fill price at exit | quote |
| `fees` | realized fees actually charged for that call | **coins** |
| `funding` | realized funding actually paid/received | **coins**, negative if received |
| `coin_result` | net outcome of that call | **coins**, after fees and funding |
| `stack_fraction` | margin posted, as a fraction of the stack | e.g. `0.1` |

Notes that matter:

- `coin_result` is the denomination the prereg fixes: coins against the
  inception baseline, not USD. `research/btc_swing/leg_state.json` carries
  `baseline_btc: 0.01400633` — if that is the baseline, say so, because it sets
  what a "fraction of the stack" means.
- `stack_fraction` is **margin**, not notional. At ×4 a 0.1 stack fraction is
  0.4 of the stack in notional.
- Only closed calls. Open legs have no realized outcome and belong nowhere in
  this file.
- If sizing varied per call, keep the real per-row values — §3.5 can sample the
  realized size distribution, but only if it is actually there.
- Where to get it: the venue's closed-position / trade-history export for the
  signed account and window, or your own decision log if it records fills. If
  the coin figures need deriving from quote-denominated fills, bring the fills
  and say so — deriving them is work I can do in the open, not something to
  bury inside the ledger.

**If this ends up single-digit, that is not a failure to fix.** It is the
condition A2 exists to detect, and the honest verdict will be GRAY.

## 2. Candles — 1H or finer

CSV: `ts,open,high,low,close`, ascending, one row per candle, same venue and
product as the signed dimensions.

- 1H is the floor. The 4H fixtures in `tests/fixtures/omni_matrix_4h/` are
  refused: a 4H candle hides the intra-candle excursion that decides
  liquidation at ×4, which is why §1 fixes the resolution.
- Must start at or before the window start and end at or after the window end.
- Gaps are allowed and logged; more than 2 missing candles in a row becomes a
  GAP record in the report. Do not interpolate to close them.
- Where to get it: the venue's kline endpoint for the signed symbol and window
  (on Binance futures, `/fapi/v1/klines` with `interval=1h`, paged by
  `startTime`; verify against current docs). A TradingView 1H export of the
  same symbol works too — `time,open,high,low,close`, extra indicator columns
  are ignored.

## 3. Funding — the realized series

CSV: `ts,funding_rate`, ascending, same venue and product, covering the window.

- `funding_rate` is the per-interval rate as a decimal (`0.0001`, not `0.01%`).
- Must cover the window at both ends. A constant series is accepted but flagged
  in the report as a provenance note — §1 forbids a flat assumption, so if the
  rate really was constant, that has to be visible.
- The one funding-shaped file in the GM repo
  (`analysis/calibration/adapter_diff_2026-05-26.csv`) is a single-day
  calibration snapshot, not a series.
- Where to get it: the venue's funding-rate history endpoint (on Binance
  futures, `/fapi/v1/fundingRate` by symbol and time range; verify against
  current docs), or the funding-fee records on the account statement.

## 4. Venue fee and margin schedule

JSON. Every field is required; the harness defaults none of them.

```json
{
  "identifier": "Binance:perp",
  "settlement": "linear",
  "taker_fee": 0.0005,
  "maker_fee": 0.0002,
  "liquidation_fee": 0.005,
  "null_entry_fee_type": "taker",
  "null_exit_fee_type": "taker",
  "maintenance_margin_tiers": [
    {"max_notional": 1000000, "mmr": 0.005},
    {"max_notional": 5000000, "mmr": 0.01}
  ]
}
```

- `identifier` must read exactly `<venue>:<product>` matching what you sign in
  §1. A schedule without the venue in its identifier is refused by name.
- `settlement`: `linear` for a USDT/USDC-margined perp, `inverse` for a
  coin-margined one. It changes the coin arithmetic; it is never inferred from
  the product name.
- `null_entry_fee_type` / `null_exit_fee_type`: whether a null trade is filled
  as `taker` or `maker`. Your choice, not the harness's — it changes the cost
  match against calls that were filled one way or the other.
- `maintenance_margin_tiers`: the venue's actual tiers for the notional you
  trade (on Binance futures, `/fapi/v1/leverageBracket`; on BingX/MEXC, the
  margin-tier table in the contract specs). `mmr` as a decimal.
- The fee numbers must be the ones your account actually paid — VIP tier, BNB
  discount, maker rebate, whatever applies.

---

## 5. The thirteen values to sign

I transcribe these; I do not originate them. Proposals in brackets are from the
prereg and are **not** signatures.

| § | Field | Proposal |
|---|---|---|
| 1 | Venue | — (Binance / BingX / MEXC) |
| 1 | Product | — (perp / spot-margin) |
| 1 | Window start, end | — |
| 2.1 | Ledger path | — |
| 3.1 | Fallback duration rule, if N_calls < 5 | "match each call's duration exactly, paired" |
| 3.1 | Sub-window call floor N_min | 3 |
| 3.3 | Block length, candles | 168 |
| 3.5 | Stack fraction rule | number, or "match the realized sizing" |
| 5 | Call-set resamples B | 1,000 |
| 5 | Call-block length, calls | 3, or `n/a` if calls never overlap |
| 5 | Rolling length, step | — (e.g. 30d, 15d) |
| 6 | DEAD cut / CLEARS cut | 40 / 60 |
| 8 | Signature line | signed by \<name\>, \<YYYY-MM-DD\>, \<commit\> |

`n/a` for the call-block length is a claim about the ledger and the harness
checks it: an overlapping ledger signed `n/a` is refused, not silently
resampled i.i.d.

---

## 6. What happens once it is all here

1. I transcribe the signed values into the prereg and commit the ruling — one
   commit, nothing else in it.
2. The gate re-reads it; `--check` must come back clean.
3. The run executes and writes a report to a path that does not yet exist.
4. That result is a separate commit, and §6 closes: no safeguard, caveat or
   re-run may be added once it exists.

The verdict will be CLEARS, GRAY or DEAD. There is no true/false out of this
instrument, and DEAD is what "random beats the direction call" looks like when
it is true.
