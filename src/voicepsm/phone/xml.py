"""The XML objects of Cisco's phones that PSM uses: menus, texts, pictures.

The phone's reader is strict and small, so the XML is written by hand: only the tags of Cisco's guide, in its order; the
five special characters always escaped; no control character; each text cut at the length that the guide gives.
The first line says the encoding: without it, a phone uses the one of its language.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

MAX_ENTRIES = 100  # of a list
MAX_RICH_ENTRIES = 32  # of a list with icons, and of a menu on a picture
MAX_ICONS = 10
LONGEST_TITLE = 32  # and of the line at the bottom
LONGEST_NAME = 64  # of an entry
LONGEST_ZONE_NAME = 32  # of an entry on a picture
LONGEST_TEXT = 4000
LONGEST_URL = 256
LONGEST_KEY = 8  # characters of a softkey that every model shows

_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'
_ESCAPES = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;"})
# What ISO 8859-1 does not have, and that people type or paste; the other letters lose their accent.
_LATIN = str.maketrans({"’": "'", "‘": "'", "‚": ",", "“": '"', "”": '"', "„": '"', "–": "-", "—": "-", "…": "...", "œ": "oe",
                        "Œ": "OE", "€": "EUR", "•": "-", "\u202f": " ", "\u2009": " ", "ł": "l", "Ł": "L",
                        "\u2010": "-", "\u2011": "-", "\u2212": "-", "\u03bc": "\u00b5"})


@dataclass(frozen=True)
class Item:
    name: str
    url: str
    icon: int = 0  # its index, in a list with icons
    zone: tuple[int, int, int, int] | None = None  # in points of the phone's page


@dataclass(frozen=True)
class SoftKey:
    name: str
    url: str  # an address, or "SoftKey:Exit"
    position: int


def latin(text: str) -> str:
    """The same text, for a screen that shows ISO 8859-1 only. What nobody sees in a text (a zero-width space, the mark of a
    direction, the variant of a sign) is left out."""
    out = []
    for c in unicodedata.normalize("NFC", text).translate(_LATIN):
        if unicodedata.category(c) == "Cf" or "\ufe00" <= c <= "\ufe0f":
            continue
        if ord(c) > 255:
            c = "".join(one for one in unicodedata.normalize("NFKD", c) if ord(one) < 256) or "?"
        out.append(c)
    return "".join(out)


def _text(text: str, longest: int, lines: bool = False) -> str:
    kept = "".join(c for c in text.replace("\t", " ")
                   if unicodedata.category(c) not in ("Cc", "Cs") and c not in "\ufffe\uffff" or lines and c == "\n")
    if len(kept) > longest:
        kept = kept[:longest].rstrip()
    return kept.translate(_ESCAPES)


def _url(url: str) -> str:
    if len(url) > LONGEST_URL:
        raise ValueError(f"an address longer than {LONGEST_URL} characters")
    return url.translate(_ESCAPES)


def _object(name: str, title: str, prompt: str, inside: str, keys: Sequence[SoftKey] = (), wide: bool = False) -> str:
    softkeys = "".join(f"<SoftKeyItem><Name>{_text(key.name, LONGEST_KEY)}</Name><URL>{_url(key.url)}</URL>"
                       f"<Position>{key.position}</Position></SoftKeyItem>" for key in keys)
    window = ' WindowMode="Wide"' if wide else ""
    line = f"<Prompt>{_text(prompt, LONGEST_TITLE)}</Prompt>" if prompt else ""
    return f"{_DECLARATION}<{name}{window}><Title>{_text(title, LONGEST_TITLE)}</Title>{line}{inside}{softkeys}</{name}>"


def menu(title: str, prompt: str, items: Sequence[Item], keys: Sequence[SoftKey] = ()) -> str:
    return _object("CiscoIPPhoneMenu", title, prompt, "".join(
        f"<MenuItem><Name>{_text(item.name, LONGEST_NAME)}</Name><URL>{_url(item.url)}</URL></MenuItem>"
        for item in items[:MAX_ENTRIES]), keys)


def icon_menu(title: str, prompt: str, items: Sequence[Item], icons: Sequence[str], keys: Sequence[SoftKey] = ()) -> str:
    """`icons`: the address of each picture, in the order of their indexes. A phone refuses the whole page when it has an entry or
    an icon too many."""
    if len(icons) > MAX_ICONS:
        raise ValueError(f"more than {MAX_ICONS} icons")
    return _object("CiscoIPPhoneIconFileMenu", title, prompt, "".join(
        f"<MenuItem><IconIndex>{item.icon}</IconIndex><Name>{_text(item.name, LONGEST_NAME)}</Name>"
        f"<URL>{_url(item.url)}</URL></MenuItem>" for item in items[:MAX_RICH_ENTRIES]) + "".join(
        f"<IconItem><Index>{index}</Index><URL>{_url(url)}</URL></IconItem>" for index, url in enumerate(icons)), keys)


def _picture(url: str) -> str:
    return f"<LocationX>0</LocationX><LocationY>0</LocationY><URL>{_url(url)}</URL>"


def picture(title: str, prompt: str, url: str, keys: Sequence[SoftKey] = (), wide: bool = False) -> str:
    return _object("CiscoIPPhoneImageFile", title, prompt, _picture(url), keys, wide)


def picture_menu(title: str, prompt: str, url: str, items: Sequence[Item], keys: Sequence[SoftKey] = (), wide: bool = False) -> str:
    """A picture whose zones are touched. Where two of them meet, the phone takes the first one of the list."""
    areas = "".join(
        f"<MenuItem><Name>{_text(item.name, LONGEST_ZONE_NAME)}</Name><URL>{_url(item.url)}</URL>"
        f'<TouchArea X1="{item.zone[0]}" Y1="{item.zone[1]}" X2="{item.zone[2]}" Y2="{item.zone[3]}"/></MenuItem>'
        for item in items[:MAX_RICH_ENTRIES] if item.zone)
    return _object("CiscoIPPhoneGraphicFileMenu", title, prompt, _picture(url) + areas, keys, wide)


def text(title: str, prompt: str, message: str, keys: Sequence[SoftKey] = ()) -> str:
    return _object("CiscoIPPhoneText", title, prompt, f"<Text>{_text(message, LONGEST_TEXT, lines=True)}</Text>", keys)
