"""The graphs of the weather, hour by hour: the temperature with the rain under it, and the wind.

Each measure has a strip and a scale of its own, one under the other: two scales on one drawing would show a link that is not
there. The hours are the same for all the strips; the nights are gray, and each day begins at a line, with its name.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw

from voicepsm.models import Model, Size
from voicepsm.pictures import FINE, INK, SOFT, WATER, WHITE, _cut, _fitting, _font, png
from voicepsm.weather import Forecast, Hour

WARM, GUSTS = (214, 72, 40), (132, 185, 243)
GRID, FREEZING, NIGHT = (216, 221, 228), (150, 158, 168), (238, 241, 246)
STEPS = (1, 2, 5, 10, 20, 50, 100, 200, 500)  # between two lines of a scale


@dataclass(frozen=True)
class GraphWords:
    """What is written on the drawing, in the phone's language."""

    place: str
    names: tuple[str, ...]  # of what is drawn: "Temperature", "Rain, snow"; or "Wind", "Gusts"
    days: tuple[str, ...]  # "Mon", and the six others


@dataclass(frozen=True)
class Strip:
    lines: tuple[tuple[str, tuple[float | None, ...], tuple[int, int, int]], ...]  # (its name, its values, its color)
    unit: str
    share: float  # of the height that all the strips have
    bars: bool = False  # columns from zero
    zero: bool = True  # the scale begins at zero
    least: float = 1  # the smallest height of the scale: a drizzle is not drawn as a flood
    sign: str = ""  # after the numbers


@lru_cache(maxsize=128)
def temperature(forecast: Forecast, words: GraphWords, model: Model, page: Size) -> bytes:
    """The PNG file of the next hours: the temperature, then the rain and the snow, in water."""
    degrees, rain = words.names
    return _graph(forecast.hours, words, model, page, (
        Strip(((degrees, tuple(h.temperature for h in forecast.hours), WARM),), forecast.unit, 0.66, zero=False, least=8, sign="°"),
        Strip(((rain, tuple(h.rain for h in forecast.hours), WATER),), forecast.rain_unit, 0.34, bars=True,
              least=0.1 if forecast.fahrenheit else 2)))


@lru_cache(maxsize=128)
def wind(forecast: Forecast, words: GraphWords, model: Model, page: Size) -> bytes:
    """The PNG file of the next hours: the wind and its gusts, on the same scale."""
    mean, gusts = words.names
    return _graph(forecast.hours, words, model, page, (
        Strip(((mean, tuple(h.wind for h in forecast.hours), WATER), (gusts, tuple(h.gusts for h in forecast.hours), GUSTS)),
              forecast.wind_unit, 1, least=20),))


def scale(values: Iterable[float | None], *, zero: bool, least: float, most_lines: int) -> list[float]:
    """The numbers of a scale, from the lowest to the highest: round ones, that hold all the values."""
    known = [v for v in values if v is not None] or [0.0]
    low, high = min(known), max(known)
    if zero:
        low = min(0.0, low)
    high = max(high, low + least)
    small = 10.0 ** math.floor(math.log10(least / 2)) if least < 2 else 1.0
    for step in (small * s for s in STEPS):
        first, last = math.floor(round(low / step, 6)), math.ceil(round(high / step, 6))
        if last - first < most_lines:
            break
    return [round(n * step, 6) for n in range(first, last + 1)]


def _number(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".") if value % 1 else str(round(value))


