"""Finds a figure in a text, however it is written: "5 kg", "5000 g", "arm_5kg.pdf", "1h49".

The open pilot case format prints notes, names and source texts as they are, so a text can give
away a value that is given by reference. :func:`told` answers one question: does this text hold
this value? It reads figures in the usual ways of writing one. A value written in letters or
rounded gets through.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from urllib.parse import unquote


def _scale(*pairs: tuple[float, str]) -> dict[str, float]:
    return {word: factor for factor, words in pairs for word in words.split()}


#: Words of a unit, as a factor to the base of their family (seconds, kilograms, one).
_TIME = _scale(
    (0.001, "ms"),
    (1.0, "s sec secs second seconds seconde secondes"),
    (60.0, "m mn min mins minute minutes"),
    (3600.0, "h hr hrs hour hours heure heures"),
    (86400.0, "day days"),
)
_MASS = _scale(
    (1e-6, "mg"),
    (0.001, "g gram grams gramme grammes"),
    (1.0, "kg kgs kilo kilos kilogram kilograms kilogramme kilogrammes"),
    (1000.0, "t tonne tonnes ton tons"),
    (0.45359237, "lb lbs pound pounds"),
    (0.028349523125, "oz ounce ounces"),
)
_SHARE = _scale((0.01, "% percent pct"))
_FAMILIES = {"s": _TIME, "min": _TIME, "h": _TIME, "kg": _MASS, "ratio": _SHARE}
_FACTOR = {**_TIME, **_MASS, **_SHARE}
_UNIT = "|".join(sorted(map(re.escape, _FACTOR), key=len, reverse=True))

_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?"
#: "3 Oct, 2000 g" is a mass after a day, not a date: a year has no unit.
_YEAR = rf"(?:19|20)\d\d(?!\s*(?:{_UNIT})(?![A-Za-z]))"
_DATE = re.compile(
    rf"\b{_YEAR}-\d\d(?:-\d\d)?\b|\b{_YEAR}/\d\d/\d\d\b|\b\d\d/\d\d/{_YEAR}\b"
    rf"|\b{_DAY} {_MONTH},? {_YEAR}\b|\b{_MONTH} {_DAY},? {_YEAR}\b",
    re.IGNORECASE,
)
_CLOCK = re.compile(r"(?<![\w:])(\d{1,6}):(\d\d)(?::(\d\d))?(?![\w:])")
_PART = re.compile(
    r"(?<![\w.,/])(\d{1,9}(?:\.\d{1,9})?)\s*(?:[a-z]+\s+)?(?:/|out of|in|of|per)\s*(\d{1,9})(?![\w/]|[.,]\d)",
    re.IGNORECASE,
)
#: "arm_5kg": a figure glued to a word still counts when a unit follows it. "EDU-5" does not.
_GLUED = re.compile(rf"(?<=[a-z])[-_]*(?=\d[\d.,]{{0,20}}[\s_-]{{0,3}}(?:{_UNIT})(?![a-z]))", re.IGNORECASE)
_THIN = re.compile(r"(?<![\w.,])\d{1,3}(?:[ '\u2019\u00a0\u2009\u202f]\d{3})+(?!\d)")
_FIGURE = re.compile(r"(?<![\w.,])(?<![A-Za-z]-)(\d+(?:[.,]\d+)*)(?:[\s_-]?\s*(%|[A-Za-z]+))?")
_TO = {"-", "\u2013", "\u2014", "to", "and"}
_PLUS = {"", "and", ",", ", and", "+", "&", "et", "-"}


@dataclass
class _Figure:
    readings: list[tuple[float, int]]  # each way to read the digits, with its number of decimals
    word: str
    gap: str  # the text between the figure before and this one


def _readings(digits: str) -> list[tuple[float, int]]:
    """5,000 is five thousand, or five with three decimals. 1,234.5 can only be read one way."""
    ways = [digits.replace(",", ".")]
    for mark, point in ((",", "."), (".", ",")):
        if re.fullmatch(rf"[1-9]\d{{0,2}}(?:\{mark}\d{{3}})+(?:\{point}\d+)?", digits):
            whole = digits.replace(mark, "").replace(point, ".")
            ways = [whole, *(ways if digits.count(mark) == 1 and point not in digits else [])]
    return [(float(x), len(x.partition(".")[2])) for x in ways if x.count(".") < 2 and len(x) <= 30]


def _figures(text: str) -> list[_Figure]:
    found, end = [], 0
    for match in _FIGURE.finditer(text):
        gap = text[end : match.start()].strip().lower()
        found.append(_Figure(_readings(match[1]), (match[2] or "").lower(), gap))
        end = match.end()
    return found


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _spans(figures: list[_Figure]) -> list[float]:
    """The durations told in several figures: "1 h 49 min", "1 h 49", "49 min and 1 h"."""
    spans: list[float] = []
    total = factor = 0.0
    for one in figures:
        value = one.readings[0][0] if one.readings else 0.0
        if one.word in _TIME:
            joined = factor and one.gap in _PLUS and factor != _TIME[one.word]
            total = (total if joined else 0.0) + value * _TIME[one.word]
            factor = _TIME[one.word]
            spans.append(total)
        else:
            if factor in (60.0, 3600.0) and one.gap == "" and one.word not in _FACTOR:
                spans.append(total + value * factor / 60.0)
            total = factor = 0.0
    return spans


def told(text: str, value: float, unit: str, *, bare: bool = True) -> bool:
    """Whether a text holds a value, in its own unit or in another one of the same family.

    A figure with the unit of something else ("5 min" for a mass) is not the value, and neither is
    a date or the number of an identifier ("EDU-4"). With ``bare`` a figure without a unit counts
    too: "rated 5". Names of a robot or of a version are read without it.
    """
    family = _FAMILIES.get(unit, {})
    target = value * family.get(unit, 1.0)
    text = re.sub(r"per\s+cent\b", "percent", unquote(text), flags=re.IGNORECASE)
    thin = _THIN.sub(lambda m: re.sub(r"\D", "", m[0]), text)
    return any(_told(t, value, target, unit, family, bare) for t in {text, thin})


def _told(text: str, value: float, target: float, unit: str, family: dict[str, float], bare: bool) -> bool:
    text = re.sub(r"(?<![\w.,])\.(?=\d)", "0.", _DATE.sub(" ; ", text))
    if family is _TIME:
        for a, b, c in _CLOCK.findall(text):
            # 1:49 is an hour and 49 minutes, or a minute and 49 seconds
            seconds = 60 * int(a) + int(b)
            if any(_same(x, target) for x in ([60 * seconds + int(c)] if c else [60 * seconds, seconds])):
                return True
    text = _CLOCK.sub(" ; ", text)
    if unit == "ratio" and any(int(b) and _same(float(a) / int(b), value) for a, b in _PART.findall(text)):
        return True
    text = re.sub(r"(\d)(hr|min|mn|h|m)(?=\d)", r"\1 \2 ", _GLUED.sub(" ", text), flags=re.IGNORECASE)
    figures = _figures(text)
    for n, one in enumerate(figures):
        after = figures[n + 1] if n + 1 < len(figures) else None
        words = {one.word}
        if one.word not in _FACTOR and after and (after.gap in _TO or (one.word in _TO and not after.gap)):
            words.add(after.word)  # a range tells its unit once: "1.8-2 h"
        for word in words & family.keys():
            for x, decimals in one.readings:
                margin = 0.5 * 10**-decimals * family[word] if decimals else 0.0
                if _same(x * family[word], target) or abs(x * family[word] - target) < margin:
                    return True
        if bare and one.word not in _FACTOR and any(_same(x, value) for x, _ in one.readings):
            return True
    return family is _TIME and any(_same(x, target) for x in _spans(figures))
