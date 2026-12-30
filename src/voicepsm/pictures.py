"""The pictures: those that are uploaded, those that PSM draws (the weather, the icons of the menus), and those of the satellite.

A picture that is uploaded is written again before it is kept: turned upright, on white where it is transparent, 1600 x 1200
points at most, with nothing but its points: neither the place and the time that a camera writes, nor a comment. Each phone
model then receives it at its own size and in its own colors, always as large as its page: what is left around it is white, so
that a zone of the picture and the place that is touched on the phone stay the same.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from itertools import cycle

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat, UnidentifiedImageError

from voicepsm.models import COLOR, Model, Size
from voicepsm.satellite import Sky
from voicepsm.store import NewPicture, Zone
from voicepsm.weather import Forecast

LARGEST_FILE = 10 * 1024 * 1024
LARGEST = (1600, 1200)  # of a picture that is kept
MOST_POINTS = 50_000_000  # of a file that is opened: a small file may hold a huge picture
TYPES = {"PNG": "image/png", "JPEG": "image/jpeg"}  # of the files that are taken
ACCEPT = ".png,.jpg,.jpeg"
ICON_SIZE = 18
ICONS = {"weather": "Weather", "lamp": "Lamp", "camera": "Camera", "lock": "Lock", "graph": "Graph", "text": "Text",
         "picture": "Picture", "menu": "Menu"}

WHITE, INK, SOFT = (255, 255, 255), (32, 36, 42), (105, 112, 122)
SUN, MOON, CLOUD, DARK_CLOUD = (250, 176, 20), (150, 160, 200), (172, 182, 194), (120, 130, 144)
WATER, FROST, FLASH = (38, 120, 200), (110, 180, 225), (240, 150, 0)
BORDER = (255, 222, 60)  # seen on the clouds, on the sea and at night
TONES = {12: (15, 15, 15), 16: (31, 63, 31)}  # above black, of red, green and blue, on a screen of so many bits
FINE = 4  # the drawings are made this many times larger, then reduced: smooth edges


class PictureError(Exception):
    """A file that cannot be used: the text is a sentence."""


# ----- uploaded pictures ----------------------------------------------------------------------------------------------


def take(name: str, data: bytes) -> NewPicture:
    """The picture of an uploaded file. Raises PictureError."""
    if len(data) > LARGEST_FILE:
        raise PictureError(f"The file has more than {LARGEST_FILE // 1024 // 1024} MB.")
    try:
        with Image.open(io.BytesIO(data), formats=tuple(TYPES)) as image:
            kind = "JPEG" if image.format == "MPO" else image.format or ""  # MPO: a JPEG with more pictures after the first one
            if image.width * image.height > MOST_POINTS:
                raise PictureError(f"The picture has more than {MOST_POINTS // 1_000_000} million points.")
            image.load()
            image = _on_white(ImageOps.exif_transpose(image))
    except PictureError:
        raise
    except UnidentifiedImageError:
        raise PictureError("Choose a PNG or a JPEG file.") from None
    except Exception:  # a file that is cut or damaged: Pillow then raises errors of many kinds
        raise PictureError("The file cannot be read: it may be damaged.") from None
    image.thumbnail(LARGEST, Image.Resampling.LANCZOS)
    image.info = {}  # else its comment and its color profile are written too
    out = io.BytesIO()
    if kind == "JPEG":
        image.save(out, "JPEG", quality=92)
    else:
        image.save(out, "PNG", optimize=True)
    short = "".join(c for c in name.replace("\\", "/").rpartition("/")[2] if c.isprintable())[-100:]
    return NewPicture(short or "picture", TYPES[kind], image.width, image.height, out.getvalue())


def _on_white(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        image = image.convert("RGBA")
        page = Image.new("RGBA", image.size, (*WHITE, 255))
        return Image.alpha_composite(page, image).convert("RGB")
    return image.convert("RGB")


def _place(size: Size, page: Size) -> tuple[int, int, int, int]:
    """Where a picture of this size stands on a page: left, top, width, height. All of it is seen, in its proportions."""
    scale = min(page[0] / size[0], page[1] / size[1])
    width, height = max(1, round(size[0] * scale)), max(1, round(size[1] * scale))
    return (page[0] - width) // 2, (page[1] - height) // 2, width, height


def on_page(zone: Zone, size: Size, page: Size) -> Zone:
    """A zone of a picture of this size, in points of a phone's page."""
    left, top, width, height = _place(size, page)
    x1, y1, x2, y2 = zone
    return (left + round(x1 * width / size[0]), top + round(y1 * height / size[1]),
            left + round(x2 * width / size[0]), top + round(y2 * height / size[1]))


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def for_phone(data: bytes, model: Model, page: Size, zones: tuple[tuple[int, Zone], ...] = ()) -> bytes:
    """The PNG file of a picture for a model. `zones`: the numbers to write on it, each in its zone."""
    picture = _open(data)
    left, top, width, height = _place(picture.size, page)
    image = Image.new("RGB", page, WHITE)
    image.paste(picture.resize((width, height), Image.Resampling.LANCZOS), (left, top))
    _numbers(image, [(number, on_page(zone, picture.size, page)) for number, zone in zones])
    return png(image, model)


