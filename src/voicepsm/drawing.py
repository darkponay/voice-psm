"""How PSM draws its icons and the signs of the weather: in the manner of the phones' own icons, with a black edge, a color that goes
from light to dark, and a white reflection. They are PSM's own drawings: no file of Cisco's.

Everything is drawn on a grid of 18 x 18 units, the size of a phone's icon, and made at the size that is asked for. A shape is a
name, its measures in units, and its options, if it has any:

    ("box", left, top, right, bottom)        ("round", left, top, right, bottom, {"radius": 1})
    ("oval", left, top, right, bottom)       ("poly", x1, y1, x2, y2, x3, y3...)
    ("line", x1, y1, x2, y2..., {"wide": 1})
    ("arc", left, top, right, bottom, {"start": 0, "end": 360, "wide": 1})      in degrees, clockwise from the right

With {"cover": 128}, a shape is half transparent.
"""

from __future__ import annotations

import math
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

Color = tuple[int, int, int]
Shade = tuple[Color, Color]  # at the top of a shape, at its bottom

UNITS = 18
TURNS = 24  # directions in which a shape is moved to make an even edge around it
BLACK, WHITE = (0, 0, 0), (255, 255, 255)
BLUE: Shade = ((198, 224, 255), (104, 154, 222))
YELLOW: Shade = ((255, 250, 170), (255, 186, 20))
GRAY: Shade = ((236, 236, 236), (164, 168, 174))
PAPER: Shade = (WHITE, (214, 222, 232))
RED: Shade = ((255, 120, 100), (206, 20, 20))
GREEN: Shade = ((90, 205, 120), (10, 128, 62))
BROWN: Shade = ((222, 170, 110), (150, 92, 40))
NIGHT: Shade = ((92, 108, 140), (40, 50, 76))
ORANGE: Shade = ((255, 205, 110), (240, 120, 10))
DARK: Shade = ((168, 172, 180), (104, 110, 120))  # of what is off: seen in four grays too


class Drawing:
    def __init__(self, side: int = UNITS, edge: float = 1, even: bool = False) -> None:
        """`side`: of the picture, in points. `edge`: how wide the black edge of the shapes is, in units: a large picture wants a
        finer one. `even`: it is as wide on a slope as elsewhere, which is seen on a large picture; else its corners are square."""
        self.side, self.edge, self.even = side, edge, even
        self.fine = max(8, math.ceil(4 * side / UNITS))  # points of the drawing for a unit: it is reduced at the end
        self.picture = Image.new("RGBA", (UNITS * self.fine,) * 2, (0, 0, 0, 0))

    def mask(self, *shapes: tuple) -> Image.Image:
        """Where these shapes are."""
        mask = Image.new("L", self.picture.size, 0)
        draw = ImageDraw.Draw(mask)
        for name, *measures in shapes:
            options: dict[str, Any] = measures.pop() if isinstance(measures[-1], dict) else {}
            at = [value * self.fine for value in measures]
            full = [*at[:2], *(value - 1 for value in at[2:])]  # Pillow draws the last point too
            cover, wide = options.get("cover", 255), round(options.get("wide", 1) * self.fine)
            if name == "box":
                draw.rectangle(full, fill=cover)
            elif name == "round":
                draw.rounded_rectangle(full, options.get("radius", 1) * self.fine, fill=cover)
            elif name == "oval":
                draw.ellipse(full, fill=cover)
            elif name == "poly":
                draw.polygon(at, fill=cover)
            elif name == "line":
                draw.line(at, fill=cover, width=wide, joint="curve")
            elif name == "arc":
                draw.arc(at, options["start"], options["end"], fill=cover, width=wide)
            else:
                raise ValueError(name)
        return mask

    def without(self, shapes: tuple[tuple, ...], hollow: tuple[tuple, ...]) -> Image.Image:
        """Where the first ones are and the others are not: a moon, the hole of a palette."""
        return ImageChops.subtract(self.mask(*shapes), self.mask(*hollow))

    def within(self, shapes: tuple[tuple, ...], other: tuple[tuple, ...]) -> Image.Image:
        """Where both are: the half of a sun above the ground."""
        return ImageChops.multiply(self.mask(*shapes), self.mask(*other))

    def fill(self, mask: Image.Image, color: Color | Shade) -> Drawing:
        """One color, or a shade from the top of the mask to its bottom."""
        box = mask.getbbox()
        if box is None:
            return self
        light, dark = color if isinstance(color[0], tuple) else (color, color)
        down = Image.new("L", mask.size, 0)
        down.paste(Image.linear_gradient("L").resize((mask.width, max(1, box[3] - box[1]))), (0, box[1]))
        painted = Image.composite(Image.new("RGB", mask.size, dark), Image.new("RGB", mask.size, light), down).convert("RGBA")
        painted.putalpha(mask)
        self.picture.alpha_composite(painted)
        return self

    def edged(self, mask: Image.Image, color: Color | Shade, *, edge: float | None = None, line: Color = BLACK) -> Drawing:
        """The same, with an edge around it."""
        around, wide = mask, (self.edge if edge is None else edge * self.edge) * self.fine
        if self.even:
            for turn in range(TURNS):
                moved = Image.new("L", mask.size, 0)
                moved.paste(mask, (round(wide * math.cos(turn * math.tau / TURNS)), round(wide * math.sin(turn * math.tau / TURNS))))
                around = ImageChops.lighter(around, moved)
        else:
            for _ in range(round(wide)):
                around = around.filter(ImageFilter.MaxFilter(3))
        return self.fill(around, line).fill(mask, color)

    def shape(self, color: Color | Shade, *shapes: tuple, edge: float | None = None, line: Color = BLACK) -> Drawing:
        """Shapes with an edge around all of them together."""
        return self.edged(self.mask(*shapes), color, edge=edge, line=line)

    def over(self, color: Color | Shade, *shapes: tuple) -> Drawing:
        """Shapes without an edge: a reflection, a detail."""
        return self.fill(self.mask(*shapes), color)

    def pale(self) -> Drawing:
        """In light grays: nobody knows how the thing is."""
        seen = self.picture.getchannel("A")
        self.picture = self.picture.convert("L").point(lambda v: 96 + v * 150 // 255).convert("RGBA")
        self.picture.putalpha(seen)
        return self

    def image(self) -> Image.Image:
        return self.picture.resize((self.side, self.side), Image.Resampling.BOX)