def _graph(hours: Sequence[Hour], words: GraphWords, model: Model, page: Size, strips: Sequence[Strip]) -> bytes:
    width, height = page
    size = max(9, min(15, round(height * 0.06)))
    small, bold = _font(size), _font(size, bold=True)
    line = size * 1.3
    top = max(14, round(height * 0.12))
    room = height - top - line * (1 + len(strips)) - len(strips) * size * 0.55 - 2  # of the strips alone
    # The first column of the rain is not drawn: it fell before the graph begins.
    scales = [scale((v for _name, values, _color in strip.lines for v in values[strip.bars:]), zero=strip.zero, least=strip.least,
                    most_lines=max(2, int(room * strip.share / (size * 1.5)) + 1)) for strip in strips]
    labels = [[f"{_number(n)}{strip.sign}" for n in numbers] for strip, numbers in zip(strips, scales, strict=True)]
    left = 4 + max(small.getlength(label) for some in labels for label in some)
    right = width - 5
    step = (right - left) / max(1, len(hours) - 1)  # from one hour to the next; the rain of an hour is between the two

    fine = Image.new("RGB", (width * FINE, height * FINE), WHITE)
    drawing = ImageDraw.Draw(fine)
    texts: list[tuple] = []  # written last, at the size of the page: sharp letters; the last value is a white edge around them

    def at(*values: float) -> list[float]:
        return [v * FINE for v in values]

    font = _fitting(words.place, top * 0.85, width * 0.95, bold=True, least=11)  # its "y" stays above the names of the lines
    texts.append(((width / 2, top * 0.5), _cut(words.place, font, width * 0.95), font, INK, "mm", 0))
    y = top + 0.0
    for strip, numbers, names in zip(strips, scales, labels, strict=True):
        _names(drawing, texts, strip, left, y + line / 2, small, size)
        high = y + line + size * 0.3
        low = high + room * strip.share
        y = low + size * 0.25

        def on(value: float, low: float = low, high: float = high, numbers: list[float] = numbers) -> float:
            return low - (low - high) * (value - numbers[0]) / (numbers[-1] - numbers[0])

        for index, hour in enumerate(hours):
            if not hour.daylight:
                drawing.rectangle(at(max(left, left + step * (index - 0.5)), high, min(right, left + step * (index + 0.5)), low), fill=NIGHT)
        for index, hour in enumerate(hours):
            if _begins(hours, index):
                drawing.line(at(left + step * index, high, left + step * index, low), fill=GRID, width=FINE)
        for number, name in zip(numbers, names, strict=True):
            dark = number == 0 or strip.bars and number == numbers[0]
            drawing.line(at(left, on(number), right, on(number)), fill=FREEZING if dark else GRID, width=FINE)
            texts.append(((left - 3, on(number)), name, small, SOFT, "rm", 0))
        for _name, values, color in reversed(strip.lines):  # the first one above the others
            if strip.bars:
                for index, value in enumerate(values):
                    if index and value:
                        drawing.rectangle(at(left + step * (index - 1) + 0.5, min(on(value), low - 1), left + step * index - 0.5, low),
                                          fill=color)
            else:
                _line(drawing, [None if v is None else at(left + step * index, on(v)) for index, v in enumerate(values)],
                      color, max(2, round(height / 110)))
        if not strip.bars and len(strip.lines) == 1:
            _extremes(drawing, texts, strip, [left + step * index for index in range(len(hours))], on, (left, right, high, low), bold, size)
    _hours(texts, hours, words.days, left, step, right, y + line / 2, small, bold)

    image = fine.resize(page, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    for place, text, letters, color, anchor, edge in texts:
        draw.text(place, text, font=letters, fill=color, anchor=anchor, stroke_width=edge, stroke_fill=WHITE)
    return png(image, model)


def _names(drawing: ImageDraw.ImageDraw, texts: list[tuple], strip: Strip, x: float, y: float, font, size: int) -> None:
    """Above a strip: the name of what it shows and its unit; with two lines or more, the color of each one before its name."""
    for index, (name, _values, color) in enumerate(strip.lines):
        if len(strip.lines) > 1:
            drawing.line([v * FINE for v in (x, y, x + size, y)], fill=color, width=3 * FINE)
            x += size * 1.3
        text = f"{name} ({strip.unit})" if index == len(strip.lines) - 1 else name
        texts.append(((x, y), text, font, INK, "lm", 0))
        x += font.getlength(text) + size


def _line(drawing: ImageDraw.ImageDraw, points: Sequence[list[float] | None], color: tuple[int, int, int], thick: int) -> None:
    """Through the points; it is cut where a value is not known."""
    piece: list[list[float]] = []
    for point in (*points, None):
        if point is not None:
            piece.append(point)
            continue
        if len(piece) > 1:
            drawing.line([v for p in piece for v in p], fill=color, width=thick * FINE, joint="curve")
        piece = []


def _extremes(drawing: ImageDraw.ImageDraw, texts: list[tuple], strip: Strip, xs: Sequence[float], on, box: tuple[float, float, float, float],
              font, size: int) -> None:
    """The highest and the lowest value of a line: a dot, and the number."""
    left, right, high, low = box
    known = [(value, index) for index, value in enumerate(strip.lines[0][1]) if value is not None]
    if not known:
        return
    highest, lowest = max(known, key=lambda k: k[0]), min(known, key=lambda k: k[0])
    for value, index in (highest, lowest)[:1 if highest[0] == lowest[0] else 2]:
        x, y = xs[index], on(value)
        for radius, color in ((size * 0.45, WHITE), (size * 0.28, strip.lines[0][2])):
            drawing.ellipse([v * FINE for v in (x - radius, y - radius, x + radius, y + radius)], fill=color)
        text = f"{round(value)}{strip.sign}"
        half = font.getlength(text) / 2
        above = y - size * 0.95 > high if (value, index) == highest else y + size * 1.5 > low
        texts.append(((min(max(x, left + half + 2), right - half), y + (-size if above else size)), text, font, INK, "mm", 1))


def _begins(hours: Sequence[Hour], index: int) -> bool:
    """Does a day begin at this hour? Not always at midnight: in Egypt, a clock that changes goes from midnight to one."""
    return hours[index].time.hour == 0 if index == 0 else hours[index].time.date() > hours[index - 1].time.date()


def _hours(texts: list[tuple], hours: Sequence[Hour], days: Sequence[str], left: float, step: float, right: float, y: float, small, bold) -> None:
    """Under the strips: every six hours, or twelve on a small page; a day has its name where it begins."""
    every = 6 if step * 6 > small.getlength("00h") * 1.35 else 12
    taken = 0.0
    for index, hour in enumerate(hours):
        begins = _begins(hours, index)
        if hour.time.hour % every and not begins:
            continue
        text, font = (days[hour.time.weekday()], bold) if begins else (f"{hour.time.hour}h", small)
        x, half = left + step * index, font.getlength(text) / 2
        if begins:  # a day that begins at an edge has its name too
            x = min(max(x, half + 2), right - half)
        if x - half >= taken and x + half <= right:
            texts.append(((x, y), text, font, INK if font is bold else SOFT, "mm", 0))
            taken = x + half + 2
