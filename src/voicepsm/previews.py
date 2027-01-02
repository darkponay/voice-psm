"""The screen of a phone that shows a page: for the previews.

    previews.draw(previews.SCREENS["7975"], page, files)

`page` is the XML that the phone receives (phone/xml.py), so the preview cannot say something else than the phone. `files` gives
the pictures of the page: from an address, a PNG, or None when there is none.

The screen is drawn from the phones' own backgrounds and icons, and from their letters (screens/NOTICE.txt). The numbers and the
rules below are the phones' too: they were read in the firmware, and a part of them was compared with real screens, point by point
(docs/develop.md, "Not tested", says which). None is a choice of PSM, so none is to be made nicer.

The letters are those of a phone in English. A language added to a phone may bring its own font: with the French one, the lines are
higher and some letters have another width, so a name on two lines makes a higher row, and a text may be cut at another word.

Only the objects that PSM sends are drawn: a menu, a menu with icons, a text, a picture, a menu on a picture. This module imports
nothing of PSM's.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib import resources
from itertools import accumulate
from math import ceil, floor

from defusedxml import ElementTree
from PIL import Image

Box = tuple[int, int, int, int]  # x, y, width, height
Point = tuple[int, int]
Color = tuple[int, int, int]
Files = Callable[[str], bytes | None]

BLACK, WHITE = (0, 0, 0), (255, 255, 255)
SIXTEEN_GRAYS = [v // 17 * 17 for v in range(256)]
DOTS = "…"
WRAP, DOTS_AT_END, DOTS_AT_START, CUT = "wrap", "dots at the end", "dots at the start", "cut"  # a text that is too long
SELECT_EXIT, UPDATE_EXIT = ("Select", "", "Exit"), ("Update", "", "Exit")  # the phone's own softkeys, in its own English
DIALS = ("Dial:", "DialLine:", "SendDigits:")
ICON = 18  # the side of the phone's own icons


@dataclass(frozen=True)
class Around:
    """What the phone shows around a page; here, invented. The black bar has the signs of a number and of a time only: the digits,
    a space and #()*+-./: but no letter."""
    number: str = "5551234"
    time: str = "10:24 12/29/26"
    lines: tuple[str, ...] = ("5551234",)  # the names of the line keys


@dataclass(frozen=True)
class Screen:
    """The numbers of a family of phones; here, those of the 7975. The names of the letters are those of screens/letters."""
    folder: str = "7975"
    size: Point = (320, 240)

    bar_letters: str = "bar-16x16"
    title_letters: str = "text-16x16"
    row_letters: str = "text-16x16"
    number_letters: str = "number-12x12"  # of the rows
    small_letters: str = "text-12x12"  # the line keys, the message, the softkeys, a text

    bar_time: Box = (39, 0, 130, 24)  # after the tab
    bar_number: Box = (130, 0, 168, 24)
    tab_icon: Point = (10, 3)
    line_label: Box = (0, 25, 299, 21)  # the first line key; the others follow, one height below the other
    line_icon: Point = (301, 25)
    window: Box = (0, 24, 298, 168)
    title_height: int = 22
    title_icon: Point = (17, 26)
    title: Box = (37, 24, 259, 22)
    list_top: int = 46
    list_bottom: int = 190  # the rows are cut 2 points above the window's end
    message: Box = (22, 192, 276, 24)
    softkey: Box = (0, 217, 64, 23)
    softkeys: int = 5

    light_text: bool = True  # the line keys and the message: white with a shadow, else black without one
    chosen_line: Color = (124, 156, 176)  # of a text
    chosen_opacity: int = 255
    grays: bool = False


_7945 = Screen(
    folder="7945", title_letters="text-15x17", row_letters="text-18x18", small_letters="text-15x17",
    bar_time=(39, 0, 130, 28), bar_number=(130, 0, 168, 28), tab_icon=(10, 5), line_label=(0, 29, 299, 26), line_icon=(301, 32),
    window=(0, 28, 298, 156), title_height=24, title_icon=(17, 31), title=(37, 28, 259, 24), list_top=52, list_bottom=182,
    message=(22, 184, 276, 28), softkey=(0, 213, 80, 27), softkeys=4)
_7941 = Screen(
    folder="7941", size=(320, 222), bar_letters="bar-17x17", title_letters="text-15x15", row_letters="text-18x18",
    number_letters="number-13x13", small_letters="text-15x17",
    bar_time=(39, 0, 130, 26), bar_number=(130, 0, 168, 26), tab_icon=(10, 6), line_label=(0, 27, 299, 24), line_icon=(301, 27),
    window=(0, 26, 298, 144), title_height=22, title_icon=(17, 28), title=(37, 26, 259, 22), list_top=48, list_bottom=168,
    message=(22, 170, 276, 26), softkey=(0, 201, 80, 21), softkeys=4,
    light_text=False, chosen_line=(170, 170, 170), grays=True)
