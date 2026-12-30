"""The templates of the services: what a service shows, and what its page asks for.

A service is a template that is filled in: "Weather in Lyon" and "Weather in Paris" come from the same one.
"""

from __future__ import annotations

from dataclasses import dataclass

from voiceapps_client.forms import Field

from voicepsm.phone.xml import LONGEST_TEXT

WIDE = Field("wide", "Whole Width of the Screen", "bool",
             help="On the phones 7941 to 7975 only: the page also covers the names of the lines, on its right. The other models "
                  "always use their whole page.")


CITY = Field("city", "City", required=True, longest=64,
             help="Its name. When several places have it, the page asks which one. When it is not found, try its English name.")
AROUND = Field("around", "Distance around the City", "choice", (
    ("125", "125 km: a region"), ("250", "250 km: several regions"), ("500", "500 km: a country such as France"),
    ("1000", "1000 km: several countries"), ("2000", "2000 km: a continent such as Europe")), required=True,
    help="What the phones show first, on each side of the city at least. Their softkeys Zoom + and Zoom - change it.")
DISTANCES = tuple(int(value) for value, _words in AROUND.choices)


@dataclass(frozen=True)
class Template:
    key: str
    name: str
    about: str
    fields: tuple[Field, ...]
    picture: bool = False  # its page takes a picture file
    refresh: int = 0  # seconds after which a phone asks for it again

    @property
    def city(self) -> bool:
        """Is it about a city, which is looked up?"""
        return CITY in self.fields


TEMPLATES = {t.key: t for t in (
    Template("weather", "Weather", "The weather of a city, now and for the next three days", (CITY,), refresh=900),
    Template("satellite", "Satellite Picture", "The clouds around a city, now and in the last hours", (CITY, AROUND, WIDE),
             refresh=600),
    Template("text", "Text", "A few lines of text", (
        Field("text", "Text", "pem", required=True, longest=LONGEST_TEXT,
              help=f"What the phones show, {LONGEST_TEXT} characters at most. The phone cuts the lines that are too long for its "
                   "screen, and scrolls."),
    )),
    Template("picture", "Picture", "A picture as large as the page of a service", (
        WIDE,
        Field("text", "Text without Pictures", "pem", longest=LONGEST_TEXT,
              help="What the models without pictures show in its place. Empty: they say that they do not show pictures."),
    ), picture=True),
)}