def with_zones(data: bytes, zones: Sequence[tuple[int, Zone]]) -> bytes:
    """For the page of a menu: the picture as it is kept, with the frame and the number of each zone."""
    image = _open(data)
    draw = ImageDraw.Draw(image)
    for _number, zone in reversed(zones):  # the first one above the others, as the phone takes it
        draw.rectangle(zone, outline=WHITE, width=3)
        draw.rectangle(zone, outline=(200, 30, 30), width=1)
    _numbers(image, zones)
    return _file(image)


def _numbers(image: Image.Image, zones: Sequence[tuple[int, Zone]]) -> None:
    if not zones:
        return
    size = max(11, min(28, round(min(image.size) * 0.085)))
    draw, font = ImageDraw.Draw(image), _font(size, bold=True)
    for number, (x1, y1, x2, y2) in reversed(zones):
        x, y, radius = (x1 + x2) / 2, (y1 + y2) / 2, size * (0.75 if number < 10 else 0.95)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=INK, outline=WHITE)
        draw.text((x, y), str(number), font=font, fill=WHITE, anchor="mm")


def png(image: Image.Image, model: Model) -> bytes:
    """A PNG file with the colors that the model shows: Cisco's guide asks for no more, else the phone spots the picture."""
    if model.look != COLOR:
        grays = 2 ** (model.bits or 4)
        steps = [round(round(v * (grays - 1) / 255) * 255 / (grays - 1)) for v in range(256)]
        return _file(image.convert("L").point(steps).quantize(grays))
    if 0 < model.bits < 24:  # 256 colors chosen for this picture, each one the nearest that the screen has: a third of the file
        few = image.quantize(256)
        few.putpalette([round(round(v * n / 255) * 255 / n) for v, n in zip(few.getpalette() or [], cycle(TONES[model.bits]),
                                                                           strict=False)])
        return _file(few)
    return _file(image)


