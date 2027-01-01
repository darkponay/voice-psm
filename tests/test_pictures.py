"""The pictures: what is taken, and what each model receives."""

import contextlib
import io
import random
from datetime import UTC, date, datetime
from itertools import combinations

import pytest
from conftest import LYON, image_file, place
from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat

from voicepsm import graphs, pictures, sky
from voicepsm.models import COLOR, MODELS, of
from voicepsm.phone.texts import TEXTS
from voicepsm.satellite import Map, Sky
from voicepsm.weather import KINDS, Day, Forecast

SEEN = [m for m in MODELS if m.pictures]
PAGES = [(model, page) for model in SEEN for page in (model.size, model.wide) if page]
LONG = "Saint-Remy-en-Bouzemont-Saint-Genest-et-Isson"


def opened(data):
    return Image.open(io.BytesIO(data))


@contextlib.contextmanager
def writing():
    """The texts that are written on pictures in the meantime: (the text, the size of its letters, where it is). The files of the
    pictures are not made: the tests are faster."""
    texts, write = [], ImageDraw.ImageDraw.text

    def written(draw, xy, text, *, font, anchor, **more):
        texts.append((text, font.size, draw.textbbox(xy, text, font=font, anchor=anchor)))
        write(draw, xy, text, font=font, anchor=anchor, **more)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ImageDraw.ImageDraw, "text", written)
        for module in (pictures, graphs):
            patch.setattr(module, "png", lambda image, model: b"")
        yield texts


def check_texts(texts, model, page):
    """They are large enough for the phone, whole on the page, and apart from each other."""
    for text, size, (left, top, right, bottom) in texts:
        assert size >= model.letters, (model.names, page, text, size)
        assert left >= 0 and top >= 0 and right <= page[0] and bottom <= page[1], (model.names, page, text)
    for (one, _s, a), (other, _t, b) in combinations(texts, 2):
        assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], (model.names, page, one, other)


def test_a_picture_is_written_again_before_it_is_kept():
    exif = Image.Exif()
    exif[0x0112], exif[0x010E] = 6, "At home"  # turned by a quarter, and a description
    out = io.BytesIO()
    Image.new("RGB", (2000, 1000), (0, 80, 160)).save(out, "JPEG", exif=exif)
    kept = pictures.take("C:\\pictures\\garden.jpg", out.getvalue())
    assert (kept.name, kept.type, kept.width, kept.height) == ("garden.jpg", "image/jpeg", 600, 1200)
    assert not opened(kept.data).getexif() and b"At home" not in kept.data


def test_nothing_but_the_points_stays():
    for kind, more in (("JPEG", {"comment": b"SECRET", "icc_profile": b"SECRET" * 30}), ("PNG", {"icc_profile": b"SECRET" * 30})):
        out = io.BytesIO()
        Image.new("RGB", (20, 10)).save(out, kind, **more)
        kept = opened(pictures.take("a", out.getvalue()).data)
        assert kept.format == kind and not {"comment", "icc_profile"} & kept.info.keys()


def test_a_jpeg_that_holds_several_pictures():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (0, 80, 160)).save(out, "MPO", save_all=True, append_images=[Image.new("RGB", (8, 6))])
    assert opened(out.getvalue()).format == "MPO"
    kept = pictures.take("IMG_0001.JPG", out.getvalue())
    assert (kept.type, kept.width, kept.height, opened(kept.data).format) == ("image/jpeg", 40, 30, "JPEG")


def test_a_damaged_file_never_stops_the_page():
    exif = Image.Exif()
    exif[0x0112], exif[0x010E] = 6, "At home"
    out = io.BytesIO()
    Image.new("RGB", (30, 20), (0, 80, 160)).save(out, "JPEG", exif=exif)
    whole, chance = out.getvalue(), random.Random(1)
    for _ in range(2000):
        damaged = bytearray(whole)
        for _ in range(3):
            damaged[chance.randrange(2, 120)] = chance.randrange(256)
        with contextlib.suppress(pictures.PictureError):
            pictures.take("a.jpg", bytes(damaged))


def test_what_is_transparent_becomes_white():
    out = io.BytesIO()
    Image.new("RGBA", (10, 10), (255, 0, 0, 0)).save(out, "PNG")
    assert opened(pictures.take("a.png", out.getvalue()).data).convert("RGB").getpixel((5, 5)) == (255, 255, 255)


