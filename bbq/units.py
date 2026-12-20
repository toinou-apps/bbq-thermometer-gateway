"""Temperatures are kept in °C everywhere; this only formats them for people.

"C" or "F" is chosen on the page (Settings -> Units) and applies to the page
and to notification texts.
"""

from __future__ import annotations

UNITS = ("C", "F")


def to_unit(celsius: float, units: str) -> float:
    """A temperature in the chosen unit."""
    return celsius * 9 / 5 + 32 if units == "F" else celsius


def to_unit_delta(celsius: float, units: str) -> float:
    """A temperature difference (or a rate) in the chosen unit."""
    return celsius * 9 / 5 if units == "F" else celsius


def symbol(units: str) -> str:
    return "°F" if units == "F" else "°C"


def fmt(celsius: float, units: str, digits: int | None = None) -> str:
    """'70 °C', '158 °F'; digits None gives the short form (up to one decimal)."""
    value = to_unit(celsius, units)
    text = f"{value:.{digits}f}" if digits is not None else f"{round(value, 1):g}"
    return f"{text} {symbol(units)}"


def fmt_delta(celsius: float, units: str, digits: int | None = None) -> str:
    value = to_unit_delta(celsius, units)
    text = f"{value:.{digits}f}" if digits is not None else f"{round(value, 1):g}"
    return f"{text} {symbol(units)}"
