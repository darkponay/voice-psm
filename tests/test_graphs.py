"""The graphs of the weather: their scales, and their drawing on each model."""

import io
import math
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from PIL import Image
from test_pictures import LONG, PAGES, check_texts, writing

from voicepsm import graphs
from voicepsm.models import MODELS, of
from voicepsm.phone.texts import TEXTS
from voicepsm.weather import Day, Forecast, Hour

START = datetime(2026, 12, 30, 14)


def forecast(*values, fahrenheit=False):
    """`values`: (temperature, rain, wind, gusts) of each hour."""
    hours = tuple(Hour(START + timedelta(hours=i), 8 <= (14 + i) % 24 < 17, *some) for i, some in enumerate(values))
    return Forecast(datetime.now(UTC), 7, "clear", True, (Day(date(2026, 12, 30), "clear", 1, 9),), fahrenheit, hours)


def drawn(draw, found, model, language="en", place="Lyon"):
    words = TEXTS[language]
    names = ("temperature", "water") if draw is graphs.temperature else ("wind", "gusts")
    words = graphs.GraphWords(place, tuple(words[name] for name in names), words["days"])
    return Image.open(io.BytesIO(draw(found, words, model, model.size)))


@pytest.mark.parametrize("values, options, numbers", [
    ((1, 12), {"zero": False, "least": 8, "most_lines": 5}, [0, 5, 10, 15]),
    ((-13, -2), {"zero": False, "least": 8, "most_lines": 5}, [-15, -10, -5, 0]),
    ((5, 5), {"zero": False, "least": 8, "most_lines": 4}, [5, 10, 15]),  # a calm day is flat
    ((0, 0), {"zero": True, "least": 2, "most_lines": 3}, [0, 1, 2]),  # no rain: the scale stays
    ((0, 14.2), {"zero": True, "least": 2, "most_lines": 3}, [0, 10, 20]),
    ((0, 0.04), {"zero": True, "least": 0.1, "most_lines": 3}, [0, 0.05, 0.1]),  # inches
    ((None, 3, None), {"zero": True, "least": 20, "most_lines": 5}, [0, 5, 10, 15, 20]),
    ((None, None), {"zero": True, "least": 2, "most_lines": 3}, [0, 1, 2]),
    ((0, 400), {"zero": True, "least": 20, "most_lines": 2}, [0, 500]),
])
def test_a_scale_has_round_numbers_and_holds_every_value(values, options, numbers):
    assert graphs.scale(values, **options) == numbers


def test_the_graphs_are_drawn_on_every_model_in_every_language():
    usual = [(6 - i % 24 * 0.7, max(0, 3 - abs(i - 9)), 12 + i % 24, 30 + i % 24) for i in range(48)]
    cases = (forecast(*usual), forecast(*usual, fahrenheit=True), forecast(*[(-30.4, 0, 0, 0)] * 48), forecast((1, 1, 1, 1)),
             forecast(*usual[:9], *[(None,) * 4] * 9, *usual[18:]), forecast(*[(None,) * 4] * 48))
    each = [(cases[0], language) for language in TEXTS] + [(found, "en") for found in cases[1:]]
    for model in (m for m in MODELS if m.pictures):
        for draw in (graphs.temperature, graphs.wind):
            for found, language in each:
                assert drawn(draw, found, model, language, "Saint-Remy-en-Bouzemont-Saint-Genest-et-Isson").size == model.size


WINTER = [(-30.4 + 4 * math.sin(i / 4), max(0, 3 - abs(i - 9)), 12 + i % 24, 30 + i % 24) for i in range(48)]
SPRING = [(8 - 7 * math.cos((i + 8) / 24 * math.tau), 0.4 * (i % 5 == 0), 22 + 9 * math.sin(i / 7), 41 + 17 * math.sin(i / 7)) for i in range(48)]
SUMMER = [(100 + 14 * math.cos(i / 24 * math.tau), 0.04 * (i == 5), 140 + i, 180 + i) for i in range(48)]


@pytest.mark.parametrize("values, fahrenheit", [
    (WINTER, False), (SPRING, False), (SPRING, True), (SUMMER, True), ([(5, 0, 0, 0)] * 48, False), ([(None,) * 4] * 48, False),
    ([(1, 1, 1, 1)], False), ([(0, 12, 3, 5), (9, 0, 3, 5)], False), ([*WINTER[:20], *[(None,) * 4] * 9, *SPRING[:19]], False)])