def _file(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


# ----- letters --------------------------------------------------------------------------------------------------------


@lru_cache(maxsize=2)
def _letters(bold: bool) -> bytes:
    name = f"LiberationSans-{'Bold' if bold else 'Regular'}.ttf"
    return resources.files("voicepsm").joinpath("fonts", name).read_bytes()


@lru_cache(maxsize=64)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(io.BytesIO(_letters(bold)), size)


def _fitting(text: str, size: float, width: float, bold: bool = False, least: int = 9) -> ImageFont.FreeTypeFont:
    """The letters of this size, or smaller ones when the text is too long."""
    number = max(least, round(size))
    while number > least and _font(number, bold).getlength(text) > width:
        number -= 1
    return _font(number, bold)


def _cut(text: str, font: ImageFont.FreeTypeFont, width: float) -> str:
    """The text, or its beginning when even the smallest letters are too large for it."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(f"{text}…") > width:
        text = text[:-1].rstrip(" -")
    return f"{text}…"


# ----- the weather ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class WeatherWords:
    """What is written on the drawing, in the phone's language."""

    place: str  # "Lyon"
    now: str  # "Partly cloudy"
    days: tuple[str, ...]  # "Thu", for each of the forecast's days


@lru_cache(maxsize=128)
def weather(forecast: Forecast, words: WeatherWords, model: Model, page: Size) -> bytes:
    """The PNG file of a forecast: the place, now, and the next days. The place is on the drawing because the drawing covers the
    title of the page, as a 7975 shows."""
    width, height = page
    image = Image.new("RGB", page, WHITE)
    draw = ImageDraw.Draw(image)
    top = max(14, round(height * 0.12))
    font = _fitting(words.place, top * 0.95, width * 0.95, bold=True, least=11)
    draw.text((width / 2, top * 0.6), _cut(words.place, font, width * 0.95), font=font, fill=INK, anchor="mm")
    if width > 2.6 * height:  # a low and wide page: now on the left, the days on its right
        now, days = (0, top, round(width * 0.45), height), (round(width * 0.45), top, width, height)
        draw.line((now[2], top + height * 0.08, now[2], height * 0.92), fill=CLOUD)
    else:
        middle = round((top + height) / 2)
        now, days = (0, top, width, middle), (0, middle, width, height)
        draw.line((width * 0.03, middle, width * 0.97, middle), fill=CLOUD)
    _now(image, draw, now, forecast, words)
    coming = list(zip(forecast.days, words.days, strict=True))[1:]
    for index, (day, name) in enumerate(coming):
        step = (days[2] - days[0]) / len(coming)
        _day(image, draw, (days[0] + step * index, days[1], days[0] + step * (index + 1), days[3]), day, name)
    return png(image, model)


def _now(image: Image.Image, draw: ImageDraw.ImageDraw, box: Sequence[float], forecast: Forecast, words: WeatherWords) -> None:
    left, top, right, bottom = box
    height, width = bottom - top, right - left
    side = min(height * 0.96, width * 0.38)
    _symbol(image, forecast.kind, left + width * 0.03, top + (height - side) / 2, side, forecast.daylight)
    x = left + width * 0.03 + side + width * 0.04
    room = right - x - width * 0.02
    degrees, today = f"{forecast.temperature}{forecast.unit}", forecast.days[0]
    extremes = f"{today.low}° / {today.high}°"
    font = _fitting(degrees, height * 0.44, room, bold=True)
    draw.text((x, top + height * 0.30), degrees, font=font, fill=INK, anchor="lm")
    draw.text((x, top + height * 0.63), words.now, font=_fitting(words.now, height * 0.2, room), fill=INK, anchor="lm")
    draw.text((x, top + height * 0.86), extremes, font=_fitting(extremes, height * 0.17, room), fill=SOFT, anchor="lm")


def _day(image: Image.Image, draw: ImageDraw.ImageDraw, box: Sequence[float], day, name: str) -> None:
    left, top, right, bottom = box
    height, width = bottom - top, right - left
    middle, side = (left + right) / 2, min(height * 0.5, width * 0.7)
    extremes = f"{day.low}° / {day.high}°"
    draw.text((middle, top + height * 0.13), name, font=_fitting(name, height * 0.19, width * 0.9, bold=True), fill=INK, anchor="mm")
    _symbol(image, day.kind, middle - side / 2, top + height * 0.49 - side / 2, side, True)
    draw.text((middle, top + height * 0.87), extremes, font=_fitting(extremes, height * 0.18, width * 0.92), fill=INK, anchor="mm")


def _symbol(image: Image.Image, kind: str, left: float, top: float, side: float, daylight: bool) -> None:
    """The drawing of a kind of weather. Its measures are in hundredths of its side."""
    size = max(8, round(side))
    fine = Image.new("RGBA", (size * FINE, size * FINE), (0, 0, 0, 0))
    draw, unit = ImageDraw.Draw(fine), size * FINE / 100

    def disc(x: float, y: float, radius: float, color: tuple) -> None:
        draw.ellipse([v * unit for v in (x - radius, y - radius, x + radius, y + radius)], fill=color)

    def line(x1: float, y1: float, x2: float, y2: float, thick: float, color: tuple) -> None:
        draw.line([v * unit for v in (x1, y1, x2, y2)], fill=color, width=max(1, round(thick * unit)))
        for x, y in ((x1, y1), (x2, y2)):
            disc(x, y, thick / 2, color)

    def star(x: float, y: float, radius: float) -> None:
        if not daylight:
            disc(x, y, radius, MOON)
            # The hollow of the moon is transparent: the page may be of another color under it.
            draw.ellipse([v * unit for v in (x - radius * 0.35, y - radius * 1.25, x + radius * 1.45, y + radius * 0.55)],
                         fill=(0, 0, 0, 0))
            return
        disc(x, y, radius, SUN)
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0), (-0.71, -0.71), (0.71, -0.71), (-0.71, 0.71), (0.71, 0.71)):
            line(x + dx * radius * 1.35, y + dy * radius * 1.35, x + dx * radius * 1.7, y + dy * radius * 1.7, radius * 0.22, SUN)

    def cloud(x: float, y: float, scale: float, color: tuple, before: bool = False) -> None:
        """`x`, `y`: the middle of its base. `before`: something is behind it, and a white line sets them apart: in grays
        they are the same."""
        if before:
            cloud(x, y + 3, scale + 0.09, (*WHITE, 255))
        disc(x - 21 * scale, y - 15 * scale, 15 * scale, color)
        disc(x + 22 * scale, y - 14 * scale, 14 * scale, color)
        disc(x - 3 * scale, y - 25 * scale, 21 * scale, color)
        disc(x + 13 * scale, y - 21 * scale, 14 * scale, color)
        draw.rectangle([v * unit for v in (x - 21 * scale, y - 20 * scale, x + 22 * scale, y)], fill=color)

    def drops(color: tuple, count: int, length: float) -> None:
        for index in range(count):
            x = 50 + (index - (count - 1) / 2) * 17
            line(x + length * 0.25, 70, x - length * 0.25, 70 + length, 5, color)

    if kind == "clear":
        star(50, 50, 24 if daylight else 32)
    elif kind == "partly":
        star(64, 34, 17 if daylight else 21)
        cloud(45, 80, 1.15, CLOUD, before=True)
    elif kind == "cloudy":
        cloud(62, 56, 0.85, DARK_CLOUD)
        cloud(44, 80, 1.15, CLOUD, before=True)
    elif kind == "fog":
        cloud(50, 58, 1.1, CLOUD)
        for y, x1, x2 in ((68, 18, 74), (79, 28, 84), (90, 18, 66)):
            line(x1, y, x2, y, 5, DARK_CLOUD)
    elif kind in ("drizzle", "rain"):
        cloud(50, 62, 1.25, DARK_CLOUD if kind == "rain" else CLOUD)
        drops(WATER, *((4, 20) if kind == "rain" else (3, 9)))
    elif kind == "showers":
        star(68, 26, 14)
        cloud(47, 62, 1.1, CLOUD, before=True)
        drops(WATER, 3, 18)
    elif kind in ("snow", "ice"):
        cloud(50, 60, 1.2, CLOUD if kind == "snow" else DARK_CLOUD)
        if kind == "ice":
            drops(WATER, 3, 12)
        for x, y in ((30, 76), (50, 84), (70, 76)) if kind == "snow" else ((40, 92), (62, 92)):
            for dx, dy in ((6, 0), (3, 5.2), (3, -5.2)):
                line(x - dx, y - dy, x + dx, y + dy, 2.5, FROST)
    elif kind == "storm":
        cloud(50, 62, 1.25, DARK_CLOUD)
        draw.polygon([v * unit for v in (54, 58, 38, 80, 49, 80, 43, 98, 64, 73, 53, 73, 60, 58)], fill=FLASH)
    reduced = fine.resize((size, size), Image.Resampling.LANCZOS)
    image.paste(reduced, (round(left), round(top)), reduced)


