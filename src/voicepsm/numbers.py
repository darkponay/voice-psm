"""The numbers of the menus and of the services, in the addresses: {id:number} in a route, "3" in "menu:3".

Not {id:int}: it takes a number of any length, and Python refuses to read one of more than 4300 digits.
"""

from __future__ import annotations

import re

from starlette.convertors import Convertor, register_url_convertor

DIGITS = "[0-9]{1,18}"  # what the database can hold


def read(text: str) -> int | None:
    """None: it is not a number that PSM gives."""
    return int(text) if re.fullmatch(DIGITS, text) else None


class Number(Convertor[int]):
    regex = DIGITS

    def convert(self, value: str) -> int:
        return int(value)

    def to_string(self, value: int) -> str:
        return str(value)


register_url_convertor("number", Number())
