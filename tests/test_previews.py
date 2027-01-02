"""The previews: the screen of a phone, point by point as it is."""

import hashlib
import io

import pytest
from conftest import COLOR_TOUCH, GRAY, PHONES
from PIL import Image
from test_phone import house  # noqa: F401: the menus and the services of the phones' tests

from voicepsm import models, previews
from voicepsm.phone import xml
from voicepsm.previews import SCREENS, Around

COLOR = SCREENS["7975"]
LIT, UNLIT = (previews._picture("7975", name).convert("RGB").getpixel((265, 12)) for name in ("ModeBubbleSelected", "ModeBubble"))


def menu(*names, keys=(), title="Maison", prompt=""):
    return xml.menu(title, prompt, [xml.Item(name, "http://svc.example.net/") for name in names],
                    [xml.SoftKey(name, "SoftKey:Exit", position) for name, position in keys])


def square(color, size=(18, 18)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def rows(image, heights=(31,) * 5):
    """Which rows of a list are lit, from the top: as many as show."""
    y, found = COLOR.list_top, []
    for height in heights:
        if y + 12 < COLOR.list_bottom:
            found.append({LIT: True, UNLIT: False}.get(image.getpixel((280, y + 12))))
        y += height
    return found


STUDY = {
    "7975": ["4c157a2ec99b", "efc06466323a", "c6599061f50a", "9338e2da70fb",
             "6962185f6bd4", "c207ee221cb6", "4558471d8283", "da4ba90aa57f"],
    "7965": ["f20f5a820864", "9e11d35d9be7", "35daa01189cf", "7dc83252262d",
             "3b67b235098a", "c4f38e0df558", "88f5e4667277", "067c581c8b91"],
    "7941": ["c46417ac2f03", "460c66e02d94", "6c25015a611c", "9f882c44cabe",
             "04cb559921b6", "c791c7e7c7a3", "a6375e2096f9", "7f4bdbd715bd"],
    "7942": ["c46417ac2f03", "a31ee9469833", "6c25015a611c", "c608e90b296c",
             "04cb559921b6", "c791c7e7c7a3", "a6375e2096f9", "7f4bdbd715bd"],
}


@pytest.mark.parametrize("model", STUDY)
def test_the_screens_are_those_of_the_study(model):
    """The fingerprints were made by the study's own program, which was compared with real screens of other pages, and not by this
    one. A change here changes what a preview shows: it needs a reason found in the firmware or on a phone."""
    screen, url, meeting = SCREENS[model], "http://svc.example.net/", "The meeting of Wednesday is in the large room. "
    files = {"small": square((200, 30, 30)), "large": square((30, 30, 200), (36, 36)),
             "whole": square((200, 30, 30), (320, screen.window[3]))}
    items = [xml.Item("Living room, lamps & scenes", url, 0), xml.Item("Météo", url, 1)]
    rooms = [xml.Item(f"Room {n}", "Dial:5551234" if n == 11 else url) for n in range(1, 13)]
    pages = (
        (xml.icon_menu("Maison", "Choose a room", items, ["small", "large"]), {}),
        (xml.text("Message", "", f"Été <1>\n{meeting * 4}", [xml.SoftKey("Exit", "SoftKey:Exit", 1)]), {}),
        (xml.picture("Weather", "Lyon", "small", [xml.SoftKey("Hours", url, 2)], wide=True), {}),
        (xml.text("Message", "", "W" * 60 + "\nThe large meeting room " + "n" * 60 + f"\n{meeting * 16}"), {"chosen": 3}),
        (xml.menu("Rooms", "", rooms), {"chosen": 11}),
        (menu("One", title="Rooms", keys=[(f"K{n}", n) for n in range(1, 8)]), {"around": Around(lines=("5551234", "5551235"))}),
        (xml.picture("Lyon", "Lyon", "whole", wide=True), {}),
        (menu(*["The lamps and the scenes of the living room"] * 2, "Kitchen", "Garden", title="Rooms"), {}),
    )
    drawn = [previews.draw(screen, page, files.get, **more) for page, more in pages]
    assert [hashlib.sha256(image.tobytes()).hexdigest()[:12] for image in drawn] == STUDY[model]


def test_every_page_that_the_phones_receive_is_drawn(phone, house):  # noqa: F811
    for name in (COLOR_TOUCH, GRAY):
        screen = SCREENS[models.of(next(row[2] for row in PHONES if row[0] == name)).names[0]]
        asked = []

        def file(url, name=name, asked=asked):
            asked.append(url)
            return phone(name).open(url).content

        for path in house.values():
            assert previews.draw(screen, phone(name).open(path).text, file).size == screen.size
        assert len(asked) == 6  # three icons, the plan, the weather and the garden


def test_the_list_moves_by_whole_rows_until_the_chosen_one_is_whole():
    page = menu("One", "Two", "Three", "Four", "Five")
    assert rows(previews.draw(COLOR, page)) == [True, False, False, False, False]
    assert rows(previews.draw(COLOR, page, chosen=3)) == [False, False, False, True, False]
    last = previews.draw(COLOR, page, chosen=4)
    assert rows(last)[:4] == [False, False, False, True]
    under = (15, 46 + 4 * 31, 297, 190)  # nothing after the last one
    assert last.crop(under).tobytes() == previews.draw(COLOR, menu()).crop(under).tobytes()
    up, down = (0, COLOR.window[1], 15, COLOR.window[1] + 14), (0, 178, 15, 191)
    first = previews.draw(COLOR, page)
    assert first.crop(up).tobytes() != last.crop(up).tobytes() and first.crop(down).tobytes() != last.crop(down).tobytes()


def test_a_long_name_takes_more_lines_and_its_row_grows():
    image = previews.draw(COLOR, menu("The lamps and the scenes of the living room", "Two"), chosen=1)
    letters = previews._letters(COLOR.row_letters)
    assert letters.wrap("The lamps and the scenes of the living room", 253) == ["The lamps and the scenes of ", "the living room"]
    assert rows(image, (letters.height(2) + 5, 31)) == [False, True]


def test_a_long_title_and_a_long_message_end_with_dots():
    letters = previews._letters("text-12x12")
    (line,), used = letters.fit("W" * 32, 276, previews.DOTS_AT_END)
    assert line == "W" * (len(line) - 1) + "…" and letters.width(line) <= used == 276 < letters.width("W" * len(line) + "…")
    assert letters.fit("Lyon", 276, previews.DOTS_AT_END) == (["Lyon"], letters.width("Lyon"))


@pytest.mark.parametrize("keys, seen", [
    ((), (1, 0, 1, 0, 0)),  # the phone's own: Select, Exit
    ((("Exit", 1),), (1, 0, 0, 0, 0)),
    ((("Hours", 2), ("Exit", 5)), (0, 1, 0, 0, 1)),
    (tuple((f"K{n}", n) for n in range(1, 8)), (1, 1, 1, 1, 1)),  # the last place is "more"
])
def test_a_softkey_is_at_its_place(keys, seen):
    image, plain = (previews.draw(COLOR, page) for page in (menu("One", keys=keys), menu("One", keys=(("", 1),))))
    x, y, width, height = COLOR.softkey
    boxes = [(x + width * n, y, x + width * (n + 1), y + height) for n in range(5)]
    assert tuple(int(image.crop(box).tobytes() != plain.crop(box).tobytes()) for box in boxes) == seen


def test_an_icon_that_is_missing_leaves_a_hole():
    page = xml.icon_menu("Maison", "", [xml.Item("One", "http://svc.example.net/", 0)], ["a"])
    there, gone = previews.draw(COLOR, page, {"a": square((255, 0, 0))}.get), previews.draw(COLOR, page)
    assert there.getpixel((50, 58)) == (255, 0, 0) != gone.getpixel((50, 58))
    name = (62, 46, 297, 77)  # it stays at its place
    assert there.crop(name).tobytes() == gone.crop(name).tobytes()


def test_a_picture_that_is_missing_or_too_large():
    page = xml.picture("", "", "a")
    with pytest.raises(ValueError, match="missing"):  # the phone does not show this page
        previews.draw(COLOR, page)
    large = previews.draw(COLOR, page, {"a": square((90, 0, 160), (299, 168))}.get)
    colors = {large.getpixel((x, y)) for x in range(298) for y in range(24, 192)}
    assert (90, 0, 160) not in colors and (255, 0, 0) in colors  # the phone's own sign instead, in the middle


def test_a_phone_in_grays_shows_grays_only():
    page = xml.icon_menu("Maison", "", [xml.Item("One", "http://svc.example.net/", 0)], ["a"])
    image = previews.draw(SCREENS["7941"], page, {"a": square((255, 187, 17))}.get)
    assert {len(set(color)) for _count, color in image.getcolors(100_000)} == {1}
    assert {color[0] % 17 for _count, color in image.getcolors(100_000)} == {0}


def test_an_object_that_psm_does_not_send():
    with pytest.raises(ValueError, match="CiscoIPPhoneInput"):
        previews.draw(COLOR, "<CiscoIPPhoneInput/>")


def test_the_phones_that_have_a_preview():
    assert set(SCREENS) == {"7975", "7945", "7965", "7941", "7942", "7961", "7962"}
    for name, screen in SCREENS.items():
        model = models.of(f"Cisco {name}")
        assert model.size == screen.window[2:] and model.wide == (screen.size[0], screen.window[3])