@pytest.mark.parametrize("data, said", [
    (b"", "PNG or a JPEG"), (b"<svg/>", "PNG or a JPEG"), (image_file((10, 10), kind="GIF"), "PNG or a JPEG"),
    (image_file((900, 900))[:200], "damaged"), (b"x" * (pictures.LARGEST_FILE + 1), "10 MB"),
    (image_file((9000, 9000)), "million points"),
])
def test_a_file_that_cannot_be_used(data, said):
    with pytest.raises(pictures.PictureError, match=said):
        pictures.take("a.png", data)


def test_each_model_receives_its_size_and_its_colors():
    many = Image.merge("RGB", [Image.linear_gradient("L"), Image.radial_gradient("L"), Image.linear_gradient("L").rotate(90)])
    out = io.BytesIO()
    many.save(out, "PNG")
    kept = pictures.take("a.png", out.getvalue()).data
    for model in (m for m in MODELS if m.pictures):
        for size in filter(None, (model.size, model.wide)):
            image = opened(pictures.for_phone(kept, model, size))
            assert image.format == "PNG" and image.size == size, model.names
            colors = image.convert("RGB").getcolors(256 * 256) or []
            if model.bits == 12:  # 16 tones of red, of green and of blue
                assert all(v % 17 == 0 for _n, color in colors for v in color)
            if model.look != COLOR:
                assert len(colors) <= 2 ** (model.bits or 4) and all(r == g == b for _n, (r, g, b) in colors), model.names


def test_a_zone_follows_its_picture():
    # As wide as the page: white above and below. As high: white at both sides.
    assert pictures.on_page((0, 0, 200, 100), (200, 100), (298, 168)) == (0, 9, 298, 158)
    assert pictures.on_page((50, 50, 100, 100), (100, 100), (300, 100)) == (150, 50, 200, 100)


def test_every_weather_is_drawn_on_every_model_in_every_language():
    days = tuple(Day(date(2026, 12, 30), kind, -12, -3) for kind in ("clear", "storm", "ice", "snow"))
    for model in (m for m in MODELS if m.pictures):
        for kind in (*set(KINDS.values()), ""):
            forecast = Forecast(datetime.now(UTC), -11, kind, kind != "clear", days)
            for words in TEXTS.values():
                data = pictures.weather(forecast, pictures.WeatherWords("Lyon", words.get(kind, ""), words["days"][:4]), model, model.size)
                assert opened(data).size == model.size


@pytest.mark.parametrize("unit, now, extremes", [
    ("C", 7, ((1, 9), (2, 11), (-12, -3), (14, 28))), ("C", -30, ((-30, -25),) * 4), ("F", 104, ((88, 104), (100, 112), (75, 100), (9, 31))),
    ("F", -22, ((-22, -13), (-40, -22), (-9, 0), (-22, 100)))])
def test_the_letters_of_the_weather_are_large_enough(unit, now, extremes):
    """In every language, with the longest name of a city and every word."""
    for model, page in PAGES:
        for words in TEXTS.values():
            for index, kind in enumerate((*sorted(set(KINDS.values())), "")):
                days = tuple(Day(date(2026, 12, 28 + i), kind, *some) for i, some in enumerate(extremes))
                forecast = Forecast(datetime.now(UTC), now, kind, True, days, unit == "F")
                names = [words["days"][(index + i) % 7] for i in range(4)]
                with writing() as texts:
                    pictures.weather.__wrapped__(forecast, pictures.WeatherWords(LONG, words.get(kind, ""), tuple(names)), model, page)
                check_texts(texts, model, page)
                said = [text for text, *_more in texts]
                assert f"{now}°{unit}" in said and set(names[1:]) <= set(said), (model.names, said)
                assert not kind or words[kind] in said, (model.names, said)  # none of PSM's own words is cut
                assert sum(str(high) in text and "/" in text for text in said for _low, high in extremes[:1]) >= 1
                assert len(said) == 10 - (not kind), said  # the place, now, its words, today, and two for each day


@pytest.mark.parametrize("name", ["Évreux", "Århus", "Île-Rousse", "Örebro", "Đà Nẵng"])
def test_an_accent_on_a_capital_is_on_the_page(name):
    for model, page in PAGES:
        with writing() as texts:
            pictures.title(ImageDraw.Draw(Image.new("RGB", page)), name, page, model.letters)
        check_texts(texts, model, page)
        assert [text for text, *_more in texts] == [name]


