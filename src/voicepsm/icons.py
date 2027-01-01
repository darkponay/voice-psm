"""The icons of a house: its rooms, its scenes, its devices. Drawn by PSM (drawing.py), at the size that a phone shows.

A device has an icon for each state: on, off, and "lost" when nobody knows it: pale, with a red cross. On and off also differ as light
and dark, for the phones in grays. A scene has a check mark when Home Assistant knows that it is the active one.
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Callable
from functools import lru_cache

from voicepsm.drawing import (
    BLACK,
    BLUE,
    BROWN,
    DARK,
    GRAY,
    GREEN,
    NIGHT,
    ORANGE,
    PAPER,
    RED,
    UNITS,
    WHITE,
    YELLOW,
    Drawing,
)

LARGE = 36  # the other size: see models.Model.icon_side
ON, OFF, LOST, ACTIVE = "on", "off", "lost", "active"
STATES = ("", ON, OFF, LOST, ACTIVE)  # "": of a room, of a scene, of a sensor

RAYS = (222, 92, 0)  # around a light that is on: seen in four grays too
SKY = ((150, 215, 255), (30, 110, 215))  # a screen that is on, water
SUNBEAM = (255, 176, 0)
ICE = ((235, 248, 255), (130, 190, 250))


def _light(lit: bool) -> tuple:
    return YELLOW if lit else BLUE


# ----- the devices: (the drawing, is it on?) ---------------------------------------------------------------------------


def _bulb(d: Drawing, lit: bool) -> None:
    if lit:
        d.over(RAYS, ("box", 8.5, 0, 9.5, 1), ("line", 2.2, 2.2, 3.4, 3.4), ("line", 15.8, 2.2, 14.6, 3.4), ("box", 0.4, 7, 2, 8),
               ("box", 16, 7, 17.6, 8))
    d.shape(_light(lit), ("oval", 4, 2, 14, 12), ("box", 7, 10, 11, 13))
    d.shape(GRAY, ("box", 7, 13, 11, 16)).over(BLACK, ("box", 7, 14, 11, 14.6)).over(WHITE, ("oval", 6, 4, 8, 6.6))


def _ceiling(d: Drawing, lit: bool) -> None:
    d.over(BLACK, ("box", 8.5, 0, 9.5, 5)).shape(_light(lit), ("poly", 7, 4, 11, 4, 16, 10, 2, 10))
    d.over(WHITE, ("line", 7.3, 5.3, 4.4, 8.8, {"wide": 0.9}))
    d.shape(_light(lit) if lit else PAPER, ("poly", 7, 11, 11, 11, 10, 13, 8, 13))
    if lit:
        d.over(RAYS, ("box", 8.5, 14.6, 9.5, 17.4), ("line", 5.2, 13, 3.6, 15.8, {"wide": 1.1}), ("line", 12.8, 13, 14.4, 15.8, {"wide": 1.1}))


def _floor_lamp(d: Drawing, lit: bool) -> None:
    d.shape(_light(lit), ("poly", 6, 1, 12, 1, 14, 7, 4, 7)).over(WHITE, ("line", 7, 2, 5.6, 6, {"wide": 0.9}))
    d.over(BLACK, ("box", 8.3, 8, 9.7, 15)).shape(GRAY, ("round", 6, 15, 12, 17, {"radius": 0.6}))
    if lit:
        d.over(RAYS, ("line", 4, 9.2, 2.4, 11.6, {"wide": 1.1}), ("line", 14, 9.2, 15.6, 11.6, {"wide": 1.1}), ("box", 5.7, 9.3, 6.7, 11.6),
               ("box", 11.3, 9.3, 12.3, 11.6))


def _table_lamp(d: Drawing, lit: bool) -> None:
    d.shape(_light(lit), ("poly", 6, 1, 12, 1, 15, 8, 3, 8)).over(WHITE, ("line", 7, 2.2, 5, 6.8, {"wide": 0.9}))
    d.shape(BROWN, ("oval", 6, 9, 12, 15), ("box", 6, 15, 12, 17))
    if lit:
        d.over(RAYS, ("line", 3.8, 10, 2.4, 12.4, {"wide": 1.1}), ("line", 14.2, 10, 15.6, 12.4, {"wide": 1.1}))


def _outlet(d: Drawing, lit: bool) -> None:
    d.shape(PAPER if lit else GRAY, ("round", 2, 2, 16, 16, {"radius": 2}))
    d.shape(((235, 248, 255), (150, 208, 255)) if lit else DARK, ("oval", 4, 4, 14, 14), edge=0.8)
    d.over(BLACK, ("oval", 6, 8, 8, 10), ("oval", 10, 8, 12, 10), ("box", 8.5, 5, 9.5, 6.4))


def _television(d: Drawing, lit: bool) -> None:
    d.shape(GRAY, ("round", 1, 2, 17, 13, {"radius": 0.8})).shape(SKY if lit else ((88, 96, 108), (44, 50, 60)), ("box", 3, 4, 15, 11), edge=0.7)
    d.over(WHITE, ("poly", 4, 4.6, 8, 4.6, 5.6, 8.6, 4, 8.6, {"cover": 190 if lit else 70}))
    d.shape(GRAY, ("box", 5, 15, 13, 16.6)).over(BLACK, ("box", 8, 13, 10, 15))


def _fan(d: Drawing, lit: bool) -> None:
    for turn in (90, 210, 330):
        angle = math.radians(turn + (20 if lit else 0))
        blade = [value for far, aside in ((1.5, 0), (4.5, 0.62), (7.4, 0.5), (8, 0.12), (7.2, -0.2), (4, -0.1))
                 for value in (9 + far * math.cos(angle + aside), 9 - far * math.sin(angle + aside))]
        d.shape(ICE if lit else DARK, ("poly", *blade))
    d.shape(YELLOW if lit else PAPER, ("oval", 7, 7, 11, 11), edge=0.9)


def _switch(d: Drawing, lit: bool) -> None:
    d.shape(PAPER, ("round", 3, 1, 15, 17, {"radius": 1.5}))
    d.shape(((205, 255, 205), (70, 205, 105)) if lit else DARK, ("box", 6, 4, 12, 14), edge=0.9).over(BLACK, ("box", 6, 8.6, 12, 9.4))
    if lit:
        d.over(BLACK, ("box", 8.4, 5, 9.6, 7.8))
    else:
        d.over(WHITE, ("arc", 7.3, 9.9, 10.7, 13.3, {"start": 0, "end": 360, "wide": 1}))


def _thermometer(d: Drawing, lit: bool) -> None:
    d.shape(PAPER, ("round", 7, 1, 11, 13, {"radius": 2}), ("oval", 5, 9, 13, 17))
    d.over(RED, ("oval", 6, 10, 12, 16), ("box", 8.2, 4.6, 9.8, 12)).over((255, 230, 230), ("oval", 7.2, 11.2, 8.8, 12.8))
    d.over(BLACK, ("box", 13, 3, 15, 3.8), ("box", 13, 5.4, 14.2, 6.2), ("box", 13, 7.8, 15, 8.6))


def _drop(d: Drawing, lit: bool) -> None:
    d.shape(((170, 220, 255), (30, 110, 215)), ("poly", 9, 1, 13.9, 8.6, 4.1, 8.6), ("oval", 3.4, 5.8, 14.6, 17))
    d.over(WHITE, ("arc", 5.2, 7.6, 12.6, 15, {"start": 130, "end": 200, "wide": 1.3}))


# ----- the scenes -----------------------------------------------------------------------------------------------------


def _palette(d: Drawing, lit: bool) -> None:
    d.edged(d.without((("oval", 1, 2, 17, 16),), (("oval", 9.6, 10.4, 13.4, 13.6), ("poly", 11, 12, 18, 12.6, 18, 18, 12, 18))),
            ((250, 222, 176), (214, 160, 96)))
    for x, y, color in ((3, 8.2, (40, 120, 230)), (4.6, 4.4, (20, 160, 80)), (8.6, 3, (255, 205, 0)), (12.4, 5.2, (235, 50, 40))):
        d.over(color, ("oval", x, y, x + 2.9, y + 2.9))


def _rays(d: Drawing, x: float, y: float, near: float, far: float, ends: tuple[tuple[float, float], ...]) -> None:
    """Of a sun: the black edge of all of them first."""
    for color, more, wide in ((BLACK, 0.9, 3.2), (SUNBEAM, 0, 1.9)):
        d.over(color, *(("line", x + near * dx, y + near * dy, x + (far + more) * dx, y + (far + more) * dy, {"wide": wide}) for dx, dy in ends))


def _sun(d: Drawing, lit: bool) -> None:
    _rays(d, 9, 9, 5, 8, tuple((math.cos(n * math.pi / 4), math.sin(n * math.pi / 4)) for n in range(8)))
    d.shape(YELLOW, ("oval", 5, 5, 13, 13)).over(WHITE, ("oval", 6.4, 6.4, 8.6, 8.2))


def _dimmed(d: Drawing, lit: bool) -> None:
    glass = (("oval", 4, 2, 14, 12), ("box", 7, 10, 11, 13))
    d.shape(NIGHT, *glass).fill(d.within(glass, (("box", 0, 8, 18, 13),)), ORANGE)
    d.shape(GRAY, ("box", 7, 13, 11, 16)).over(BLACK, ("box", 7, 14, 11, 14.6)).over((220, 228, 245), ("oval", 6, 4, 7.8, 6))


def _sunrise(d: Drawing, lit: bool) -> None:
    _rays(d, 9, 11, 6, 8.4, ((-0.9, -0.4), (-0.5, -0.87), (0, -1), (0.5, -0.87), (0.9, -0.4)))
    d.edged(d.within((("oval", 4, 6, 14, 16),), (("box", 0, 0, 18, 12),)), YELLOW)
    d.shape(((150, 205, 120), (60, 140, 60)), ("box", 1, 13, 17, 16))


def _moon(d: Drawing, lit: bool) -> None:
    d.edged(d.without((("oval", 2, 2, 16, 16),), (("oval", 7, 0, 18.5, 11.5),)), YELLOW)
    for x, y in ((11.5, 4.5), (15, 7.5)):
        d.over((60, 90, 170), ("box", x - 0.5, y - 1.5, x + 0.5, y + 1.5), ("box", x - 1.5, y - 0.5, x + 1.5, y + 0.5))


def _movie(d: Drawing, lit: bool) -> None:
    d.shape(NIGHT, ("box", 2, 8, 16, 16)).shape(PAPER, ("poly", 1.6, 4.4, 15.4, 1.2, 16, 3.8, 2.2, 7))
    for x in (3.4, 7.6, 11.8):
        up = (x - 2) * 0.23
        d.over(BLACK, ("poly", x, 6.8 - up, x + 2, 6.3 - up, x + 1.2, 3.6 - up, x - 0.8, 4.1 - up))
    d.over(WHITE, ("poly", 7.2, 9.6, 7.2, 14.4, 11.6, 12))


def _book(d: Drawing, lit: bool) -> None:
    d.shape(BROWN, ("box", 1, 4, 17, 16))
    d.shape(PAPER, ("poly", 2, 3, 7, 2, 9, 3.6, 11, 2, 16, 3, 16, 14, 11, 13, 9, 14.6, 7, 13, 2, 14), edge=0.8)
    d.over(BLACK, ("box", 8.6, 3.6, 9.4, 14.4))
    for y in (5.5, 7.7, 9.9):
        d.over((90, 120, 170), ("box", 3.4, y, 7.4, y + 0.9), ("box", 10.6, y, 14.6, y + 0.9))


def _plate(d: Drawing, lit: bool) -> None:
    d.shape(PAPER, ("oval", 4, 4, 14, 14))
    d.shape(((235, 240, 248), (205, 216, 230)), ("oval", 6.4, 6.4, 11.6, 11.6), edge=0.5, line=(120, 140, 170))
    d.over(BLACK, ("box", 0, 2, 3.4, 8), ("box", 1, 7, 2.4, 17), ("round", 15, 1, 17.6, 10, {"radius": 1}), ("box", 15.6, 9, 17, 17))
    d.over((214, 222, 232), ("box", 0.6, 2.4, 1.1, 6), ("box", 1.5, 2.4, 2, 6), ("box", 2.4, 2.4, 2.9, 6))


def _sofa(d: Drawing, lit: bool) -> None:
    for shape in (("round", 4, 3, 14, 10, {"radius": 1.5}), ("round", 4, 9, 14, 14, {"radius": 0.6}),
                  ("round", 1, 7, 4, 15, {"radius": 1.2}), ("round", 14, 7, 17, 15, {"radius": 1.2})):
        d.shape(ORANGE, shape)
    d.over(BLACK, ("box", 8.6, 4, 9.4, 9), ("box", 2, 15, 4, 17), ("box", 14, 15, 16, 17))


def _balloons(d: Drawing, lit: bool) -> None:
    d.shape(((255, 150, 190), (214, 30, 110)), ("oval", 1, 1, 9, 10)).shape(SKY, ("oval", 8, 3, 16, 12))
    d.over(WHITE, ("oval", 3, 2.8, 4.8, 5), ("oval", 10, 4.8, 11.8, 7))
    d.over(BLACK, ("line", 5, 11, 8.5, 17.4, {"wide": 0.9}), ("line", 12, 13, 8.8, 17.4, {"wide": 0.9}))


def _off(d: Drawing, lit: bool) -> None:
    d.shape(RED, ("oval", 1, 1, 17, 17))
    d.over(WHITE, ("arc", 4.6, 4.8, 13.4, 13.6, {"start": -50, "end": 230, "wide": 1.7}), ("round", 8.1, 3.4, 9.9, 9, {"radius": 0.2}))


# ----- the rooms ------------------------------------------------------------------------------------------------------


def _house(d: Drawing, lit: bool) -> None:
    d.shape(PAPER, ("box", 4, 8, 14, 16)).shape(RED, ("poly", 9, 1, 17, 8.6, 1, 8.6)).shape(BROWN, ("box", 8, 11, 11, 16), edge=0.6)


def _pot(d: Drawing, lit: bool) -> None:
    d.shape(GRAY, ("round", 3, 8, 15, 16, {"radius": 1.6})).shape(BLUE, ("round", 2, 6, 16, 8, {"radius": 0.6}), edge=0.9)
    d.shape(NIGHT, ("box", 8, 3.6, 10, 5), edge=0.7)
    d.over(BLACK, ("box", 0, 9, 2, 11), ("box", 16, 9, 18, 11)).over(WHITE, ("box", 4.4, 9.4, 5.6, 14))


def _bed(d: Drawing, lit: bool) -> None:
    d.shape(BROWN, ("box", 1, 3, 3, 16), ("box", 15, 9, 17, 16)).shape(BLUE, ("box", 3, 9, 15, 13))
    d.shape(PAPER, ("round", 4, 6, 9, 9, {"radius": 0.8}), edge=0.8).over(WHITE, ("box", 10, 9.4, 14.6, 10.4))


def _bath(d: Drawing, lit: bool) -> None:
    d.shape(PAPER, ("poly", 2, 9, 16, 9, 14.6, 15, 3.4, 15)).shape(PAPER, ("box", 1, 8, 17, 9.4), edge=0.8)
    d.over(BLACK, ("box", 4, 15, 6, 17.4), ("box", 12, 15, 14, 17.4))
    d.over(BLACK, ("arc", 2.2, 0.8, 7.4, 6, {"start": 180, "end": 350, "wide": 1.5}), ("box", 2.2, 3.2, 3.7, 8))
    d.over((30, 120, 225), ("box", 6, 4.4, 7, 5.6), ("box", 7.6, 5.2, 8.6, 6.6), ("box", 5.4, 6, 6.4, 7.2))


def _desk(d: Drawing, lit: bool) -> None:
    d.shape(GRAY, ("round", 4, 1, 14, 9, {"radius": 0.6})).shape(SKY, ("box", 5.4, 2.4, 12.6, 7.6), edge=0.5)
    d.over(BLACK, ("box", 8, 9, 10, 11)).shape(BROWN, ("box", 1, 11, 17, 13))
    d.shape(BROWN, ("box", 2, 13, 4, 17), ("box", 14, 13, 16, 17), edge=0.8)


def _tree(d: Drawing, lit: bool) -> None:
    d.shape(BROWN, ("box", 8, 11, 10, 17))
    d.shape(((150, 215, 110), (36, 128, 50)), ("oval", 2, 4, 10, 12), ("oval", 8, 4, 16, 12), ("oval", 4.6, 1, 13.4, 9))
    d.over((215, 245, 190), ("oval", 6, 2.6, 8.4, 4.8))


def _door(d: Drawing, lit: bool) -> None:
    d.shape(GRAY, ("box", 3, 1, 15, 17)).shape(BROWN, ("box", 5, 3, 13, 17), edge=0.8)
    d.shape(YELLOW, ("oval", 10.4, 9, 12.4, 11), edge=0.5).over((245, 205, 150), ("box", 6.2, 4.4, 9.4, 8))


def _car(d: Drawing, lit: bool) -> None:
    d.shape(BLUE, ("poly", 5, 4, 13, 4, 15, 9, 3, 9), ("round", 1, 8, 17, 14, {"radius": 1}))
    d.over((40, 60, 96), ("poly", 5.8, 5, 12.2, 5, 13.4, 8.4, 4.6, 8.4)).over(BLACK, ("box", 2, 14, 5, 17), ("box", 13, 14, 16, 17))
    d.over((255, 220, 90), ("box", 2.2, 9.8, 4.6, 11.6), ("box", 13.4, 9.8, 15.8, 11.6))


Draws = Callable[[Drawing, bool], None]
# The key of each icon, its name on the pages, its drawing.
DEVICES: dict[str, tuple[str, Draws]] = {
    "bulb": ("Bulb", _bulb), "ceiling": ("Ceiling Light", _ceiling), "floor": ("Floor Lamp", _floor_lamp),
    "table": ("Table Lamp", _table_lamp), "outlet": ("Outlet", _outlet), "tv": ("Television", _television), "fan": ("Fan", _fan),
    "switch": ("Switch", _switch), "temperature": ("Temperature", _thermometer), "humidity": ("Humidity", _drop)}
SCENES: dict[str, tuple[str, Draws]] = {
    "scene": ("Scene", _palette), "bright": ("Bright", _sun), "dimmed": ("Dimmed", _dimmed), "morning": ("Morning", _sunrise),
    "night": ("Night", _moon), "movie": ("Movie", _movie), "reading": ("Reading", _book), "meal": ("Meal", _plate),
    "relax": ("Relax", _sofa), "party": ("Party", _balloons), "off": ("Off", _off)}
ROOMS: dict[str, tuple[str, Draws]] = {
    "room": ("Room", _house), "living": ("Living Room", _sofa), "kitchen": ("Kitchen", _pot), "dining": ("Dining Room", _plate),
    "bedroom": ("Bedroom", _bed), "bathroom": ("Bathroom", _bath), "office": ("Office", _desk), "entrance": ("Entrance", _door),
    "garden": ("Garden", _tree), "garage": ("Garage", _car)}
ALL = {**DEVICES, **SCENES, **ROOMS}
MEASURES = ("temperature", "humidity")  # they are neither on nor off
RUNNING = ("outlet", "tv", "fan")  # on, they also have a green sign


def _sign(d: Drawing, state: str) -> None:
    """At the bottom, on the right, as on the phones' own icons."""
    if state == LOST:
        down = (("box", 11 + n, 11 + n, 13 + n, 12 + n) for n in range(6))
        up = (("box", 16 - n, 11 + n, 18 - n, 12 + n) for n in range(6))
        d.over((214, 16, 16), *((name, min(x, 16), y, min(x, 16) + 2, y2) for name, x, y, _x2, y2 in (*down, *up)))
    elif state == ON:
        d.shape(GREEN, ("oval", 11, 11, 17, 17)).over(WHITE, ("poly", 13.1, 12.2, 13.1, 15.8, 16, 14))
    elif state == ACTIVE:
        d.shape(GREEN, ("oval", 9.6, 9.6, 17, 17)).over(WHITE, ("line", 11.2, 13.4, 12.9, 15, 15.5, 11.7, {"wide": 1.3}))


def key_of(name: str, state: str = "", side: int = UNITS) -> str:
    """How an address names an icon: "bulb.on.18"."""
    return f"{name}.{state}.{side}"


@lru_cache(maxsize=256)
def icon(key: str) -> bytes | None:
    """The PNG file of a key, transparent around the drawing. None: there is no such icon."""
    found = re.fullmatch(r"([a-z]{1,12})\.([a-z]{0,6})\.([0-9]{2})", key)
    if not found or found[1] not in ALL or found[2] not in STATES or int(found[3]) not in (UNITS, LARGE):
        return None
    name, state, drawing = found[1], found[2], Drawing(int(found[3]))
    ALL[name][1](drawing, state == ON)
    if state == LOST:
        _sign(drawing.pale(), state)
    elif state == ACTIVE or state == ON and name in RUNNING:
        _sign(drawing, state)
    out = io.BytesIO()
    drawing.image().save(out, "PNG", optimize=True)
    return out.getvalue()
