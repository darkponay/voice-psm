"""What each phone model can show: the page "Phone Models", and the choice of what a phone receives.

The values are those of Cisco's guides for developers, none is from memory:
- the guide 9.1(1), tables 3-1 and 3-2, for the 6900, 7900, 8900 and 9900;
- the current "Cisco Unified IP Phone Services Application Development Notes" for the 7800, 8800 and 9821.
One value is not theirs: the guides give icons to the 7921, 7925 and 7926. A real 7925 often gets lost when it fetches the icons
of a menu: it opens nothing more for half a minute, then says "Connection failed". It receives the list.
A size is the one of a service's page, not of the whole screen.

A menu on a picture is chosen with a finger only: the guide gives it touch areas, and no keys. `touch` is for the models
that the guide says have a pointer. The others that show pictures receive the picture with the entries' numbers, and a
softkey that opens the list.

`letters` and `large_icons` are PSM's own choice, from the phones themselves: the smallest letters on a picture are about as large as
the smallest ones that the phone writes, so that they are read at the same distance; an 8800 draws an icon in a place of 36 x 36
points, the others in one of 18 x 18, the size that the guides give.

The letters. Every model shows ISO 8859-1. The guide 9.1(1) ("Accept-Charset") says of the 7905, 7911, 7912, 7940, 7941, 7960,
7961, 7970 and 7971 that they show the letters of their locale. It does not name the other 6900 and 7900: PSM sends them only
what is sure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

COLOR, GRAYS, BLACK_AND_WHITE = "color", "grays", "black and white"
Size = tuple[int, int]


@dataclass(frozen=True)
class Model:
    names: tuple[str, ...]  # "7975", as in CUCM's "Cisco 7975"
    menus: bool = True  # menus and texts
    pictures: bool = False  # PNG files (CiscoIPPhoneImageFile)
    touch: bool = False  # a menu on a picture (CiscoIPPhoneGraphicFileMenu), with a finger
    icons: bool = False  # a menu with PNG icons (CiscoIPPhoneIconFileMenu): the phone fetches each one
    size: Size | None = None
    wide: Size | None = None  # with WindowMode="Wide": over the names of the lines
    look: str = ""  # COLOR, GRAYS, BLACK_AND_WHITE; "": the guides do not say
    bits: int = 0  # of a pixel; 0: the guides do not say
    latin: bool = False  # it receives ISO 8859-1 only: see latin_only()
    one_line: bool = False  # of the title and the line at the bottom, it shows only the second one
    letters: int = 13  # the smallest ones on a picture, in points
    large_icons: bool = False  # 36 x 36 points
    two_keys: bool = False  # it shows two softkeys: the first one, and "Options" that holds the others

    @property
    def icon_side(self) -> int:
        return 36 if self.large_icons else 18

    @property
    def state_icons(self) -> bool:
        """Does an icon say how a lamp is? Not in black and white."""
        return self.icons and self.look != BLACK_AND_WHITE

    @property
    def shows(self) -> str:
        """In a few words, for the lists of phones."""
        if not self.menus:
            return "Nothing"
        if not self.pictures:
            return "Text and icons" if self.icons else "Text"
        return "Everything" if self.look == COLOR else "Everything, in grays"


MODELS = (
    Model(("6901", "6911"), menus=False, latin=True),
    Model(("6921", "6961"), size=(396, 81), look=BLACK_AND_WHITE, latin=True, one_line=True),
    Model(("6941", "6945"), size=(396, 162), look=BLACK_AND_WHITE, latin=True, one_line=True),
    Model(("7811", "7821", "7841", "7861"), icons=True, look=BLACK_AND_WHITE),
    Model(("7832",), icons=True, look=GRAYS),
    Model(("7905", "7906", "7911", "7912", "7931"), look=GRAYS, latin=True),
    Model(("7921", "7925", "7926"), pictures=True, size=(176, 140), look=COLOR, bits=16, latin=True, two_keys=True),
    Model(("7937",), size=(255, 128), look=GRAYS, bits=2, latin=True),
    Model(("7940", "7960"), size=(133, 65), look=GRAYS, bits=2, latin=True),
    Model(("7941", "7942", "7961", "7962"), pictures=True, icons=True, size=(298, 144), wide=(320, 144), look=GRAYS, bits=4,
          latin=True),
    Model(("7945", "7965"), pictures=True, icons=True, size=(298, 156), wide=(320, 156), look=COLOR, bits=16, latin=True),
    Model(("7970", "7971"), pictures=True, touch=True, icons=True, size=(298, 168), wide=(320, 168), look=COLOR, bits=12,
          latin=True),
    Model(("7975",), pictures=True, touch=True, icons=True, size=(298, 168), wide=(320, 168), look=COLOR, bits=16, latin=True),
    Model(("IP Communicator",), pictures=True, touch=True, icons=True, size=(298, 168), look=COLOR, bits=24, latin=True),
    Model(("8811",), pictures=True, icons=True, size=(559, 265), look=GRAYS, letters=18, large_icons=True),
    Model(("8821",), pictures=True, icons=True, size=(240, 215), look=COLOR, bits=24, letters=16),
    Model(("8831",), size=(396, 162), look=BLACK_AND_WHITE),
    Model(("8832",), pictures=True, icons=True, size=(480, 128), look=COLOR, bits=24, letters=16, large_icons=True),
    Model(("8841", "8845", "8851", "8861", "8865"), pictures=True, icons=True, size=(559, 265), look=COLOR, bits=24, letters=18, large_icons=True),
    Model(("8875",), pictures=True, icons=True, size=(696, 312), look=COLOR, bits=24, letters=20, large_icons=True),
    Model(("8941", "8945", "8961", "9951", "9971"), pictures=True, icons=True, size=(498, 289), look=COLOR, bits=24, letters=18),
    Model(("9821",), pictures=True, icons=True, size=(240, 246), look=COLOR, bits=24, letters=16),
)
UNKNOWN = Model(())  # what almost every model accepts: menus and texts

LOCAL_LETTERS = {"7905", "7911", "7912", "7940", "7941", "7960", "7961", "7970", "7971"}
LATIN_LANGUAGES = {"", "ca", "da", "de", "en", "es", "fi", "fr", "is", "it", "nb", "nl", "no", "pt", "sv"}  # "": not known

_BY_NAME = {name: model for model in MODELS for name in model.names}


def of(cucm_model: str) -> Model:
    """The model of a phone, from CUCM's words: "Cisco 7975", "Cisco 7925G-EX"."""
    if "Communicator" in cucm_model:
        return _BY_NAME["IP Communicator"]
    return _BY_NAME.get(_number(cucm_model), UNKNOWN)


def page_of(model: Model, wide: bool) -> tuple[Size | None, bool]:
    """(the size of a picture's page on this model, is it the wide one?)"""
    return (model.wide, True) if wide and model.wide else (model.size, False)


def latin_only(cucm_model: str, locale: str) -> bool:
    """Is a text for this phone written in ISO 8859-1? `locale`: its User Locale in CUCM, "fr_FR"."""
    return of(cucm_model).latin and (_number(cucm_model) not in LOCAL_LETTERS or locale[:2].lower() in LATIN_LANGUAGES)


def _number(cucm_model: str) -> str:
    found = re.search(r"\b([0-9]{4})(?![0-9])", cucm_model)
    return found.group(1) if found else ""