_7942 = replace(_7941, chosen_line=BLACK, chosen_opacity=85)  # the edges of the page stay dark under it
SCREENS = {"7975": Screen(), "7945": _7945, "7965": _7945, "7941": _7941, "7961": _7941, "7942": _7942, "7962": _7942}

# The rows of a list, the same on all of them.
ROW_LEFT, ROW_RIGHT = 15, 297
ROW_TEXT, ROW_EDGE = 26, 5  # a row: 26 points for its words, then the last 5 rows of its background
NUMBER_WIDTH = 24
NAME, NAME_AFTER_ICON, NAME_AFTER_WIDE_ICON = (41, 253), (63, 233), (81, 215)  # x, width
ROW_ICON, WIDE_ROW_ICON = (43, 18, 20), (43, 36, 20)  # x, width, height: an icon is cut there
ARROW = 14  # the height of an arrow of the scroll bar
TEXT_LEFT, TEXT_WIDTH, TEXT_RIGHT = 17, 277, 296


# ----- the files ------------------------------------------------------------------------------------------------------


def _file(*names: str) -> bytes:
    return resources.files(__package__).joinpath("screens", *names).read_bytes()


@lru_cache(maxsize=128)
def _picture(folder: str, name: str) -> Image.Image:
    """One of the phone's own. It is shared: never draw on it."""
    return _open(_file(folder, f"{name}.png"))


def _open(data: bytes, mode: str = "RGBA") -> Image.Image:
    with Image.open(io.BytesIO(data), formats=("PNG",)) as image:
        return image.convert(mode)


def _paste(image: Image.Image, other: Image.Image, x: int, y: int) -> None:
    image.paste(other.convert("RGB"), (x, y), other.getchannel("A"))


# ----- the letters ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Letter:
    points: Image.Image | None  # how much each one covers what is behind
    left: int  # from the pen to the first column
    top: int  # from the baseline to the first row, negative upwards
    advance: int  # from the pen to the next one


@lru_cache(maxsize=4096)
def _shadow(letter: Letter, width: int, height: int) -> Image.Image:
    """The shadow that the first `width` columns and `height` rows of a letter give. It starts at the letter's first column, one
    row higher, and ends 3 columns and 2 rows after it. Each point is made of the 5 x 5 points around it, then everything moves
    by one point to the right and down."""
    wide, high = letter.points.size
    points = letter.points.load()
    shadow = Image.new("L", (wide + 3, high + 3))
    for y in range(high + 3):
        for x in range(wide + 3):
            columns, rows = range(max(0, x - 3), min(width, x + 2)), range(max(0, y - 4), min(height, y + 1))
            total = sum(points[i, j] for j in rows for i in columns)
            shadow.putpixel((x, y), min(200, total * 3 >> 5))
    return shadow


