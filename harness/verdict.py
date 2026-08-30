"""Verdict map (§6), frozen before the first run.

Three-valued and mechanical: the cut lines come from the signed prereg, the
forced-GRAY caps are evaluated before the point estimate, and nothing here
consults judgement. No safeguard may be added once results exist.
"""

from __future__ import annotations

from dataclasses import dataclass

CLEARS = "CLEARS"
GRAY = "GRAY"
DEAD = "DEAD"

VERDICT_TEXT = {
    CLEARS: "CLEARS — call adds coins over noise",
    GRAY: "GRAY",
    DEAD: "DEAD — thesis supported: random ≥ call",
}


@dataclass
class Ruling:
    verdict: str
    condition: str
    text: str


def rule(
    p: float,
    ci_low: float,
    ci_high: float,
    rolling_ps: list[float],
    dead_cut: float,
    clears_cut: float,
    scope_statement: str,
) -> Ruling:
    """Apply the §6 map. Forced caps are tested first and cannot be overridden."""
    ci_width = ci_high - ci_low
    if ci_width > 40.0:
        return _ruling(
            GRAY,
            "CI width %.1f pts > 40 pts (forced GRAY, mechanical cap)" % ci_width,
            scope_statement,
        )

    if rolling_ps:
        straddles = min(rolling_ps) <= dead_cut and max(rolling_ps) >= clears_cut
        if straddles:
            return _ruling(
                GRAY,
                "rolling-window P distribution straddles both cut lines "
                "(min %.1f ≤ %.1f and max %.1f ≥ %.1f, forced GRAY)"
                % (min(rolling_ps), dead_cut, max(rolling_ps), clears_cut),
                scope_statement,
            )

    if p >= clears_cut:
        return _ruling(CLEARS, "P %.1f ≥ CLEARS cut %.1f" % (p, clears_cut), scope_statement)
    if p <= dead_cut:
        return _ruling(DEAD, "P %.1f ≤ DEAD cut %.1f" % (p, dead_cut), scope_statement)
    return _ruling(
        GRAY, "DEAD cut %.1f < P %.1f < CLEARS cut %.1f" % (dead_cut, p, clears_cut), scope_statement
    )


def _ruling(verdict: str, condition: str, scope_statement: str) -> Ruling:
    text = VERDICT_TEXT[verdict]
    if verdict == DEAD:
        # §6: a DEAD verdict must carry the §0 scope statement verbatim.
        text = f"{text}\n\nSCOPE: {scope_statement}"
    return Ruling(verdict=verdict, condition=condition, text=text)