# ----- the satellite --------------------------------------------------------------------------------------------------


@lru_cache(maxsize=64)
def satellite(sky: Sky, hour: str, name: str, point: tuple[float, float], scale: tuple[int, float], model: Model, page: Size) -> bytes:
    """The PNG file of a satellite's picture: the coasts and the borders on it, its time, the place with its name, and a scale (so
    many kilometers, so many points). Raises PictureError."""
    try:
        with Image.open(io.BytesIO(sky.clouds), formats=("JPEG",)) as clouds:
            image = clouds.convert("RGB").resize(page, Image.Resampling.LANCZOS)
        if sky.lines:
            with Image.open(io.BytesIO(sky.lines), formats=("PNG",)) as lines:
                _borders(image, lines.convert("RGBA").getchannel("A").resize(page, Image.Resampling.LANCZOS), model.look == COLOR)
    except Exception as problem:  # a file that is cut or damaged: Pillow then raises errors of many kinds
        raise PictureError(f"The picture cannot be read: {type(problem).__name__}.") from None
    width, height = page
    draw, size = ImageDraw.Draw(image), max(11, min(20, round(height * 0.08)))
    edge = max(1, round(size / 9))
    font, (x, y), radius = _font(size, bold=True), point, size * 0.3
    draw.ellipse((x - radius - edge, y - radius - edge, x + radius + edge, y + radius + edge), fill=INK)
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=WHITE)
    name = _cut(name, font, width * 0.45)
    draw.text((x + radius + size * 0.4, y), name, font=font, fill=WHITE, anchor="lm", stroke_width=edge, stroke_fill=INK)
    draw.text((size * 0.5, size * 0.4), hour, font=font, fill=WHITE, anchor="lt", stroke_width=edge, stroke_fill=INK)
    _scale(draw, size * 0.5, height - size * 0.5, scale, font, edge)
    return png(image, model)


