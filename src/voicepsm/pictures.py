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

from voicepsm import sky as signs
from voicepsm.models import COLOR, Model, Size
from voicepsm.satellite import Sky
from voicepsm.store import NewPicture, Zone
from voicepsm.weather import Day, Forecast

LARGEST_FILE = 10 * 1024 * 1024
LARGEST = (1600, 1200)  # of a picture that is kept
MOST_POINTS = 50_000_000  # of a file that is opened: a small file may hold a huge picture
TYPES = {"PNG": "image/png", "JPEG": "image/jpeg"}  # of the files that are taken
ACCEPT = ".png,.jpg,.jpeg"
ICON_SIZE = 18
ICONS = {"weather": "Weather", "lamp": "Lamp", "camera": "Camera", "lock": "Lock", "graph": "Graph", "text": "Text",
         "picture": "Picture", "menu": "Menu"}

WHITE, INK, SOFT = (255, 255, 255), (32, 36, 42), (105, 112, 122)
LINE = (172, 182, 194)  # between two parts of a page
SUN, WATER, FROST, FLASH = (250, 176, 20), (38, 120, 200), (110, 180, 225), (240, 150, 0)
BORDER = (255, 222, 60)  # seen on the clouds, on the sea and at night
TONES = {12: (15, 15, 15), 16: (31, 63, 31)}  # above black, of red, green and blue, on a screen of so many bits
FINE = 4  # the graphs are made this many times larger, then reduced: smooth edges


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
    _numbers(image, [(number, on_page(zone, picture.size, page)) for number, zone in zones], model.letters)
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


def _numbers(image: Image.Image, zones: Sequence[tuple[int, Zone]], least: int = 11) -> None:
    if not zones:
        return
    size = max(least, min(28, round(min(image.size) * 0.085)))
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


def _fitting(text: str, size: float, width: float, least: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """The letters of this size, or smaller ones when the text is too long. `least`: see models.Model.letters."""
    number = max(least, round(size))
    while number > least and _font(number, bold).getlength(text) > width:
        number -= 1
    return _font(number, bold)


def _capitals(font: ImageFont.FreeTypeFont) -> int:
    """How high they are, and the numbers too."""
    return -round(font.getbbox("H", anchor="ls")[1])


def _cut(text: str, font: ImageFont.FreeTypeFont, width: float) -> str:
    """The text, or its beginning when it is too long with the smallest letters that a phone may have."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(f"{text}…") > width:
        text = text[:-1].rstrip(" -")
    return f"{text}…"


def title_height(page: Size, letters: int) -> int:
    """Of the name of the place, at the top of a page. The name is on the drawing because the drawing covers the title of the page, as a
    7975 shows."""
    return max(round(page[1] * 0.12), round(letters * 1.25))


def title(draw: ImageDraw.ImageDraw, text: str, page: Size, letters: int) -> None:
    height, room = title_height(page, letters), page[0] * 0.95
    font = _fitting(text, height * 0.9, room, letters, bold=True)
    text = _cut(text, font, room)
    line = max(round((height + _capitals(font)) / 2 - font.size * 0.08), -font.getbbox(text, anchor="ls")[1])  # the accent of "Évreux"
    draw.text((page[0] // 2, line), text, font=font, fill=INK, anchor="ms")


# ----- the weather ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class WeatherWords:
    """What is written on the drawing, in the phone's language."""

    place: str  # "Lyon"
    now: str  # "Partly cloudy"
    days: tuple[str, ...]  # "Thu", for each of the forecast's days


@lru_cache(maxsize=128)
def weather(forecast: Forecast, words: WeatherWords, model: Model, page: Size) -> bytes:
    """The PNG file of a forecast: the place, now, and the next days. The letters are as large as the page allows; what has no room is
    written shorter, never smaller than model.letters."""
    width, height = page
    image = Image.new("RGB", page, WHITE)
    draw = ImageDraw.Draw(image)
    title(draw, words.place, page, model.letters)
    top = title_height(page, model.letters)
    if width > 2.6 * height:  # a low and wide page: now on the left, the days on its right
        middle = round(width * 0.48)
        now, days = (0, top, middle, height), (middle, top, width, height)
        draw.line((middle, top + height * 0.08, middle, height * 0.92), fill=LINE)
    else:
        middle = round(top + (height - top) * 0.49)
        now, days = (0, top, width, middle), (0, middle, width, height)
        draw.line((width * 0.03, middle, width * 0.97, middle), fill=LINE)
    _now(image, draw, now, forecast, words, model.letters)
    _days(image, draw, days, list(zip(forecast.days, words.days, strict=True))[1:], model.letters)
    return png(image, model)


def _extremes(day: Day, short: bool = False) -> str:
    return f"{day.low}/{day.high}°" if short else f"{day.low}° / {day.high}°"


def _now(image: Image.Image, draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], forecast: Forecast, words: WeatherWords,
         letters: int) -> None:
    """The sign, and at its right the temperature, the words of the weather, the lowest and the highest temperature of today: beside the
    present one where there is room for two columns."""
    left, top, right, bottom = box
    height, width, margin = bottom - top, right - left, max(3, round((right - left) * 0.02))
    degrees, today = f"{forecast.temperature}{forecast.unit}", forecast.days[0]
    side = min(height * 0.94, width * 0.36)
    side = round(max(side * 0.7, min(side, width - 4 * margin - _font(letters).getlength(words.now))))  # smaller for long words
    _paste(image, forecast.kind, left + margin, top + (height - side) / 2, side, forecast.daylight)
    x = left + side + 3 * margin
    room = right - margin - x
    large, small = max(letters, height * 0.5), max(letters, height * 0.25)
    beside = _font(round(large), bold=True).getlength("-30°C") + _font(round(small)).getlength("-30° / -30°") + 3 * margin < room
    font = _fitting(degrees, large, room, letters, bold=True)
    low_high = _extremes(today)
    if beside:
        after = font.getlength(degrees) + 3 * margin
        other = _fitting(low_high, small, room - after, letters)
        rows = [[(x, degrees, font, INK), (x + after, low_high, other, SOFT)]]
    else:
        other = _fitting(low_high, height * 0.22, room, letters)
        rows = [[(x, degrees, font, INK)], [(x, low_high, other, SOFT)]]
    if words.now:
        said = _fitting(words.now, height * 0.27 if beside else height * 0.24, room, letters)
        rows.insert(1, [(x, _cut(words.now, said, room), said, INK)])
    heights = [max(_capitals(font) for _x, _text, font, _color in row) for row in rows]
    gap = (height - sum(heights)) / len(rows)  # between two rows, and the half of it above and below them
    y = top + gap / 2
    for row, high in zip(rows, heights, strict=True):
        for x, text, font, color in row:
            draw.text((round(x), round(y + high)), text, font=font, fill=color, anchor="ls")
        y += high + gap


