"""The satellite: what is asked of EUMETSAT, how often, which picture a phone receives, and its drawing."""

import asyncio
import io
import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import FakeEumetsat
from PIL import Image, ImageDraw

from voicepsm import pictures, satellite
from voicepsm.models import COLOR, MODELS, of
from voicepsm.satellite import Map, Satellite, Sky
from voicepsm.templates import DISTANCES
from voicepsm.weather import Place

LYON = Place(1, "Lyon", "Auvergne-Rhône-Alpes", "France", 45.74846, 4.84671)
AREA = Map.of(LYON, 500, (298, 168))


def at(hour, minute=0):
    return datetime(2026, 12, 30, hour, minute, tzinfo=UTC)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def run(steps, answer=None):
    """`steps(satellite, eumetsat, clock)`, in a loop of its own."""
    eumetsat, clock = FakeEumetsat(), Clock()

    async def go():
        asks = Satellite(httpx.MockTransport(answer or eumetsat), clock, lambda: eumetsat.now)
        try:
            return await steps(asks, eumetsat, clock)
        finally:
            await asks.aclose()

    return asyncio.run(go())


async def settled(asks):
    """What nobody waits for is asked too."""
    while asks._asking:
        await asyncio.sleep(0)


def test_the_pictures_that_a_phone_may_show():
    times = satellite.shown(at(12, 10))
    assert times[:4] == [at(12, 10), at(11, 30), at(11), at(10, 30)] and times[-1] >= at(12, 10) - satellite.LAST_HOURS - timedelta(minutes=30)
    assert len(times) == 12
    for minute in range(0, 60, 10):  # the half hours of the clock: the same ones for all the last pictures
        times = satellite.shown(at(12, minute))
        assert all(t.minute % 30 == 0 for t in times[1:]) and timedelta(minutes=20) <= times[0] - times[1] < timedelta(minutes=50)
        assert all(a - b == timedelta(minutes=30) for a, b in zip(times[1:], times[2:], strict=False))


def test_the_limits_of_a_map():
    """In the meters of the maps of the web, larger than those of the ground: 1.43 times at the latitude of Lyon."""
    left, bottom, right, top = map(int, AREA.box.split(","))
    assert round((top - bottom) / 1000 * 0.6984) == 1000 and abs((right - left) / (top - bottom) - 298 / 168) < 0.001
    assert "4.84" not in AREA.box and (AREA.latitude, AREA.longitude) == (45.7, 4.8)
    x, y = AREA.point(LYON)
    assert 149 < x < 151 and 82 < y < 84  # to the east and to the north of the middle, by less than two points
    tall = Map.of(LYON, 500, (240, 246))
    left, _bottom, right, _top = map(int, tall.box.split(","))
    assert round((right - left) / 1000 * 0.6984) == 1000  # so many kilometers on each side at least


def test_what_the_satellite_sees():
    def place(latitude, longitude):
        return Place(1, "", "", "", latitude, longitude)

    assert all(satellite.sees(place(*p)) for p in ((45.7, 4.8), (64.1, -21.9), (60.2, 24.9), (-33.9, 18.4), (25.2, 55.3)))
    assert not any(satellite.sees(place(*p)) for p in ((40.7, -74.0), (35.7, 139.7), (-33.9, 151.2), (0, 180), (89, 0)))


def test_the_last_picture_then_the_ones_before():
    async def steps(asks, eumetsat, clock):
        answer = await asks.look(AREA)
        assert (answer.sky.at, answer.last, answer.earlier, answer.later) == (at(12, 10), True, at(11, 30), None) and answer.sky.lines
        await settled(asks)
        assert eumetsat.maps == ["12:10", "11:30"]  # the one before is ready for the softkey
        assert len(eumetsat.asked) == 4  # and the time of the last one, and the borders
        answer = await asks.look(AREA, answer.earlier)
        await settled(asks)
        # The one after is the last one: without its time, which is another one a few minutes later.
        assert (answer.sky.at, answer.last, answer.earlier, answer.later) == (at(11, 30), False, at(11), None)
        assert eumetsat.maps[2:] == ["11:00"]
        assert len(eumetsat.asked) == 5
        answer = await asks.look(AREA, at(6, 30))  # the oldest one
        assert (answer.last, answer.earlier, answer.later) == (False, None, at(7))
        for other in (at(5), at(11, 40), at(13), at(12, 10) - timedelta(days=1)):  # not one of those: the last one
            assert (await asks.look(AREA, other)).sky.at == at(12, 10)

    run(steps)