def test_the_letters_on_the_satellite_are_large_enough():
    lyon = place(LYON)
    for model, page in PAGES:
        size = (page[0] * 2, page[1] * 2)
        at, clouds = datetime(2026, 12, 30, 12, tzinfo=UTC), io.BytesIO()
        Image.new("RGB", size, (60, 90, 120)).save(clouds, "JPEG")
        for around in (2000, 500, 250, 100, 50):
            shown = Map.of(lyon, around, page)
            for name in ("Lyon", LONG):
                with writing() as texts:
                    pictures.satellite.__wrapped__(Sky(at, at, clouds.getvalue(), None), "13:10", name, shown.point(lyon), shown.scale, model, page)
                check_texts(texts, model, page)
                assert len(texts) == 3 and {"13:10", f"{shown.scale[0]} km"} < {text for text, *_more in texts}
                assert name != "Lyon" or "Lyon" in {text for text, *_more in texts}


def test_the_numbers_of_the_zones_are_large_enough():
    data = pictures.take("a.png", image_file((800, 600))).data
    for model, page in PAGES:
        with writing() as texts:
            pictures.for_phone(data, model, page, ((1, (0, 0, 400, 300)), (12, (400, 300, 800, 600))))
        check_texts(texts, model, page)
        assert len(texts) == 2


def test_each_weather_has_its_own_sign():
    """Told apart at the size of a menu's icon, in four grays too."""
    assert set(sky.SIGNS) == set(KINDS.values()) and sky.sign("", 18) is None
    for side in (18, 28, 96):
        seen = {}
        for kind in sky.SIGNS:
            drawing = sky.sign(kind, side)
            assert drawing.size == (side, side) and drawing.mode == "RGBA" and drawing.getpixel((0, side - 1))[3] == 0
            page = Image.new("RGB", drawing.size, (255, 255, 255))
            page.paste(drawing, (0, 0), drawing)
            seen[kind] = page.convert("L").point(lambda v: round(v / 85) * 85)
        for one, other in combinations(seen, 2):
            assert ImageStat.Stat(ImageChops.difference(seen[one], seen[other])).mean[0] > 15, (side, one, other)
    for kind in ("clear", "partly", "showers"):  # the sun or the moon
        assert sky.sign(kind, 28, True).tobytes() != sky.sign(kind, 28, False).tobytes()


def test_the_weather_has_the_name_of_its_city():
    """The drawing covers the title of the page."""
    days = tuple(Day(date(2026, 12, 30), "clear", 1, 2) for _ in range(4))
    forecast = Forecast(datetime.now(UTC), 7, "clear", True, days)
    for model in (m for m in MODELS if m.pictures):
        width, band = model.size[0], {}
        for name in ("", "Lyon", LONG, "\u4eac" * 60):
            image = opened(pictures.weather(forecast, pictures.WeatherWords(name, "Clear", ("a",) * 4), model, model.size)).convert("L")
            top = image.crop((0, 0, width, pictures.title_height(model.size, model.letters)))
            band[name] = ImageOps.invert(top).point(lambda v: 255 if v > 100 else 0).getbbox()
            assert all(top.getpixel((x, y)) > 200 for x in (0, 1, width - 2, width - 1) for y in range(top.height)), (model.names, name)
        assert band["Lyon"] and band["Lyon"] != band[""], model.names
        left, _top, right, _bottom = band["Lyon"]
        assert abs((left + right) / 2 - width / 2) < 3, model.names


def test_a_name_that_is_too_long_is_cut():
    font = pictures._font(11, True)
    assert pictures._cut("Lyon", font, 100) == "Lyon"
    cut = pictures._cut(LONG, font, 167)
    assert cut.endswith("…") and not cut.endswith("-…") and font.getlength(cut) <= 167 and cut.startswith("Saint-Remy")


def test_the_icons():
    assert opened(pictures.blank_icon()).size == (18, 18) and of("Cisco 7975").icons
    seen = {pictures.icon(key) for key in pictures.ICONS}
    assert len(seen) == len(pictures.ICONS) and len(pictures.ICONS) < 10  # with the empty one, the ten that a menu may have
