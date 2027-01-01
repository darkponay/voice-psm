"""The graphs of the weather, hour by hour: the temperature with the rain under it, and the wind.

Each measure has a strip and a scale of its own, one under the other: two scales on one drawing would show a link that is not
there. The hours are the same for all the strips; the nights are gray, and each day begins at a line, with its name.

The letters come first, large enough for the phone (models.Model.letters): a small page has fewer lines and fewer hours.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise

from PIL import Image, ImageDraw

from voicepsm.models import Model, Size
from voicepsm.pictures import FINE, INK, SOFT, WATER, WHITE, _capitals, _cut, _font, png, title, title_height
from voicepsm.weather import Forecast, Hour

WARM, GUSTS = (214, 72, 40), (132, 185, 243)
GRID, FREEZING, NIGHT = (216, 221, 228), (150, 158, 168), (238, 241, 246)
STEPS = (1, 2, 5, 10, 20, 50, 100, 200, 500)  # between two lines of a scale
MOST_LINES = 6  # of a scale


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
    fine = Image.new("RGB", (width * FINE, height * FINE), WHITE)
    drawing = ImageDraw.Draw(fine)
    texts: list[tuple] = []  # written last, at the size of the page: sharp letters; the last value is a white edge around them
    size = max(model.letters, min(22, round(height * 0.07)))
    beside = width > 2.6 * height  # a low and wide page: one strip beside the other
    columns = [[strip] for strip in strips] if beside else [strips]
    for index, column in enumerate(columns):
        span = (width * index / len(columns), width * (index + 1) / len(columns))
        _column(drawing, texts, hours, words.days, column, span, (title_height(page, model.letters), height), size, model.letters)
    image = fine.resize(page, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    title(draw, words.place, page, model.letters)
    for place, text, letters, color, anchor, edge in texts:
        draw.text(place, text, font=letters, fill=color, anchor=anchor, stroke_width=edge, stroke_fill=WHITE)
    return png(image, model)


def _column(drawing: ImageDraw.ImageDraw, texts: list[tuple], hours: Sequence[Hour], days: Sequence[str], strips: Sequence[Strip],
            span: tuple[float, float], heights: tuple[int, int], size: int, least: int) -> None:
    """The strips, one under the other, and the hours under them. `size`: of the letters; `least`: the smallest ones."""
    (start, stop), (top, bottom) = span, heights
    small, bold = _font(size), _font(size, bold=True)
    capital = _capitals(bold)
    line = size * 1.05  # of the names above a strip
    gaps = [size * (0.55 if len(strip.lines) > 1 else 0.3) for strip in strips]  # a legend may stand above the numbers of the scale
    between = size * 0.3  # under a strip: the lowest number of its scale goes half a line under it
    foot = bottom - round(size * 0.25) - 1  # where the hours stand: a "j" goes under it
    room = foot - capital - 3 - top - line * len(strips) - sum(gaps) - between * (len(strips) - 1)  # of the strips alone
    shares = [strip.share / sum(other.share for other in strips) for strip in strips]
    # The first column of the rain is not drawn: it fell before the graph begins.
    scales = [scale((v for _name, values, _color in strip.lines for v in values[strip.bars:]), zero=strip.zero, least=strip.least,
                    most_lines=_most_lines(room * share / capital, strip.zero))
              for strip, share in zip(strips, shares, strict=True)]
    labels = [[f"{_number(n)}{strip.sign}" for n in numbers] for strip, numbers in zip(strips, scales, strict=True)]
    left = start + 5 + math.ceil(max(small.getlength(label) for some in labels for label in some))
    right = stop - max(5, round(size * 0.45) + 1)  # the last value may have a dot
    step = (right - left) / max(1, len(hours) - 1)  # from one hour to the next; the rain of an hour is between the two

    def at(*values: float) -> list[float]:
        return [v * FINE for v in values]

    y = top + 0.0
    for strip, share, gap, numbers, names in zip(strips, shares, gaps, scales, labels, strict=True):
        _names(drawing, texts, strip, (start + 3, left, stop - 3), y + line / 2, size, least)
        high = y + line + gap
        low = high + room * share
        y = low + between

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
            texts.append(((round(left) - 3, round(on(number) + capital / 2)), name, small, SOFT, "rs", 0))
        for _name, values, color in reversed(strip.lines):  # the first one above the others
            if strip.bars:
                for index, value in enumerate(values):
                    if index and value:
                        drawing.rectangle(at(left + step * (index - 1) + 0.5, min(on(value), low - 1), left + step * index - 0.5, low),
                                          fill=color)
            else:
                _line(drawing, [None if v is None else at(left + step * index, on(v)) for index, v in enumerate(values)],
                      color, max(2, round(bottom / 100)))
        if not strip.bars and len(strip.lines) == 1:
            _extremes(drawing, texts, strip, [left + step * index for index in range(len(hours))], on, (left, right, high, low), bold)
    _hours(texts, hours, days, left, step, stop - 2, foot, small, bold)


def _most_lines(high: float, zero: bool) -> int:
    """Of a scale, in a strip as high as so many numbers. They are close together rather than fewer than four; a scale that may go
    above and under zero has three at least."""
    close, clear = int(high / 1.45) + 1, int(high / 1.9) + 1
    return min(MOST_LINES, max(2 if zero else 3, min(4, close), clear))


def _names(drawing: ImageDraw.ImageDraw, texts: list[tuple], strip: Strip, places: tuple[float, float, float], y: float, size: int,
           least: int) -> None:
    """Above a strip: the name of what it shows and its unit; with two lines or more, the color of each one before its name. They begin
    with the strip, or before it when they are long. `places`: the first one that they may take, the one of the strip, the last one."""
    first, left, right = places
    names = [name for name, _values, _color in strip.lines]
    names[-1] += f" ({strip.unit})"
    apart = 1.3 * len(names) + 0.8 * (len(names) - 1) if len(names) > 1 else 0  # the colors and what is between the names, in letters
    while size > least and _font(size).getlength("".join(names)) + apart * size > right - first:
        size -= 1
    font, mark = _font(size), size * 1.3 if len(names) > 1 else 0
    x = min(left, max(first, right - font.getlength("".join(names)) - apart * size))
    for name, (_name, _values, color) in zip(names, strip.lines, strict=True):
        if mark:
            drawing.line([v * FINE for v in (x, y, x + size, y)], fill=color, width=3 * FINE)
            x += mark
        texts.append(((round(x), round(y + _capitals(font) / 2)), _cut(name, font, right - x), font, INK, "ls", 0))
        x += font.getlength(name) + size * 0.8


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
              font) -> None:
    """The highest and the lowest value of a line: a dot, and the number where it hides the least of the line."""
    left, right, high, low = box
    _name, values, color = strip.lines[0]
    known = [(value, index) for index, value in enumerate(values) if value is not None]
    if not known:
        return
    size, tall = font.size, _capitals(font)
    points = [(xs[index], on(value)) for value, index in known]
    line = [(x1 + (x2 - x1) * part / 8, y1 + (y2 - y1) * part / 8) for (x1, y1), (x2, y2) in pairwise(points) for part in range(8)]
    highest, lowest = max(known, key=lambda k: k[0]), min(known, key=lambda k: k[0])
    marked = (highest, lowest)[:1 if highest[0] == lowest[0] else 2]
    line += [(xs[index], on(value)) for value, index in marked] * 20  # a number never hides the other dot if it can stand elsewhere
    taken: list[tuple[float, float, float, float]] = []
    for value, index in marked:
        x, y = xs[index], on(value)
        for radius, paint in ((size * 0.45, WHITE), (size * 0.28, color)):
            drawing.ellipse([v * FINE for v in (x - radius, y - radius, x + radius, y + radius)], fill=paint)
        text = f"{round(value)}{strip.sign}"
        wide, away = font.getlength(text), size * 0.5
        above, below, level = y - away, y + away + tall, min(max(y + tall / 2, high + tall), low)
        middle = min(max(x - wide / 2, left + 3), right - wide)
        outside = (above, below) if (value, index) == highest else (below, above)
        best = None
        for start, base in ((middle, outside[0]), (x + away + 1, level), (x - away - 1 - wide, level), (middle, outside[1])):
            if start < left + 2 or start + wide > right + 1 or base - tall < high or base > low:
                continue
            place = (start - 2, base - tall - 2, start + wide + 2, base + 2)
            if any(place[0] < other[2] and other[0] < place[2] and place[1] < other[3] and other[1] < place[3] for other in taken):
                continue
            hidden = sum(place[0] <= px <= place[2] and place[1] <= py <= place[3] for px, py in line)
            if best is None or hidden < best[0]:
                best = (hidden, start, base, place)
        if best:
            _hidden, start, base, place = best
            taken.append(place)
            texts.append(((round(start), round(base)), text, font, INK, "ls", 1))


def _begins(hours: Sequence[Hour], index: int) -> bool:
    """Does a day begin at this hour? Not always at midnight: in Egypt, a clock that changes goes from midnight to one."""
    return hours[index].time.hour == 0 if index == 0 else hours[index].time.date() > hours[index - 1].time.date()


def _hours(texts: list[tuple], hours: Sequence[Hour], days: Sequence[str], left: float, step: float, right: float, y: float, small, bold) -> None:
    """Under the strips: every six hours, or twelve on a small page; a day has its name where it begins. `right`: of the page."""
    every = 6 if step * 6 > small.getlength("00h") * 1.35 else 12
    taken = left  # the numbers of the scale are before it
    for index, hour in enumerate(hours):
        begins = _begins(hours, index)
        if hour.time.hour % every and not begins:
            continue
        text, font = (days[hour.time.weekday()], bold) if begins else (f"{hour.time.hour}h", small)
        long = font.getlength(text)
        start = left + step * index - long / 2
        if begins:  # a day that begins at an edge has its name too
            start = min(max(start, taken), right - long)
        if start >= taken and start + long <= right:
            texts.append(((round(start), round(y)), text, font, INK if font is bold else SOFT, "ls", 0))
            taken = start + long + small.size * 0.2