def test_a_page_of_a_few_minutes_ago_is_still_good():
    """Its softkeys lead to pictures of the time when it was made."""
    async def steps(asks, eumetsat, clock):
        eumetsat.last, eumetsat.now = at(12, 30), at(13, 1)
        assert (await asks.look(AREA, at(7))).earlier == at(6, 30)
        eumetsat.last, eumetsat.now = at(12, 40), at(13, 11)
        clock.now += satellite.FRESH_SECONDS
        await asks.look(AREA)
        assert satellite.shown(at(12, 40))[-1] == at(7)
        answer = await asks.look(AREA, at(6, 30))
        assert (answer.sky.at, answer.last, answer.earlier, answer.later) == (at(6, 30), False, None, at(7))
        other = Map.of(LYON, 250, (298, 168))  # the zoom, and the picture of its page after a restart
        assert (await asks.look(other, at(6, 30))).sky.at == at(6, 30) and (await asks.picture(Map.of(LYON, 125, (298, 168)), at(6, 30)))

    run(steps)


def test_the_last_picture_is_ready_when_the_one_before_is_shown():
    async def steps(asks, eumetsat, clock):
        await asks.look(AREA)
        other = Map.of(LYON, 250, (298, 168))
        await asks.look(other, at(11, 30))
        await settled(asks)
        assert {time for map, time in asks._kept if map == other} == {None, at(11), at(11, 30), at(12, 10)}

    run(steps)


def test_what_is_on_a_phone_stays_in_memory(monkeypatch):
    """The files that were not used for the longest time leave first, never the ones of the answer that is being made."""
    monkeypatch.setattr(satellite, "MOST_KEPT", 6)

    async def steps(asks, eumetsat, clock):
        await asks.look(AREA)
        await settled(asks)
        for around in (125, 250, 1000, 2000):
            await asks.look(Map.of(LYON, around, (298, 168)))
            await settled(asks)
            asked = len(eumetsat.asked)
            assert (await asks.look(AREA)).sky.lines and len(eumetsat.asked) == asked
        del asks._kept[(AREA, None)]  # the borders come back, the memory is full: the clouds stay
        while len(asks._kept) < 6:
            asks._kept[(len(asks._kept), at(12))] = (at(12), b"")
        asks._kept = {(AREA, at(12, 10)): asks._kept.pop((AREA, at(12, 10))), **asks._kept}
        assert (await asks.look(AREA, at(12, 10))).sky.lines

    run(steps)


def test_the_phones_that_ask_together_make_one_question():
    async def steps(asks, eumetsat, clock):
        found = await asyncio.gather(*(asks.look(AREA) for _ in range(20)))
        await settled(asks)
        assert len(eumetsat.asked) == 4 and len({id(a.sky.clouds) for a in found}) == 1
        await asks.look(Map.of(LYON, 250, (298, 168)))
        await settled(asks)
        assert len(eumetsat.asked) == 7  # another map: the same last time

    run(steps)


def test_a_new_picture_is_found_after_a_few_minutes():
    async def steps(asks, eumetsat, clock):
        await asks.look(AREA)
        eumetsat.last, eumetsat.now = at(12, 20), at(12, 51)
        clock.now += satellite.FRESH_SECONDS - 1
        assert (await asks.look(AREA)).sky.at == at(12, 10)
        clock.now += 2
        answer = await asks.look(AREA)
        assert (answer.sky.at, answer.earlier) == (at(12, 20), at(12))
        # The page of the picture before was sent before that: its picture is still given.
        assert (await asks.picture(AREA, at(12, 10))).at == at(12, 10)
        assert await asks.picture(AREA, at(11, 50)) is None

    run(steps)


