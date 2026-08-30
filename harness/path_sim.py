"""Candle-walked path simulation (§4). No endpoint arithmetic anywhere.

Every trade is walked candle by candle from entry to scheduled exit, and the
liquidation test runs on every candle against the worst-case intra-candle
extreme (LOW for a long, HIGH for a short). A liquidated trade books its loss
and ends there: it is never resampled and never dropped.

Cost model, stated explicitly because the report must declare it:
  margin_coins    = stack_fraction of the baseline stack
  notional_quote  = leverage * margin_coins * entry_px
  liq price       = entry_px * (1 -/+ b), b = (1/leverage)(1 - entry_fee/margin)
                    - mmr - liquidation_fee   (long/short)
  linear settle   : coin pnl = base_size * (exit - entry) * dir / exit_px
  inverse settle  : coin pnl = notional_quote * (1/entry - 1/exit) * dir
  fees            : rate * notional_at_that_leg, converted to coins at that leg
  funding         : realized rate at each funding stamp inside the hold,
                    charged on the position's notional at that stamp
  liquidation     : books -margin_coins exactly. The liquidation fee is taken
                    out of that margin at the bankruptcy-adjusted price, not
                    added on top of it, and the entry fee is already inside the
                    threshold above. Booking margin + fee would overstate null
                    losses only, biasing toward CLEARS — toward the thesis
                    under test rather than against it (§4, amendment A3).
"""

from __future__ import annotations

from dataclasses import dataclass

from inputs import Candles, Funding, Schedule


@dataclass
class Trade:
    coin_pnl: float
    liquidated: bool
    entry_ts: int
    exit_ts: int
    entry_px: float
    exit_px: float
    fee_coins: float
    funding_coins: float
    candles_walked: int


def _dir(side: str) -> int:
    if side == "long":
        return 1
    if side == "short":
        return -1
    raise ValueError(f"side must be long or short, got {side!r}")


def liquidation_price(
    entry_px: float,
    side: str,
    leverage: float,
    mmr: float,
    liquidation_fee: float = 0.0,
    entry_fee_ratio: float = 0.0,
) -> float:
    """Isolated-margin liquidation price for the signed leverage and tier.

    `entry_fee_ratio` is the entry fee as a fraction of posted margin: the fee
    is charged against margin at entry, so it moves the threshold closer rather
    than being booked separately when the trade dies (§4, amendment A3).
    """
    buffer = (1.0 / leverage) * (1.0 - entry_fee_ratio) - mmr - liquidation_fee
    return entry_px * (1 - buffer) if side == "long" else entry_px * (1 + buffer)


def simulate_trade(
    candles: Candles,
    funding: Funding,
    schedule: Schedule,
    entry_index: int,
    duration_s: int,
    side: str,
    stack_fraction: float,
    leverage: float,
) -> Trade:
    """Walk one trade. Raises IndexError if the window cannot host it."""
    direction = _dir(side)
    rows = candles.rows
    if entry_index >= len(rows):
        raise IndexError("entry index beyond candle series")

    entry = rows[entry_index]
    entry_px = entry.open
    scheduled_exit_ts = entry.ts + duration_s

    margin_coins = stack_fraction
    notional_quote = leverage * margin_coins * entry_px
    base_size = notional_quote / entry_px
    mmr = schedule.mmr_for(notional_quote)
    if schedule.settlement == "linear":
        entry_fee_coins = schedule.fee_rate(schedule.null_entry_fee_type) * base_size
    else:
        entry_fee_coins = schedule.fee_rate(schedule.null_entry_fee_type) * notional_quote / entry_px
    liq_px = liquidation_price(
        entry_px,
        side,
        leverage,
        mmr,
        liquidation_fee=schedule.liquidation_fee,
        entry_fee_ratio=entry_fee_coins / margin_coins,
    )

    index = entry_index
    walked = 0
    exit_px = entry.close
    exit_ts = entry.ts
    liquidated = False

    while index < len(rows) and rows[index].ts < scheduled_exit_ts:
        candle = rows[index]
        walked += 1
        adverse = candle.low if side == "long" else candle.high
        breached = adverse <= liq_px if side == "long" else adverse >= liq_px
        if breached:
            liquidated = True
            exit_px = liq_px
            exit_ts = candle.ts
            break
        exit_px = candle.close
        exit_ts = candle.ts + candles.interval_s
        index += 1

    if walked == 0:
        raise IndexError("duration shorter than one candle; cannot walk a path")
    if not liquidated and index >= len(rows) and exit_ts < scheduled_exit_ts:
        raise IndexError("candle series ends before the scheduled exit")

    if liquidated:
        # A3: total loss is the posted margin, no more. The liquidation fee is
        # extracted from that margin, and the entry fee already moved the
        # threshold above; adding either on top would overstate null losses.
        return Trade(
            coin_pnl=-margin_coins,
            liquidated=True,
            entry_ts=entry.ts,
            exit_ts=exit_ts,
            entry_px=entry_px,
            exit_px=exit_px,
            fee_coins=entry_fee_coins,
            funding_coins=0.0,
            candles_walked=walked,
        )

    if schedule.settlement == "linear":
        price_pnl = base_size * (exit_px - entry_px) * direction / exit_px
        exit_fee = schedule.fee_rate(schedule.null_exit_fee_type) * base_size
    else:
        price_pnl = notional_quote * (1.0 / entry_px - 1.0 / exit_px) * direction
        exit_fee = schedule.fee_rate(schedule.null_exit_fee_type) * notional_quote / exit_px
    entry_fee = entry_fee_coins

    funding_coins = 0.0
    for stamp, rate in funding.between(entry.ts, exit_ts):
        mark_index = candles.index_at_or_after(stamp)
        mark_px = rows[mark_index].close if mark_index is not None else exit_px
        if schedule.settlement == "linear":
            funding_coins += base_size * rate * direction
        else:
            funding_coins += notional_quote * rate * direction / mark_px

    fee_coins = entry_fee + exit_fee
    return Trade(
        coin_pnl=price_pnl - fee_coins - funding_coins,
        liquidated=False,
        entry_ts=entry.ts,
        exit_ts=exit_ts,
        entry_px=entry_px,
        exit_px=exit_px,
        fee_coins=fee_coins,
        funding_coins=funding_coins,
        candles_walked=walked,
    )
