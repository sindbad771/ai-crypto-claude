"""Prereg signing gate.

The prereg markdown is the single source of truth. Nothing in this module may
supply a default for an OPERATOR-SIGN field: an unfilled field is an error, not
a fallback. Every check here is an assertion that can actually fail — see
harness/tests/test_gates.py, which proves each one fires.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

PLACEHOLDER_RE = re.compile(r"_{3,}")
PARENTHETICAL_RE = re.compile(r"\([^()]*\)")
SIGN_TOKEN = "OPERATOR-SIGN:"


class PreregUnsigned(Exception):
    """Raised when the prereg is not fully signed. Blocks all measurement."""

    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(
            "prereg is not signed; %d blocking field(s):\n  - %s"
            % (len(missing), "\n  - ".join(missing))
        )


class PreregInconsistent(Exception):
    """Raised when signed values contradict each other."""


def _clean(cell: str) -> str:
    """Strip the sign token and every hint, leaving only what the operator wrote.

    Hints in this prereg wrap across lines, so a parenthetical is often left
    unterminated on the line it starts. Anything from an unclosed '(' onward is
    dropped: a proposal read as a signature is the fault this gate exists to
    prevent. Signed values must sit on the anchor line itself.
    """
    text = cell.replace(SIGN_TOKEN, " ")
    text = PARENTHETICAL_RE.sub(" ", text)
    text = text.split("(", 1)[0]
    text = text.split("\u2014", 1)[0]
    return text.strip()


def _is_placeholder(value: str) -> bool:
    """Empty, or still carrying a blank-line run of underscores."""
    return not value.strip() or PLACEHOLDER_RE.search(value) is not None


@dataclass
class SignedPrereg:
    """Every field here came from the committed prereg. No defaults exist."""

    path: Path
    commit: str
    asset: str
    venue: str
    product: str
    leverage: float
    window_start: str
    window_end: str
    ledger_path: str
    fallback_duration_rule: str
    block_length_candles: int
    stack_fraction_rule: str
    subwindow_call_floor: int
    ci_resamples: int
    call_block_length: int | None
    rolling_length: str
    rolling_step: str
    dead_cut: float
    clears_cut: float
    n_paths: int
    signature_line: str
    scope_statement: str
    raw_text: str = field(repr=False, default="")

    @property
    def identifier(self) -> str:
        """venue+product carried in the identifier — fault class TAKER-without-venue."""
        return f"{self.venue}:{self.product}"


def _table_cell(text: str, row_label: str) -> str | None:
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0].lower() == row_label.lower():
            return cells[1] if len(cells) > 1 else ""
    return None


def _line_containing(text: str, anchor: str) -> str | None:
    for line in text.splitlines():
        if anchor in line:
            return line
    return None


def _numbers(text: str) -> list[float]:
    return [float(m) for m in re.findall(r"-?\d+(?:\.\d+)?", text)]


def _call_block_length(value: str) -> int | None:
    """An integer, or the literal n/a asserting the calls do not overlap."""
    if value.strip().lower().rstrip(".").replace("/", "") in ("na", "n a"):
        return None
    return int(_numbers(value)[0])


def _status_signed(text: str) -> bool:
    line = _line_containing(text, "STATUS:")
    if line is None:
        return False
    upper = line.upper()
    return "SIGNED" in upper and "NOT SIGNED" not in upper and "DRAFT" not in upper


def _signature_line(text: str) -> str | None:
    """A real signature carries a name, an ISO date and a commit hash."""
    for line in text.splitlines():
        if "signed by" not in line.lower():
            continue
        if not re.search(r"\d{4}-\d{2}-\d{2}", line):
            continue
        if not re.search(r"\b[0-9a-f]{7,40}\b", line):
            continue
        return line.strip().lstrip("-* ").strip()
    return None


def _checklist_unchecked(text: str) -> list[str]:
    return [
        line.strip()[5:].strip()
        for line in text.splitlines()
        if re.match(r"^\s*-\s*\[\s\]", line)
    ]


def scope_statement(text: str) -> str:
    """The §0 scope statement, verbatim, for reuse in the report."""
    match = re.search(
        r"SCOPE STATEMENT \(mandatory, verbatim in report\):(.*?)\n\n",
        text,
        re.S,
    )
    if match is None:
        raise PreregInconsistent("§0 scope statement not found in prereg")
    return " ".join(match.group(1).split())


def git_commit_of(path: Path) -> str:
    """Commit hash of the prereg, refusing if the working copy is dirty.

    'No measurement may run until every OPERATOR-SIGN field is filled and this
    file is committed' — an uncommitted prereg has no hash to put in the report.
    """
    repo = path.resolve().parent
    def git(*args: str) -> str:
        proc = subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True, check=False
        )
        if proc.returncode != 0:
            raise PreregInconsistent(
                "git %s failed: %s" % (" ".join(args), proc.stderr.strip())
            )
        return proc.stdout.strip()

    dirty = git("status", "--porcelain", "--", str(path.resolve()))
    if dirty:
        raise PreregInconsistent(
            "prereg has uncommitted changes; commit the ruling before measuring: %s"
            % dirty
        )
    commit = git("log", "-1", "--format=%H", "--", str(path.resolve()))
    if not commit:
        raise PreregInconsistent("prereg is untracked; commit the ruling first")
    return commit


def audit(path: Path) -> tuple[list[str], dict]:
    """Return (blocking-field list, parsed values). Never raises on unsigned."""
    text = Path(path).read_text(encoding="utf-8")
    missing: list[str] = []
    values: dict = {"raw_text": text}

    def take_cell(label: str, key: str) -> None:
        cell = _table_cell(text, label)
        if cell is None:
            missing.append(f"§1 dimension row '{label}' is absent from the table")
            return
        value = _clean(cell)
        if _is_placeholder(value):
            missing.append(f"§1 {label}: unsigned")
            return
        values[key] = value

    for label, key in (("Asset", "asset"), ("Venue", "venue"), ("Product", "product")):
        take_cell(label, key)

    lev_cell = _table_cell(text, "Leverage")
    lev = _numbers(_clean(lev_cell or ""))
    if not lev:
        missing.append("§1 Leverage: unsigned")
    else:
        values["leverage"] = lev[0]

    win_cell = _table_cell(text, "Window")
    if win_cell is None:
        missing.append("§1 dimension row 'Window' is absent from the table")
    else:
        win = re.search(r"start\s+(\S+)\s+end\s+(\S+)", _clean(win_cell))
        if win is None or _is_placeholder(win.group(1)) or _is_placeholder(win.group(2)):
            missing.append("§1 Window: unsigned (need 'start <ts> end <ts>')")
        else:
            values["window_start"], values["window_end"] = win.group(1), win.group(2)

    def take_line(anchor: str, key: str, label: str, cast=None) -> None:
        line = _line_containing(text, anchor)
        if line is None:
            missing.append(f"{label}: anchor line '{anchor}' is absent from the prereg")
            return
        value = _clean(line.split(anchor, 1)[1] if anchor in line else line)
        value = value.lstrip(":").strip()
        if _is_placeholder(value):
            missing.append(f"{label}: unsigned")
            return
        if cast is not None:
            try:
                values[key] = cast(value)
            except (TypeError, ValueError):
                missing.append(f"{label}: signed value {value!r} is not the expected type")
            return
        values[key] = value

    take_line("- Source:", "ledger_path", "§2.1 direction-call ledger path")
    take_line("fixed-duration rule:", "fallback_duration_rule", "§3.1 fallback duration rule")
    take_line(
        "Block length:",
        "block_length_candles",
        "§3.3 block length",
        cast=lambda v: int(_numbers(v)[0]),
    )
    take_line("Stack fraction per trade:", "stack_fraction_rule", "§3.5 stack fraction rule")
    take_line(
        "Call-set resamples B:",
        "ci_resamples",
        "§5 call-set resample count B",
        cast=lambda v: int(_numbers(v.replace(",", ""))[0]),
    )
    take_line(
        "Call-block length:",
        "call_block_length",
        "§5 call-block length",
        cast=_call_block_length,
    )
    take_line(
        "Sub-window floor N_min:",
        "subwindow_call_floor",
        "§3.1 rolling sub-window call floor N_min",
        cast=lambda v: int(_numbers(v)[0]),
    )

    roll_pattern = re.compile(
        r"length\s*(?:OPERATOR-SIGN:)?\s*([^,]+),\s*step\s*(?:OPERATOR-SIGN:)?\s*([^,.\n]+)"
    )
    roll = next(
        (m for m in (roll_pattern.search(line) for line in text.splitlines()) if m),
        None,
    )
    if roll is None:
        missing.append("§5 rolling window length + step: unsigned")
    else:
        r_len, r_step = _clean(roll.group(1)), _clean(roll.group(2))
        if _is_placeholder(r_len) or _is_placeholder(r_step):
            missing.append("§5 rolling window length + step: unsigned")
        else:
            values["rolling_length"], values["rolling_step"] = r_len, r_step

    paths_line = _line_containing(text, "N_paths")
    paths = _numbers(paths_line.replace(",", "") if paths_line else "")
    if not paths:
        missing.append("§5 N_paths: absent")
    else:
        values["n_paths"] = int(paths[0])

    cuts: dict[str, list[float]] = {}
    for line in text.splitlines():
        if "CLEARS" in line and "P" in line:
            cuts["clears"] = _numbers(_clean(line.split("|")[1] if "|" in line else line))
        if "DEAD" in line and "|" in line and "P" in line.split("|")[1]:
            cuts["dead"] = _numbers(_clean(line.split("|")[1]))
    if not cuts.get("clears"):
        missing.append("§6 CLEARS cut line: unsigned")
    if not cuts.get("dead"):
        missing.append("§6 DEAD cut line: unsigned")
    if cuts.get("clears") and cuts.get("dead"):
        values["clears_cut"] = cuts["clears"][0]
        values["dead_cut"] = cuts["dead"][0]

    if not _status_signed(text):
        missing.append("STATUS line still reads DRAFT / NOT SIGNED")

    unchecked = _checklist_unchecked(text)
    for item in unchecked:
        missing.append(f"§8 checklist unchecked: {item}")

    sig = _signature_line(text)
    if sig is None:
        missing.append("§8 signature line: absent (need 'signed by <name>, <YYYY-MM-DD>, <commit>')")
    else:
        values["signature_line"] = sig

    return missing, values


def load_signed(path: Path) -> SignedPrereg:
    """Load a fully signed, committed prereg or refuse."""
    path = Path(path)
    if not path.exists():
        raise PreregInconsistent(f"prereg not found at {path}")
    missing, values = audit(path)
    if missing:
        raise PreregUnsigned(missing)

    dead, clears = values["dead_cut"], values["clears_cut"]
    if dead >= clears:
        raise PreregInconsistent(
            f"§6 cut lines contradict: DEAD cut {dead} must be below CLEARS cut {clears}"
        )
    if not (0 <= dead <= 100 and 0 <= clears <= 100):
        raise PreregInconsistent("§6 cut lines must be percentiles in [0, 100]")
    if values["ci_resamples"] < 2:
        raise PreregInconsistent(
            "§5 call-set resample count B must be at least 2, got %d" % values["ci_resamples"]
        )
    if values["call_block_length"] is not None and values["call_block_length"] < 1:
        raise PreregInconsistent("§5 call-block length must be at least 1 call")
    if values["subwindow_call_floor"] < 1:
        raise PreregInconsistent(
            "§3.1 sub-window call floor must be at least 1 call, got "
            f"{values['subwindow_call_floor']}"
        )

    return SignedPrereg(
        path=path,
        commit=git_commit_of(path),
        asset=values["asset"],
        venue=values["venue"],
        product=values["product"],
        leverage=values["leverage"],
        window_start=values["window_start"],
        window_end=values["window_end"],
        ledger_path=values["ledger_path"],
        fallback_duration_rule=values["fallback_duration_rule"],
        block_length_candles=values["block_length_candles"],
        stack_fraction_rule=values["stack_fraction_rule"],
        subwindow_call_floor=values["subwindow_call_floor"],
        ci_resamples=values["ci_resamples"],
        call_block_length=values["call_block_length"],
        rolling_length=values["rolling_length"],
        rolling_step=values["rolling_step"],
        dead_cut=dead,
        clears_cut=clears,
        n_paths=values["n_paths"],
        signature_line=values["signature_line"],
        scope_statement=scope_statement(values["raw_text"]),
        raw_text=values["raw_text"],
    )