def test_when_eumetsat_does_not_answer():
    async def steps(asks, eumetsat, clock):
        eumetsat.down = True
        assert await asks.look(AREA) is None and asks.problem == "EUMETSAT does not answer (ConnectError)"
        asked = len(eumetsat.asked)
        assert await asks.look(AREA) is None and len(eumetsat.asked) == asked  # not asked at each request
        eumetsat.down = False
        clock.now += satellite.RETRY_SECONDS + 1
        assert (await asks.look(AREA)).sky.at == at(12, 10) and asks.problem == ""
        await settled(asks)
        eumetsat.down, eumetsat.now = True, at(15)
        clock.now += 9000
        assert (await asks.look(AREA)).sky.at == at(12, 10)  # the last one that PSM has, with its time
        eumetsat.now = at(18, 11)
        assert await asks.look(AREA) is None

    run(steps)


def test_an_earlier_picture_does_not_wait_for_the_time_of_the_last_one(monkeypatch):
    monkeypatch.setattr(satellite, "OLD_PHONE_WAIT", 0.05)
    eumetsat, slow = FakeEumetsat(), []

    async def other(request):
        if slow and request.url.params["request"] == slow[0]:
            await asyncio.sleep(0.2)
        return eumetsat(request)

    async def steps(asks, _eumetsat, clock):
        await asks.look(AREA)
        await settled(asks)
        slow.append("GetCapabilities")
        clock.now += satellite.FRESH_SECONDS + 1
        answer = await asks.look(AREA, at(11, 30))
        assert (answer.sky.at, answer.last, answer.earlier) == (at(11, 30), False, at(11))
        # Nothing takes the place of an earlier picture: the phone waits as long as for a first one.
        slow[0] = "GetMap"
        assert (await asks.look(AREA, at(9))).sky.at == at(9)
        # The last one: the phone waits a little, then shows the one that PSM has.
        eumetsat.last = at(12, 20)
        assert (await asks.look(AREA)).sky.at == at(12, 10)

    run(steps, other)


def test_the_softkeys_go_from_the_picture_that_is_shown():
    """Not from the last one, that EUMETSAT did not give."""
    eumetsat = FakeEumetsat()
    eumetsat.last, eumetsat.now = at(8, 10), at(8, 41)

    def other(request):
        return httpx.Response(502) if "T12:" in request.url.params.get("time", "") else eumetsat(request)

    async def steps(asks, _eumetsat, clock):
        asks._now = lambda: eumetsat.now
        await asks.look(AREA)
        await settled(asks)
        eumetsat.last, eumetsat.now = at(12, 10), at(12, 41)
        clock.now += 9000
        answer = await asks.look(AREA)
        assert (answer.sky.at, answer.last, answer.earlier) == (at(8, 10), True, at(7, 30))
        answer = await asks.look(AREA, answer.earlier)
        assert (answer.sky.at, answer.last, answer.earlier, answer.later) == (at(7, 30), False, at(7), at(8))

    run(steps, other)