def _scale(draw: ImageDraw.ImageDraw, left: float, bottom: float, scale: tuple[int, float], font: ImageFont.FreeTypeFont, edge: int) -> None:
    """A line as long as so many kilometers, with its two ends, and the number above it."""
    left, right, bottom, end = round(left), round(left + scale[1]), round(bottom), round(font.size * 0.35)
    parts = ((left, bottom - edge, right, bottom), (left, bottom - end, left + edge, bottom), (right - edge, bottom - end, right, bottom))
    for color, more in ((INK, edge), (WHITE, 0)):
        for x1, y1, x2, y2 in parts:
            draw.rectangle((x1 - more, y1 - more, x2 + more, y2 + more), fill=color)
    draw.text((left, bottom - end - edge), f"{scale[0]} km", font=font, fill=WHITE, anchor="lb", stroke_width=edge, stroke_fill=INK)


def _borders(image: Image.Image, lines: Image.Image, color: bool) -> None:
    """In yellow, with black around it; in grays, where yellow is the gray of the clouds, in black, and in white at night.
    `lines`: how much of each point they cover."""
    night = ImageStat.Stat(image.convert("L")).mean[0] < 90
    line, around = (BORDER, INK) if color else (WHITE, INK) if night else (INK, WHITE)
    image.paste(around, (0, 0, *image.size), lines.filter(ImageFilter.GaussianBlur(1)).point(lambda v: min(130, v)))
    image.paste(line, (0, 0, *image.size), lines.point(lambda v: min(255, round(v * 1.5))))


# ----- the icons of the menus -----------------------------------------------------------------------------------------


@lru_cache(maxsize=32)
def icon(key: str) -> bytes:
    """The PNG file of an icon: 18 x 18 points, the most that a phone takes. On white: the guide says nothing of
    transparent pictures."""
    side = ICON_SIZE * 8
    image = Image.new("RGB", (side, side), WHITE)
    draw, unit = ImageDraw.Draw(image), side / 18

    def at(*values: float) -> list[float]:
        return [v * unit for v in values]

    thin = round(1.5 * unit)
    if key == "weather":
        _symbol(image, "partly", 0, 0, side, True)
    elif key == "lamp":
        draw.ellipse(at(4, 1, 14, 11), fill=SUN, outline=INK, width=round(unit))
        draw.rounded_rectangle(at(6.5, 11, 11.5, 14.5), unit, fill=SOFT)
        draw.rectangle(at(7.5, 15.5, 10.5, 16.8), fill=INK)
    elif key == "camera":
        draw.rounded_rectangle(at(1, 4.5, 12, 13.5), 1.5 * unit, fill=INK)
        draw.polygon(at(12.5, 8, 17, 5, 17, 13, 12.5, 10), fill=INK)
        draw.ellipse(at(4, 6.5, 9, 11.5), fill=FROST)
    elif key == "lock":
        draw.arc(at(5, 1.5, 13, 12), 180, 360, fill=SOFT, width=round(2 * unit))
        draw.rounded_rectangle(at(3, 7.5, 15, 16.5), 1.5 * unit, fill=FLASH)
        draw.ellipse(at(7.7, 10, 10.3, 12.6), fill=INK)
    elif key == "graph":
        draw.line(at(2, 1.5, 2, 16, 16.5, 16), fill=INK, width=thin)
        draw.line(at(4, 13, 7.5, 8, 11, 10.5, 16, 3.5), fill=WATER, width=round(2 * unit), joint="curve")
    elif key == "text":
        draw.rounded_rectangle(at(2.5, 1.2, 15.5, 16.8), unit, outline=INK, width=round(1.2 * unit))
        for y, x in ((5.5, 13), (9, 13), (12.5, 10)):
            draw.line(at(5, y, x, y), fill=SOFT, width=thin)
    elif key == "picture":
        draw.rectangle(at(1.2, 3, 16.8, 15), fill=(205, 228, 245), outline=INK, width=round(1.2 * unit))
        draw.ellipse(at(11.5, 4.8, 14.5, 7.8), fill=SUN)
        draw.polygon(at(2.4, 13.8, 7, 7, 10, 11, 12, 9, 15.6, 13.8), fill=(70, 140, 80))
    elif key == "menu":
        for y in (4.5, 9, 13.5):
            draw.ellipse(at(1.5, y - 1.3, 4.1, y + 1.3), fill=WATER)
            draw.line(at(6.5, y, 16.5, y), fill=INK, width=thin)
    else:
        raise KeyError(key)
    return _file(image.resize((ICON_SIZE, ICON_SIZE), Image.Resampling.LANCZOS))


BLANK_ICON = "none"  # of an entry without one, in a list where others have one


@lru_cache(maxsize=1)
def blank_icon() -> bytes:
    return _file(Image.new("RGB", (ICON_SIZE, ICON_SIZE), WHITE))