def _days(image: Image.Image, draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], coming: Sequence[tuple[Day, str]],
          letters: int) -> None:
    """A column for each one, all with the same letters."""
    left, top, right, bottom = box
    if not coming:
        return
    height, step = bottom - top, (right - left) / len(coming)
    room = step * 0.86  # less air between the columns rather than smaller letters than the phone's
    short = any(_font(letters).getlength(text) > step * 0.94 for text in ("-30° / -30°", *(_extremes(day) for day, _name in coming)))
    texts = [_extremes(day, short) for day, _name in coming]
    size = height * 0.22
    numbers = _fitting(max(texts, key=_font(letters).getlength), size, room, letters)
    names = _fitting(max((name for _day, name in coming), key=_font(letters, bold=True).getlength), size, room, letters, bold=True)
    edge = max(3, round(height * 0.045))
    first, last = top + edge + _capitals(names), bottom - edge  # where the names and the numbers stand
    high, low = first + names.size * 0.25, last - _capitals(numbers) - max(3, numbers.size * 0.2)  # the room of the signs: a "j" goes under its line
    side = round(min(low - high, step * 0.8))
    for index, ((day, name), text) in enumerate(zip(coming, texts, strict=True)):
        middle = round(left + step * (index + 0.5))
        draw.text((middle, first), name, font=names, fill=INK, anchor="ms")
        _paste(image, day.kind, middle - side / 2, (high + low - side) / 2, side)
        draw.text((middle, last), text, font=numbers, fill=INK, anchor="ms")


def _paste(image: Image.Image, kind: str, left: float, top: float, side: int, light: bool = True) -> None:
    drawing = signs.sign(kind, side, light)
    if drawing:
        image.paste(drawing, (round(left), round(top)), drawing)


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
    draw, size = ImageDraw.Draw(image), max(model.letters, min(24, round(height * 0.08)))
    edge = max(1, round(size / 9))
    font, (x, y), radius = _font(size, bold=True), point, size * 0.3
    draw.ellipse((x - radius - edge, y - radius - edge, x + radius + edge, y + radius + edge), fill=INK)
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=WHITE)
    beside, room, long = x + radius + size * 0.5, width - size, font.getlength(name)
    if beside + long <= size * 0.5 + room:
        place, anchor = (beside, y + _capitals(font) / 2), "ls"
    else:  # above the point, where it has the whole width
        name, half = _cut(name, font, room), min(long, room) / 2
        place, anchor = (min(max(x, size * 0.5 + half), width - size * 0.5 - half), y - radius - size * 0.5), "ms"
    draw.text((round(place[0]), round(place[1])), name, font=font, fill=WHITE, anchor=anchor, stroke_width=edge, stroke_fill=INK)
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
    draw.text((left, bottom - end - 2 * edge - 1), f"{scale[0]} km", font=font, fill=WHITE, anchor="lb", stroke_width=edge, stroke_fill=INK)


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
        image = Image.new("RGB", (ICON_SIZE, ICON_SIZE), WHITE)
        _paste(image, "partly", 0, 0, ICON_SIZE)
        return _file(image)
    if key == "lamp":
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