def test_a_file_that_is_cut_is_not_kept(caplog):
    eumetsat, cut = FakeEumetsat(), ["image/png"]

    def other(request):
        answer = eumetsat(request)
        if request.url.params.get("format") in cut:
            return httpx.Response(200, headers=answer.headers, content=answer.content[:len(answer.content) // 2])
        return answer

    async def steps(asks, _eumetsat, clock):
        assert (await asks.look(AREA)).sky.lines is None
        assert "EUMETSAT's answer is not the picture" in [r.getMessage() for r in caplog.records]
        await settled(asks)
        cut[0] = "image/jpeg"
        clock.now += satellite.RETRY_SECONDS + 1
        assert (await asks.look(AREA)).sky.lines  # the borders were asked again
        assert await asks.look(Map.of(LYON, 250, (298, 168))) is None
        await settled(asks)
        cut.clear()
        clock.now += satellite.RETRY_SECONDS + 1
        assert (await asks.look(Map.of(LYON, 250, (298, 168)))).sky.at == at(12, 10) and asks.problem == ""

    run(steps, other)


def test_a_new_time_without_its_picture_leaves_the_last_one():
    eumetsat = FakeEumetsat()

    def other(request):
        if "T12:20" in request.url.params.get("time", ""):
            return httpx.Response(502)
        return eumetsat(request)

    async def steps(asks, _eumetsat, clock):
        await asks.look(AREA)
        await settled(asks)
        eumetsat.last = at(12, 20)
        clock.now += satellite.FRESH_SECONDS
        assert (await asks.look(AREA)).sky.at == at(12, 10) and asks.problem == "EUMETSAT refuses the question: HTTP 502"

    run(steps, other)


def test_the_clouds_are_shown_without_the_borders():
    eumetsat = FakeEumetsat()

    def other(request):
        return httpx.Response(500) if "transparent" in str(request.url) else eumetsat(request)

    async def steps(asks, _eumetsat, clock):
        sky = (await asks.look(AREA)).sky
        assert sky.lines is None and drawn(sky, of("Cisco 7975")).size == (298, 168)

    run(steps, other)


def test_a_phone_does_not_wait_for_ever(monkeypatch):
    monkeypatch.setattr(satellite, "PHONE_WAIT", 0.1)
    eumetsat = FakeEumetsat()

    async def slow_borders(request):
        if "transparent" in str(request.url):
            await asyncio.sleep(60)
        return eumetsat(request)

    async def nothing(request):
        await asyncio.sleep(60)

    async def steps(asks, _eumetsat, clock):
        return await asyncio.wait_for(asks.look(AREA), 2)

    assert run(steps, slow_borders).sky.at == at(12, 10)
    assert run(steps, nothing) is None


def test_the_time_is_the_one_of_the_picture():
    """When one is missing, EUMETSAT gives the nearest, and says so."""
    async def steps(asks, eumetsat, clock):
        eumetsat.missing["2026-12-30T11:30:00.000Z"] = "2026-12-30T11:40:00.000Z"
        sky = (await asks.look(AREA, at(11, 30))).sky
        assert (sky.asked, sky.at) == (at(11, 30), at(11, 40))

    run(steps)


@pytest.mark.parametrize("answer, said", [
    (httpx.Response(200, text="<WMS_Capabilities/>"), "EUMETSAT's answer is not understood"),
    (httpx.Response(200, text='<Dimension name="time" default="2026-99-30T12:10:00Z"'), "EUMETSAT's answer is not understood"),
    (httpx.Response(503, text="busy"), "EUMETSAT refuses the question: HTTP 503"),
    (httpx.Response(200, content=b"x" * (satellite.LARGEST_ANSWER + 1)), "EUMETSAT's answer is too large"),
])
def test_an_answer_that_is_not_the_one_expected(answer, said, caplog):
    async def steps(asks, _eumetsat, clock):
        assert await asks.look(AREA) is None and asks.problem == said

    run(steps, lambda request: answer)
    assert [r.getMessage() for r in caplog.records if r.name == "voicepsm.satellite"] == [said]


def test_an_error_in_the_place_of_a_picture():
    eumetsat = FakeEumetsat()

    def other(request):
        found = eumetsat(request)
        return found if "GetCapabilities" in str(request.url) else httpx.Response(200, text="<E/>")

    async def steps(asks, _eumetsat, clock):
        assert await asks.look(AREA) is None and asks.problem == "EUMETSAT's answer is not the picture"

    run(steps, other)


def test_off_nothing_is_asked():
    async def steps(asks, eumetsat, clock):
        asks.on = False
        assert await asks.look(AREA) is None and await asks.picture(AREA, at(12, 10)) is None and eumetsat.asked == []

    run(steps)


def test_the_memory_has_a_limit(monkeypatch):
    monkeypatch.setattr(satellite, "MOST_KEPT", 5)

    async def steps(asks, eumetsat, clock):
        for around in (125, 250, 500, 1000, 2000):
            assert (await asks.look(Map.of(LYON, around, (298, 168)))).sky.clouds
            await settled(asks)
            assert len(asks._kept) <= 5
        eumetsat.now = at(12, 10) + timedelta(days=2)
        eumetsat.last = eumetsat.now - timedelta(minutes=30)
        clock.now += 9000
        await asks.look(AREA)
        await settled(asks)
        assert all(key[1] is None or key[1] > at(23) for key in asks._kept)

    run(steps)


# ----- the drawing ----------------------------------------------------------------------------------------------------


def sky(clouds=(120, 120, 120), lines=True, size=(596, 336)):
    out, borders = io.BytesIO(), io.BytesIO()
    Image.new("RGB", size, clouds).save(out, "JPEG")
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste((255, 255, 255, 255), (size[0] // 4 - 2, 0, size[0] // 4 + 2, size[1]))
    image.save(borders, "PNG")
    return Sky(at(12, 10), at(12, 10), out.getvalue(), borders.getvalue() if lines else None)


def drawn(found, model, name="Lyon"):
    page = model.size
    return Image.open(io.BytesIO(pictures.satellite(found, "13:10", name, (page[0] / 2, page[1] / 2), (200, page[0] * 0.15), model,
                                                    page))).convert("RGB")


def test_a_picture_on_every_model():
    for model in (m for m in MODELS if m.pictures):
        for clouds in ((200, 200, 200), (20, 20, 25)):  # by day, by night
            plain, whole = drawn(sky(clouds, lines=False), model), drawn(sky(clouds), model)
            x, y = model.size[0] // 4, model.size[1] * 4 // 5
            assert whole.size == model.size
            before, after = plain.getpixel((x, y)), whole.getpixel((x, y))
            assert max(abs(a - b) for a, b in zip(before, after, strict=True)) > 60, (model.names, clouds, before, after)
            assert model.look != COLOR or after[0] > after[2] + 80  # yellow
            assert min(whole.getpixel((model.size[0] // 2, model.size[1] // 2))) > 200  # the city


def test_the_scale_of_a_map():
    """A round number of kilometers, seen on every page at every distance, and as long as the ground says."""
    for page in {size for model in MODELS if model.pictures for size in (model.size, model.wide) if size}:
        for around in DISTANCES:
            for latitude in (0.0, 45.7, -33.9, 64.1):
                map = Map(latitude, 4.8, around, page)
                length, points = map.scale
                assert length in satellite.SCALES and page[0] * 0.075 <= points <= page[0] * 0.2, (page, around)
                east = replace(LYON, latitude=latitude, longitude=4.8 + length / (111.32 * math.cos(math.radians(latitude))))
                assert map.point(east)[0] - page[0] / 2 == pytest.approx(points, rel=0.01)
    assert Map(45.7, 4.8, 500, (298, 168)).scale == (200, pytest.approx(33.6))


def test_the_scale_is_drawn_on_every_model():
    for model in (m for m in MODELS if m.pictures):
        for clouds in ((230, 230, 230), (20, 20, 25)):  # by day, by night
            image = drawn(sky(clouds, lines=False), model).convert("L")
            size = max(model.letters, min(24, round(model.size[1] * 0.08)))
            left, right = round(size * 0.5), round(size * 0.5 + model.size[0] * 0.15)
            rows = [y for y in range(image.height - size * 2, image.height)
                    if min(image.getpixel((x, y)) for x in range(left + 1, right)) > 200 and image.getpixel((left - 1, y)) < 100
                    and min(image.getpixel((right + more, y)) for more in (1, 2)) < 100]
            assert rows, (model.names, clouds)  # a white line of this length, with a dark edge at both ends


def test_the_number_of_the_scale(monkeypatch):
    """The kilometers of the map, in letters."""
    written, text = [], ImageDraw.ImageDraw.text
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", lambda draw, at, words, *more, **how: (written.append(words),
                                                                                           text(draw, at, words, *more, **how))[1])
    pictures.satellite.cache_clear()  # another test may have drawn the same picture
    for model in (m for m in MODELS if m.pictures):
        written.clear()
        drawn(sky(lines=False), model)
        assert "200 km" in written, model.names


def test_a_long_name_stays_on_the_picture():
    for model in (m for m in MODELS if m.pictures):
        image = drawn(sky(lines=False), model, "Saint-Remy-en-Bouzemont-Saint-Genest-et-Isson").convert("L")
        assert all(100 < image.getpixel((image.width - 1, y)) < 140 for y in range(image.height)), model.names


def test_a_picture_that_cannot_be_read():
    for broken in (Sky(at(12), at(12), b"\xff\xd8\xff", None), Sky(at(12), at(12), sky().clouds, b"<svg/>")):
        with pytest.raises(pictures.PictureError):
            drawn(broken, of("Cisco 7975"))
