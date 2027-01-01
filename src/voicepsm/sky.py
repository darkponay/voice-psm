"""The signs of the weather: a sun, a moon, clouds, and what falls from them. Drawn by PSM (drawing.py), as the icons of a house are,
from 18 points in a menu to more than a hundred beside the present temperature.

What falls also has a shape of its own, and not only a color: on a phone in grays, long drops are the rain, short ones the drizzle, and
white flakes the snow.
"""

from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image

from voicepsm.drawing import UNITS, WHITE, YELLOW, Color, Drawing, Shade

SUNBEAM, RAYS = (255, 176, 0), (222, 92, 0)  # the second one where there is no room for an edge
FAIR: Shade = (WHITE, (196, 210, 228))  # the clouds, from fair weather to a storm
CLOSED: Shade = ((214, 220, 228), (150, 160, 174))
RAINY: Shade = ((168, 174, 184), (100, 108, 122))
STORMY: Shade = ((138, 144, 160), (66, 72, 90))
WATER: Shade = ((70, 160, 250), (14, 84, 190))
FLAKE: Shade = (WHITE, (214, 236, 255))
MIST: Shade = ((132, 144, 160), (96, 106, 122))
FLASH: Shade = ((255, 240, 120), (255, 166, 0))
STARS = (60, 90, 170)
SMALL = 24  # below this many points, a drop and a ray have no room for an edge, nor a flake for its arms


def _edge(side: int) -> float:
    """In units: a point on the smallest signs, a little more than two on the large ones."""
    return min(2.25, 1 + max(0, side - UNITS) / 36) * UNITS / side


def _sun(d: Drawing, x: float, y: float, radius: float) -> None:
    near, far = radius * 1.3, radius * 2
    thin = d.side < SMALL and radius < 4
    beams = [("line", x + near * dx, y + near * dy, x + far * dx, y + far * dy, {"wide": 1 if thin else radius * 0.42})
             for dx, dy in ((math.cos(n * math.pi / 4), math.sin(n * math.pi / 4)) for n in range(8))]
    if thin:
        d.over(RAYS, *beams)
    else:
        d.shape(SUNBEAM, *beams)
    d.shape(YELLOW, ("oval", x - radius, y - radius, x + radius, y + radius))
    d.over(WHITE, ("oval", x - radius * 0.62, y - radius * 0.66, x - radius * 0.06, y - radius * 0.2))


def _moon(d: Drawing, x: float, y: float, radius: float, hollow: tuple[float, float] = (0.54, -0.47)) -> None:
    """`hollow`: where the middle of what it lacks is, in radii from its own."""
    (right, down), less = hollow, radius * 0.83
    d.edged(d.without((("oval", x - radius, y - radius, x + radius, y + radius),),
                      (("oval", x + right * radius - less, y + down * radius - less, x + right * radius + less, y + down * radius + less),)),
            YELLOW)


def _star(d: Drawing, light: bool, x: float, y: float, radius: float) -> None:
    """What is behind a cloud."""
    if light:
        _sun(d, x, y, radius)
    else:
        _moon(d, x - 0.4, y, radius * 1.75, hollow=(-0.62, -0.3))  # else the cloud would cut it in two


def _cloud(d: Drawing, left: float, top: float, width: float, color: Shade, shine: Color = WHITE) -> None:
    """10 units high when it is 16 wide."""
    unit = width / 16

    def at(x1: float, y1: float, x2: float, y2: float) -> tuple[float, float, float, float]:
        return left + x1 * unit, top + y1 * unit, left + x2 * unit, top + y2 * unit

    d.shape(color, ("round", *at(0, 4.6, 16, 10), {"radius": 2.7 * unit}), ("oval", *at(2.6, 0, 10.6, 8)), ("oval", *at(8.4, 2, 14.8, 8.4)))
    d.over(shine, ("arc", *at(3.9, 1.3, 9.3, 6.7), {"start": 180, "end": 262, "wide": 1.1 * unit}))


def _drops(d: Drawing, *places: tuple[float, float], long: float) -> None:
    """Each one from its top, on the right, to its bottom."""
    for x, y in places:
        if d.side < SMALL:
            d.over(WATER[1], ("line", x, y, x - long * 0.4, y + long, {"wide": 1.6}) if long > 3 else ("box", x - 2, y, x, y + 2))
            continue
        radius = 0.95
        x0, y0 = x - long * 0.3, y + long - radius  # the middle of its round end; two lines leave it and meet at the top
        toward, side = math.atan2(y - y0, x - x0), math.acos(radius / math.hypot(x - x0, y - y0))
        sides = [value for turn in (toward - side, toward + side) for value in (x0 + radius * math.cos(turn), y0 + radius * math.sin(turn))]
        d.shape(WATER, ("oval", x0 - radius, y0 - radius, x0 + radius, y0 + radius), ("poly", x, y, *sides))