class Letters:
    """The letters of one size. The heights come from the font's own numbers, as the phone counts them."""

    def __init__(self, name: str) -> None:
        about = _about()[name]
        across, self.pixels = map(int, name.partition("-")[2].split("x"))
        self.ascent, self.line, self.em = about["ascent"], about["line"], about["em"]
        self.widest = about["widest"] * across / self.em
        sheet = _open(_file("letters", f"{name}.png"), "L")
        self._letters = {c: Letter(sheet.crop((x, y, x + w, y + h)) if w else None, left, top, advance)
                         for c, (x, y, w, h, left, top, advance) in about["letters"].items()}

    def __getitem__(self, character: str) -> Letter:
        return self._letters.get(character) or self._letters[""]

    def height(self, lines: int = 1) -> int:
        return _nearest(lines * self.line * self.pixels, self.em)

    def baseline(self, line: int = 0) -> int:
        """From the top of a text."""
        return _nearest((self.ascent + line * self.line) * self.pixels, self.em)

    @property
    def step(self) -> int:
        """From one line of a page of text to the next."""
        return -(-self.line * self.pixels // self.em)

    def advances(self, text: str) -> list[int]:
        """How far the pen moves after each letter. A tab would go to the next stop: PSM sends none."""
        return [self[c].advance if c >= " " else 0 for c in text]

    def width(self, text: str) -> int:
        return sum(self.advances(text))

    def wrap(self, text: str, width: int) -> list[str]:
        """The lines of a text, as the phone cuts them: after the last space that fits, if the line is then at least two thirds
        full. Without such a space, a word goes past the edge by one eighth of the width at most: it is cut at the last letter
        that fits if it is longer than that, and at seven eighths of the width if it is not."""
        two = 2 * self.widest
        width = max(width, ceil(two))
        full, near, far = min(width * 2 // 3, floor(width - two)), width * 7 // 8, width + width // 8
        out = []
        for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            start = 0
            while (end := self._cut(paragraph[start:], width, full, near, far)) is not None:
                out.append(paragraph[start:start + end])
                start += end
            if start < len(paragraph) or not paragraph:
                out.append(paragraph[start:])
        return out

    def _cut(self, text: str, width: int, full: int, near: int, far: int) -> int | None:
        """How many letters go on this line; None when the text ends before its edge."""
        space = nearly = fits = None
        steps = self.advances(text)
        for n, x in enumerate(accumulate(steps)):
            blank = text[n] == " "
            if x >= full and blank and x - steps[n] <= width:
                space = n
            if x >= max(full, near) and nearly is None:
                nearly = n
            if x > width:
                fits = n - 1 if fits is None else fits
                last = blank or n + 1 == len(text)
                end = space if space is not None else nearly if last else fits if x > far else None
                if end is not None:
                    return end + 1
        return None

    def fit(self, text: str, width: int, long: str) -> tuple[list[str], int]:
        """The lines of a text, and the width that they take."""
        if long == WRAP:
            lines = self.wrap(text, width)
            return lines, min(width, max(self.width(line) for line in lines))
        text = " ".join(part for part in text.replace("\r", "\n").split("\n") if part)
        if (used := self.width(text)) <= width:
            return [text], used
        if long != CUT:
            steps, room = self.advances(text), width - self[DOTS].advance
            while steps and sum(steps) > room:
                steps.pop(0 if long == DOTS_AT_START else -1)
            text = DOTS + text[len(text) - len(steps):] if long == DOTS_AT_START else text[:len(steps)] + DOTS
        return [text], width


def _nearest(part: int, whole: int) -> int:
    return (2 * part + whole) // (2 * whole)


@lru_cache(maxsize=1)
def _about() -> dict:
    return json.loads(_file("letters", "letters.json"))


_letters = lru_cache(maxsize=16)(Letters)


def _stain(image: Image.Image, points: Image.Image, x: int, y: int, color: Color, clip: Box) -> None:
    """Lay a color through `points`, inside `clip` only: here, left, top, right and bottom."""
    left, top, right, bottom = max(clip[0], x), max(clip[1], y), min(clip[2], x + points.width), min(clip[3], y + points.height)
    if left < right and top < bottom:
        image.paste(color, (left, top, right, bottom), points.crop((left - x, top - y, right - x, bottom - y)))


def _label(image: Image.Image, box: Box, text: str, name: str, color: Color = BLACK, across: str = "left", *,
           shadow: bool = False, long: str = DOTS_AT_END) -> None:
    """Write a text in a box, halfway down. Nothing shows outside the text's own rectangle: the last letter loses what goes past
    its advance."""
    if not text:
        return
    letters = _letters(name)
    x, y, width, height = box
    lines, used = letters.fit(text, width, long)
    tall = min(height, letters.height(len(lines)))
    if used < width:
        x += {"left": 0, "middle": max(1, (width - used) // 2), "right": width - used}[across]
    y += (height - tall) // 2
    right, bottom = x + used, y + tall + 1
    for under in (True, False) if shadow else (False,):
        for n, line in enumerate(lines):
            pen, baseline = x, y + letters.baseline(n)
            for c, step in zip(line, letters.advances(line), strict=True):
                letter = letters[c]
                if c >= " " and letter.points:
                    left, top = pen + letter.left, baseline + letter.top
                    if under:  # the points of the last two columns and rows before the edges give no shadow
                        points = _shadow(letter, max(0, min(letter.points.width, right - 2 - left)),
                                         max(0, min(letter.points.height, bottom - 2 - top)))
                        _stain(image, points, left, top - 1, BLACK, (x, y, right, bottom))
                    else:
                        _stain(image, letter.points, left, top, color, (x, y, right, bottom))
                pen += step


# ----- what is around the page ----------------------------------------------------------------------------------------


@dataclass
class _Page:
    """What the XML says."""
    title: str
    message: str
    keys: Sequence[str]
    wide: bool  # over the names of the lines
    around: Around


def _background(screen: Screen, page: _Page) -> Image.Image:
    """Everything but what the window holds."""
    image = Image.new("RGB", screen.size)
    top, color = screen.window[1], WHITE if screen.light_text else BLACK
    _paste(image, _picture(screen.folder, "Desktop"), 0, top)
    _label(image, screen.bar_number, page.around.number, screen.bar_letters, WHITE, "right", long=DOTS_AT_START)
    _label(image, screen.bar_time, page.around.time, screen.bar_letters, WHITE, long=CUT)
    if not page.wide:
        (x, y, width, height), (icon_x, icon_y) = screen.line_label, screen.line_icon
        for n, name in enumerate(page.around.lines):
            _label(image, (x, y + height * n, width, height), name, screen.small_letters, color, "right", shadow=screen.light_text)
            _paste(image, _picture(screen.folder, "onhook"), icon_x, icon_y + height * n)
    _label(image, screen.message, page.message, screen.small_letters, color, shadow=screen.light_text)
    _softkeys(image, screen, page.keys)
    _paste(image, _picture(screen.folder, "TaskTab"), 0, 0)
    _paste(image, _picture(screen.folder, "Services"), *screen.tab_icon)
    _paste(image, _picture(screen.folder, "ModeView_F" if page.wide else "ModeView"), 0, top)
    if page.title:
        bar = _picture(screen.folder, "FullDisplay_F" if page.wide else "FullDisplay")
        _paste(image, bar.crop((0, 0, bar.width, screen.title_height)), 0, top)
        _paste(image, _picture(screen.folder, "Services"), *screen.title_icon)
        _label(image, screen.title, page.title, screen.title_letters)
    return image


def _softkeys(image: Image.Image, screen: Screen, names: Sequence[str]) -> None:
    if len(names) > screen.softkeys:  # the last place opens the next ones
        names = [*names[:screen.softkeys - 1], "more"]
    x, y, width, height = screen.softkey
    for n, name in enumerate(names):
        if name:
            _paste(image, _picture(screen.folder, "SoftKey"), x + width * n, y)
            _label(image, (x + width * n, y, width, height), name, screen.small_letters, across="middle")


# ----- what the window holds ------------------------------------------------------------------------------------------


def _list(image: Image.Image, screen: Screen, heights: Sequence[int], chosen: int, right: int,
          row: Callable[[Image.Image, int, int], None]) -> None:
    """The rows that show, and the scroll bar. `row(image, n, y)` draws one. The list moves by whole rows, until the chosen one is
    whole."""
    top, bottom = screen.list_top, screen.list_bottom
    first = 0
    while first < chosen and sum(heights[first:chosen + 1]) > bottom - top:
        first += 1
    rows, y = image.copy(), top
    for n in range(first, len(heights)):
        if y < bottom:
            row(rows, n, y)
        y += heights[n]
    view = (ROW_LEFT, top, right, bottom)
    image.paste(rows.crop(view), view)
    if first or y > bottom:  # an arrow is only on the side where more rows wait
        bar = _picture(screen.folder, "ScrollBar")
        begin, end = 0 if first else ARROW, bar.height if y > bottom else screen.window[3] - ARROW
        _paste(image, bar.crop((0, begin, bar.width, end)), 0, screen.window[1] + begin)


def _menu(screen: Screen, page: _Page, items: Sequence[tuple[str, Image.Image | None]], chosen: int) -> Image.Image:
    """`items`: the name and the icon; None when the entry has none."""
    image = _background(screen, page)
    letters, end = _letters(screen.row_letters), screen.window[1] + screen.window[3]

    def name_place(icon: Image.Image | None) -> tuple[int, int]:
        return NAME if icon is None else NAME_AFTER_WIDE_ICON if icon.width > ICON else NAME_AFTER_ICON

    def height(name: str, icon: Image.Image | None) -> int:
        return max(ROW_TEXT, letters.height(len(letters.wrap(name, name_place(icon)[1])))) + ROW_EDGE

    def row(rows: Image.Image, n: int, y: int) -> None:
        (name, icon), tall = items[n], heights[n]
        bubble = _picture(screen.folder, "ModeBubbleSelected" if n == chosen else "ModeBubble")
        edge = tall - ROW_EDGE if y + tall < end else tall  # the background: its first rows, then its last 5 ones
        _paste(rows, bubble.crop((0, 0, bubble.width, edge)), ROW_LEFT, y)
        _paste(rows, bubble.crop((0, bubble.height - tall + edge, bubble.width, bubble.height)), ROW_LEFT, y + edge)
        _label(rows, (ROW_LEFT, y, NUMBER_WIDTH, ROW_TEXT), str(n + 1), screen.number_letters, WHITE, "right", long=WRAP)
        x, width = name_place(icon)
        _label(rows, (x, y, width, tall), name, screen.row_letters, long=WRAP)
        if icon is not None:
            x, width, high = WIDE_ROW_ICON if icon.width > ICON else ROW_ICON
            _paste(rows, icon.crop((0, 0, min(width, icon.width), min(high, icon.height))), x, y + 2 + (tall - high - 2) // 2)

    heights = [height(name, icon) for name, icon in items]
    _list(image, screen, heights, chosen, ROW_RIGHT, row)
    return image


def _text(screen: Screen, page: _Page, text: str, chosen: int) -> Image.Image:
    image, sheet = _background(screen, page), _picture(screen.folder, "FullDisplay")
    letters, top = _letters(screen.small_letters), screen.window[1]
    lines, step = letters.wrap(text, TEXT_WIDTH), letters.step

    def row(rows: Image.Image, n: int, y: int) -> None:
        _paste(rows, sheet.crop((ROW_LEFT, y - top, sheet.width, y - top + step)), ROW_LEFT, y)
        if n == chosen:
            band = Image.new("L", (TEXT_RIGHT - ROW_LEFT, step), screen.chosen_opacity)
            rows.paste(screen.chosen_line, (ROW_LEFT, y, TEXT_RIGHT, y + step), band)
        _label(rows, (TEXT_LEFT, y, TEXT_WIDTH, step), lines[n], screen.small_letters, long=WRAP)

    _list(image, screen, [step] * len(lines), chosen, sheet.width, row)
    return image


def _on_window(screen: Screen, page: _Page, picture: Image.Image, x: int, y: int) -> Image.Image:
    """A picture at its place in the window; -1: in the middle."""
    _, top, width, height = screen.window
    width = screen.size[0] if page.wide else width
    if picture.width > width or picture.height > height:
        picture, x, y = _picture(screen.folder, "BadImage"), -1, -1
    x = (width - picture.width) // 2 if x < 0 else x
    y = (height - picture.height) // 2 if y < 0 else y
    # The title shows only when the picture starts below it.
    image = _background(screen, page if y >= screen.title_height else replace(page, title=""))
    _paste(image, picture.crop((0, 0, min(picture.width, width - x), min(picture.height, height - y))), x, top + y)
    return image


# ----- a page ---------------------------------------------------------------------------------------------------------


def draw(screen: Screen, page: str, files: Files = lambda url: None, *, around: Around | None = None,
         chosen: int = 0) -> Image.Image:
    """The screen of a phone that shows this page. `chosen`: the entry of a menu, or the line of a text, that is lit.

    An icon that is missing leaves a hole, as on the phone. Raises ValueError when the picture of the page is missing, as the
    phone then does not show the page, and for an object that is not drawn here."""
    tree = ElementTree.fromstring(page.encode())

    def said(name: str, of=tree) -> str:
        return of.findtext(name) or ""

    def number(name: str) -> int:
        return int(said(name) or 0)

    keys = {int(said("Position", key)): said("Name", key) for key in tree.iter("SoftKeyItem")}
    names = [keys.get(n, "") for n in range(1, max(keys, default=0) + 1)]
    read = _Page(said("Title"), said("Prompt"), names, tree.get("WindowMode") == "Wide", around or Around())
    if tree.tag in ("CiscoIPPhoneMenu", "CiscoIPPhoneIconFileMenu"):
        read.keys = names or SELECT_EXIT
        pictures = {said("Index", icon): files(said("URL", icon)) for icon in tree.iter("IconItem")}
        items = []
        for entry in tree.iter("MenuItem"):
            icon = None
            if tree.tag == "CiscoIPPhoneIconFileMenu":
                data = pictures.get(said("IconIndex", entry))
                icon = _open(data) if data else Image.new("RGBA", (ICON, ICON))
            elif said("URL", entry).startswith(DIALS):
                icon = _picture(screen.folder, "speeddial")
            items.append((said("Name", entry), icon))
        image = _menu(screen, read, items, chosen)
    elif tree.tag == "CiscoIPPhoneText":
        read.keys = names or UPDATE_EXIT
        image = _text(screen, read, said("Text"), chosen)
    elif tree.tag in ("CiscoIPPhoneImageFile", "CiscoIPPhoneGraphicFileMenu"):
        read.keys = names or UPDATE_EXIT
        if not (data := files(said("URL"))):
            raise ValueError("the picture of the page is missing")
        image = _on_window(screen, read, _open(data), number("LocationX"), number("LocationY"))
    else:
        raise ValueError(f"no preview of {tree.tag}")
    # How much each color counts in a gray of the phone is not known: here, as in the pictures that PSM makes for these phones.
    return image.convert("L").point(SIXTEEN_GRAYS).convert("RGB") if screen.grays else image
