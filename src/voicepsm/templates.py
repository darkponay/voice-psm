"""The templates of the services: what a service shows, and what its page asks for.

A service is a template that is filled in: "Weather in Lyon" and "Weather in Paris" come from the same one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from voiceapps_client.forms import Field

from voicepsm import rooms
from voicepsm.phone.xml import LONGEST_TEXT

WIDE = Field("wide", "Whole Width of the Screen", "bool",
             help="On the phones 7941 to 7975 only: the page also covers the names of the lines, on its right. The other models "
                  "always use their whole page.")
CITY = Field("city", "City", required=True, longest=64,
             help="Its name. When several places have it, the page asks which one. When it is not found, try its English name.")
AROUND = Field("around", "Distance around the City", "choice", (
    ("125", "125 km: a region"), ("250", "250 km: several regions"), ("500", "500 km: a country such as France"),
    ("1000", "1000 km: several countries"), ("2000", "2000 km: a continent such as Europe")), required=True,
    help="What the satellite picture shows first, on each side of the city at least. The softkeys Zoom + and Zoom - change it.")
DISTANCES = tuple(int(value) for value, _words in AROUND.choices)


@dataclass(frozen=True)
class View:
    """A page of the weather on the phones. A service has those that are ticked on its page: the first one opens, and each of the
    others has its softkey."""

    field: Field  # its key is the view= of the page's address too
    softkey: str  # a word of phone/texts.py
    as_text: str  # the same, on the models without pictures; "": they do not show this page
    refresh: int  # seconds after which a phone asks for it again

    @property
    def key(self) -> str:
        return self.field.key


VIEWS = (
    View(Field("days", "Weather, Now and the Next Three Days", "bool", help="The temperature now, and what each day will be."),
         "weather", "weather", 900),
    View(Field("hours", "Graph of the Temperature and the Rain", "bool",
               help="The next 48 hours. The models without pictures show them as a text, every three hours."),
         "graph", "hours", 900),
    View(Field("wind", "Graph of the Wind", "bool",
               help="The wind and its gusts in the next 48 hours. As a text too, on the models without pictures."), "wind", "wind", 900),
    View(Field("satellite", "Satellite Picture", "bool",
               help="The clouds around the city, now and in the last six hours. The models without pictures do not have this page."),
         "satellite", "", 600),
)


def views(fields: Mapping[str, Any], pictures: bool) -> tuple[View, ...]:
    """The pages of a weather service, with these values, on a model that shows pictures or not. None: it has only the satellite
    picture, and the model does not show it."""
    return tuple(view for view in VIEWS if fields[view.key] and (pictures or view.as_text))


@dataclass(frozen=True)
class Template:
    key: str
    name: str
    about: str
    groups: tuple[tuple[str, tuple[Field, ...]], ...]  # the frames of its page: (the name, the fields)
    picture: bool = False  # its page takes a picture file, in the first frame

    @property
    def fields(self) -> tuple[Field, ...]:
        return tuple(field for _name, fields in self.groups for field in fields)

    @property
    def city(self) -> bool:
        """Is it about a city, which is looked up?"""
        return CITY in self.fields


TEMPLATES = {t.key: t for t in (
    Template("weather", "Weather", "The weather of a city, its graphs, and the clouds that a satellite sees around it", (
        ("Weather Settings", (CITY,)),
        ("Pages on the Phones", (*(view.field for view in VIEWS), WIDE)),
        ("Satellite Picture Settings", (AROUND,)),
    )),
    Template(rooms.TEMPLATE, "Home Assistant", "The rooms of a house, with their scenes and their devices", ()),
    Template(rooms.ONE_ROOM, "Home Assistant Room", "One room of a house, for a phone that may open no other", ()),
    Template("text", "Text", "A few lines of text", (("Text Settings", (
        Field("text", "Text", "pem", required=True, longest=LONGEST_TEXT,
              help=f"What the phones show, {LONGEST_TEXT} characters at most. The phone cuts the lines that are too long for its "
                   "screen, and scrolls."),
    )),)),
    Template("picture", "Picture", "A picture as large as the page of a service", (("Picture Settings", (
        WIDE,
        Field("text", "Text without Pictures", "pem", longest=LONGEST_TEXT,
              help="What the models without pictures show in its place. Empty: they say that they do not show pictures."),
    )),), picture=True),
)}