def _flakes(d: Drawing, *places: tuple[float, float], radius: float = 1.9) -> None:
    for x, y in places:
        if d.side < SMALL:
            x, y = math.floor(x) + 0.5, math.floor(y) + 0.5
            d.shape(FLAKE, ("box", x - 1.5, y - 0.5, x + 1.5, y + 0.5), ("box", x - 0.5, y - 1.5, x + 0.5, y + 1.5))
            continue
        arms = ((math.cos(turn) * radius, math.sin(turn) * radius) for turn in (math.pi / 2, math.pi / 6, -math.pi / 6))
        d.shape(FLAKE, *(("line", x - dx, y - dy, x + dx, y + dy, {"wide": 1}) for dx, dy in arms))


def _clear(d: Drawing, light: bool) -> None:
    if light:
        _sun(d, 9, 9, 4)
        return
    _moon(d, 8.6, 9.4, 7)
    for x, y in ((12, 4.5), (15.5, 7.5)):
        d.over(STARS, ("box", x - 0.5, y - 1.5, x + 0.5, y + 1.5), ("box", x - 1.5, y - 0.5, x + 1.5, y + 0.5))


def _partly(d: Drawing, light: bool) -> None:
    _star(d, light, 11.4, 6.6, 2.8)
    _cloud(d, 1, 7.6, 13.6, FAIR)


def _cloudy(d: Drawing, light: bool) -> None:
    _cloud(d, 6, 2, 11, RAINY)
    _cloud(d, 1, 6.4, 14.4, FAIR)


def _fog(d: Drawing, light: bool) -> None:
    _cloud(d, 2, 1, 14, FAIR)
    for y, x1, x2 in ((8.4, 1, 14), (11.4, 4, 17), (14.4, 1, 13)):
        d.shape(MIST, ("round", x1, y, x2, y + 1.6, {"radius": 0.8}), line=WHITE)


def _drizzle(d: Drawing, light: bool) -> None:
    _cloud(d, 1, 1, 16, CLOSED)
    _drops(d, (5, 13), (10, 15), (15, 13), long=2.6)


def _rain(d: Drawing, light: bool) -> None:
    _cloud(d, 1, 1, 16, RAINY)
    _drops(d, (5.2, 12.4), (9.8, 12.4), (14.4, 12.4), long=4.4)


def _showers(d: Drawing, light: bool) -> None:
    _star(d, light, 11.8, 6, 2.5)
    _cloud(d, 1, 5, 12.6, FAIR)
    _drops(d, (4.8, 13.6), (8.8, 13.6), (12.8, 13.6), long=3.6)


def _snow(d: Drawing, light: bool) -> None:
    _cloud(d, 1, 1, 16, FAIR)
    _flakes(d, (2.9, 14.2), (8.9, 15.2), (15, 14.2), radius=1.8)


def _ice(d: Drawing, light: bool) -> None:
    _cloud(d, 1, 1, 16, RAINY)
    _drops(d, (4.4, 12.4), (15.6, 12.4), long=4.4)
    _flakes(d, (8.9, 14.6), radius=2)


def _storm(d: Drawing, light: bool) -> None:
    _cloud(d, 1, 1, 16, STORMY, shine=(200, 206, 220))
    d.shape(FLASH, ("poly", 9.4, 8, 5.6, 13, 8.2, 13, 6.8, 17, 12, 11.4, 9.4, 11.4, 11.6, 8))


SIGNS = {"clear": _clear, "partly": _partly, "cloudy": _cloudy, "fog": _fog, "drizzle": _drizzle, "rain": _rain, "showers": _showers,
         "snow": _snow, "ice": _ice, "storm": _storm}  # the kinds of weather.KINDS


@lru_cache(maxsize=128)
def sign(kind: str, side: int, light: bool = True) -> Image.Image | None:
    """A kind of weather, transparent around the drawing. `light`: by day. None: a kind that is not known."""
    if kind not in SIGNS:
        return None
    drawing = Drawing(side, edge=_edge(side), even=side >= SMALL)
    SIGNS[kind](drawing, light)
    return drawing.image()
