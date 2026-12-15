"""Minimum-cell suppression and number formatting for values that leave the real-data side.

Ages, for the [age] columns of the privacy rules: a statistic (mean, quantile) above the limit (89) is shown as
one label, "90+", as HIPAA Safe Harbor groups ages 90 and over; with few people a high quantile or a mean is close
to one person's age. A value above the limit is never shown as a category of its own."""

from __future__ import annotations

import datetime as _dt
import math
import re
import unicodedata


def sig(x) -> str:
    """4 significant digits. NaN/inf become NA."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return "NA"
    if math.isnan(x) or math.isinf(x):
        return "NA"
    return f"{x:.4g}"


def age_top(age_max: float) -> str:
    """The one label for every age above age_max, e.g. "90+" for 89 (HIPAA Safe Harbor)."""
    return f"{age_max + 1:g}+"


def sig_age(x, age_max: float) -> str:
    """A statistic of an age column (mean, quantile): sig(x), or "90+" when it is above age_max."""
    try:
        if float(x) > age_max and not math.isinf(float(x)):
            return age_top(age_max)
    except (TypeError, ValueError):
        pass
    return sig(x)


def above_age(v, age_max: float) -> bool:
    """Whether a value of an age column is a number above age_max. Such values are never shown as a category
    (they are counted with the hidden categories, never merged into a new shown "90+" count)."""
    try:
        return float(str(v).strip()) > age_max
    except ValueError:
        return False


def small(n: int, min_cell: int) -> str:
    """A count as text, or "<min_cell" when it is below the minimum cell size."""
    return f"<{min_cell}" if n < min_cell else str(n)


def format_number(value, kind: str) -> str | None:
    """A number as released by an analysis airlock (the same text as R's sprintf in the engine):
    "count" -> integer ("%.0f"), "estimate" -> "%.5e", "date" -> YYYY-MM-DD. Missing (None, NaN) -> None.
    Infinite values are written as R writes them ("Inf", "-Inf")."""
    if value is None:
        return None
    if kind == "date":
        if isinstance(value, str):
            return _dt.date.fromisoformat(value[:10]).isoformat()
        return (value.date() if isinstance(value, _dt.datetime) else value).isoformat()
    if kind not in ("count", "estimate"):
        raise ValueError(f"Unknown number format: {kind!r}")
    x = float(value)
    if math.isnan(x):
        return None
    if math.isinf(x):
        return "Inf" if x > 0 else "-Inf"
    return f"{x:.0f}" if kind == "count" else f"{x:.5e}"


_QUOTES = {"`", "'", '"'}
_SPACE = re.compile(r"\s+")


def sanitize_text(text, max_length: int = 160) -> str | None:
    """A message that may quote data (a model warning, an error) made safe to release: every decimal digit
    becomes "#", quotes are removed, whitespace is collapsed, and the text is cut at max_length characters.
    Missing (None) stays None."""
    if text is None:
        return None
    out = []
    for ch in str(text):
        cat = unicodedata.category(ch)
        if cat == "Nd":
            out.append("#")
        elif ch in _QUOTES or cat in ("Pi", "Pf"):
            continue
        else:
            out.append(ch)
    return _SPACE.sub(" ", "".join(out)).strip()[:max_length]