def test_the_letters_of_the_graphs_are_large_enough(values, fahrenheit):
    for model, page in PAGES:
        for first, words in zip((0, 14, 21, 23), TEXTS.values(), strict=True):  # the hour where the graph begins
            hours = tuple(Hour(START.replace(hour=first) + timedelta(hours=i), 8 <= (first + i) % 24 < 17, *some) for i, some in enumerate(values))
            found = replace(forecast(fahrenheit=fahrenheit), hours=hours)
            for draw, names, units in ((graphs.temperature, ("temperature", "water"), (found.unit, found.rain_unit)),
                                       (graphs.wind, ("wind", "gusts"), (found.wind_unit,))):
                names = tuple(words[name] for name in names)
                with writing() as texts:
                    draw.__wrapped__(found, graphs.GraphWords(LONG, names, words["days"]), model, page)
                check_texts(texts, model, page)
                said = [text for text, *_more in texts]
                # The names are whole, with their units; each scale has two numbers or more, and a day its name.
                assert {f"{name} ({unit})" for name, unit in zip(names[-len(units):], units, strict=True)} <= set(said), (model.names, said)
                assert sum(text.rstrip("°").lstrip("-").replace(".", "").isdigit() for text in said) >= 2 * len(units)
                assert len(values) < 48 or len(set(words["days"]) & set(said)) >= 2, (model.names, said)


def test_the_numbers_of_the_extremes_are_on_the_graph():
    for model, page in PAGES:
        with writing() as texts:
            graphs.temperature.__wrapped__(forecast(*SPRING), graphs.GraphWords("Lyon", ("a", "b"), ("c",) * 7), model, page)
        values = [value for value, *_more in SPRING]
        assert {f"{round(min(values))}°", f"{round(max(values))}°"} <= {text for text, *_more in texts}, model.names


def blue(image):
    """Where the rain is: the columns of the picture that have its color."""
    image = image.convert("RGB")
    return {x for x in range(image.width) for y in range(image.height)
            if all(abs(a - b) < 30 for a, b in zip(image.getpixel((x, y)), graphs.WATER, strict=True))}


def test_the_rain_is_drawn_where_it_falls():
    """Open-Meteo gives at 15:00 the rain that fell since 14:00: it is between the two."""
    model = of("Cisco 8845")
    dry = [(5, 0, 0, 0)] * 48
    assert not blue(drawn(graphs.temperature, forecast(*dry), model))
    one = blue(drawn(graphs.temperature, forecast(*dry[:24], (5, 3, 0, 0), *dry[25:]), model))
    first = blue(drawn(graphs.temperature, forecast(dry[0], (5, 3, 0, 0), *dry[2:]), model))
    before = blue(drawn(graphs.temperature, forecast((5, 3, 0, 0), *dry[1:]), model))
    step = (max(one) - min(first)) / 24
    assert not before and len(one) <= step + 1 and min(first) < model.size[0] * 0.1 and abs((min(one) + max(one)) / 2 - model.size[0] / 2) < 25


def test_the_rain_before_the_graph_does_not_change_its_scale():
    model = of("Cisco 7975")
    dry, wet = [(5, 0, 0, 0)] * 48, [(5, 0.8, 0, 0)] * 6
    shower = drawn(graphs.temperature, forecast((5, 12, 0, 0), *dry[:2], *wet, *dry[9:]), model)
    assert shower.tobytes() == drawn(graphs.temperature, forecast(*dry[:3], *wet, *dry[9:]), model).tobytes()


def test_a_day_begins_where_the_date_changes():
    """A clock that changes at midnight goes to one: this day begins there. One that goes back shows an hour twice."""
    def begins(*times):
        hours = [Hour(datetime(2026, 4, *time), False, 1, 0, 1, 1) for time in times]
        return [index for index in range(len(hours)) if graphs._begins(hours, index)]

    assert begins((23, 22), (23, 23), (24, 0), (24, 1)) == [2] and begins((24, 0), (24, 1)) == [0]
    assert begins((23, 23), (24, 1), (24, 2)) == [1]
    assert begins((23, 23), (24, 0), (23, 23), (24, 0)) == [1, 3] and begins((25, 1), (25, 2), (25, 2), (25, 3)) == []


def test_a_day_has_its_name_at_the_edges_too():
    for model in (m for m in MODELS if m.pictures):
        for first in (0, 21, 22, 23):  # the hour where the graph begins
            hours = [Hour(datetime(2026, 12, 30, first) + timedelta(hours=i), False, 1, 0, 1, 1) for i in range(48)]
            for words in TEXTS.values():
                texts, font, left = [], graphs._font(max(model.letters, round(model.size[1] * 0.07))), model.size[0] * 0.09
                graphs._hours(texts, hours, words["days"], left, (model.size[0] - 5 - left) / 47, model.size[0] - 5, 0, font, font)
                names = [text for _place, text, *_more in texts if text in words["days"]]
                assert names[:2] == ([words["days"][2], words["days"][3]] if first == 0 else [words["days"][3], words["days"][4]])
                spans = [(x, x + font.getlength(text)) for (x, _y), text, *_more in texts]
                assert spans[0][0] >= 0 and spans[-1][1] <= model.size[0] and all(a[1] < b[0] for a, b in zip(spans, spans[1:], strict=False))


def test_nothing_is_drawn_against_the_edges():
    for model in (m for m in MODELS if m.pictures):
        image = drawn(graphs.temperature, forecast(*[(-30.4 + i, 12.5, 0, 0) for i in range(48)]), model).convert("L")
        width, height = image.size
        assert all(image.getpixel((x, y)) > 200 for y in range(height) for x in (0, width - 1)), model.names
        assert all(image.getpixel((x, y)) > 200 for x in range(width) for y in (0, height - 1)), model.names
