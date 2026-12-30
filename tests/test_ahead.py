"""What is asked before a phone does: for which services, how often, and that the phone does not wait."""

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import COLOR_TOUCH, CORDLESS, GRAY, LYON, SITE, TEXT_ONLY, FakeEumetsat, FakeOpenMeteo, place, weather_service
from starlette.testclient import TestClient

from voicepsm import ahead, satellite, weather
from voicepsm.satellite import Map, Satellite
from voicepsm.server import create_app
from voicepsm.store import Entry, Menu
from voicepsm.templates import DISTANCES
from voicepsm.weather import Options, Place, Weather
from voicepsm.web.views import Views

PLACE = place(LYON)
NORTH = Place(2, "North", "", "", 60.0, 5.0)
SMALL = (298, 168)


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
        asks = Satellite(httpx.MockTransport(answer(eumetsat) if answer else eumetsat), clock, lambda: eumetsat.now)
        try:
            return await steps(asks, eumetsat, clock)
        finally:
            await asks.aclose()

    return asyncio.run(go())


def service(state, name, *pages, city=PLACE, **fields):
    return state.store.save_service(weather_service(name, *pages, city=city, **fields), "bjones")


async def turn(state):
    await state.ahead.look()
    await asyncio.gather(state.weather.renew(), state.satellite.renew())


# ----- for which services ---------------------------------------------------------------------------------------------


def test_only_what_a_phone_may_open(server, state):
    sky = service(state, "Clouds", "satellite", around="250", wide=True)
    sun = service(state, "Weather", "days", "hours")
    service(state, "For nobody", city=NORTH)
    assert state.ahead.wanted() == ([], [])
    house = state.store.save_menu(Menu(name="House", entries=(Entry("", f"service:{sky}"), Entry("", f"service:{sun}"))), "bjones")
    state.store.allow(f"menu:{house}", [TEXT_ONLY, "SEP00AA0000FFFF"])  # no pictures; no longer in CUCM
    assert state.ahead.wanted() == ([PLACE], [])
    state.store.allow(f"menu:{house}", [COLOR_TOUCH, CORDLESS])
    places, maps = state.ahead.wanted()
    assert places == [PLACE] and {m.page for m in maps} == {(320, 168), (176, 140)} and len(maps) == 2 * len(DISTANCES)
    assert [m.around for m in maps[::2]] == [250, 125, 500, 1000, 2000]  # what the phones show first, then the nearest zooms


@pytest.mark.parametrize("pages, weathers, maps", [
    ((), 1, 5), (("days",), 1, 0), (("hours",), 1, 0), (("wind",), 1, 0), (("satellite",), 0, 5), (("wind", "satellite"), 1, 5)])
def test_nothing_is_asked_for_a_page_that_is_not_ticked(server, state, meteo, eumetsat, pages, weathers, maps):
    state.store.allow(f"service:{service(state, 'Weather', *pages)}", [COLOR_TOUCH])
    places, wanted = state.ahead.wanted()
    assert (len(places), len(wanted)) == (weathers, maps)
    server.portal.call(turn, state)
    assert bool(meteo.asked) == bool(weathers) and bool(eumetsat.asked) == bool(maps)


def test_after_a_turn_no_phone_waits_for_anything(server, state, meteo, eumetsat):
    state.store.allow(f"service:{service(state, 'Weather')}", [COLOR_TOUCH, GRAY])
    server.portal.call(turn, state)
    asked = len(eumetsat.asked), len(meteo.asked)
    # Two sizes of page, five distances: the borders, and the pictures of the last six hours.
    assert asked == (1 + 2 * 5 * (1 + len(satellite.shown(eumetsat.last))), 1)
    assert not any(name in str(eumetsat.asked) + str(meteo.asked) for name in (COLOR_TOUCH, GRAY, "Lyon"))

    async def everything():
        for page in (SMALL, (298, 144)):
            for around in DISTANCES:
                map, time = Map.of(PLACE, around, page), None
                for _ in satellite.shown(eumetsat.last):
                    answer = await state.satellite.look(map, time)
                    assert answer.sky.lines and await state.satellite.picture(map, answer.sky.asked) == answer.sky
                    time = answer.earlier
                assert time is None
        assert await state.weather.forecast(PLACE)

    server.portal.call(everything)
    server.portal.call(turn, state)
    assert (len(eumetsat.asked), len(meteo.asked)) == asked


def test_after_a_change_of_the_settings_a_phone_does_not_get_what_was_asked_before(server, state, meteo, eumetsat):
    state.store.allow(f"service:{service(state, 'Weather')}", [COLOR_TOUCH])
    clock = state.weather._clock = state.satellite._clock = Clock()
    server.portal.call(turn, state)

    def change(**values):
        state.store.set_settings({**state.store.settings(), **{key.replace("_", "."): value for key, value in values.items()}})
        state.take_options()

    async def phone():
        found, sky = await state.weather.forecast(PLACE), await state.satellite.look(Map.of(PLACE, 500, SMALL))
        return found and found.temperature, sky and sky.sky.at

    assert server.portal.call(phone) == (7, at(12, 10))
    change(weather_on=False, satellite_on=False)
    server.portal.call(turn, state)
    assert server.portal.call(phone) == (None, None)
    clock.now += 5 * 3600
    eumetsat.last, eumetsat.now, meteo.temperature = at(17, 10), at(17, 41), -3.0
    change(weather_on=True, satellite_on=True)
    assert server.portal.call(phone) == (-3, at(17, 10))
    change(weather_units="f")
    server.portal.call(turn, state)
    clock.now += 5 * 3600
    meteo.temperature = 12.0
    server.portal.call(turn, state)
    change(weather_units="c")
    assert server.portal.call(phone)[0] == 12


# ----- the satellite --------------------------------------------------------------------------------------------------


def test_a_phone_gets_what_is_there_while_eumetsat_is_slow():
    slow = []

    def answer(eumetsat):
        async def other(request):
            if slow:
                await asyncio.sleep(60)
            return eumetsat(request)
        return other

    async def steps(asks, eumetsat, clock):
        map = Map.of(PLACE, 500, SMALL)
        asks.follow([map])
        await asks.renew()
        slow.append(True)
        eumetsat.last, eumetsat.now = at(12, 20), at(12, 51)
        clock.now += satellite.FRESH_SECONDS
        renewing = asyncio.create_task(asks.renew())
        await asyncio.sleep(0)
        async with asyncio.timeout(0.5):
            found = await asks.look(map)
            assert (found.sky.at, found.last, found.earlier) == (at(12, 10), True, at(11, 30))
            found = await asks.look(map, found.earlier)
            assert (found.sky.at, found.last, found.earlier) == (at(11, 30), False, at(11))
        renewing.cancel()

    run(steps, answer)


def test_a_day_of_pictures():
    """Each picture is asked once, what no phone may show any more leaves the memory, and the last one is there."""
    maps = [Map.of(PLACE, around, SMALL) for around in DISTANCES]

    async def steps(asks, eumetsat, clock):
        asks.follow(maps)
        for turn in range(24 * 60 // 5):
            now = at(0) + timedelta(minutes=5 * turn)
            eumetsat.now, eumetsat.last = now, now - timedelta(minutes=30 + now.minute % 10)
            clock.now += 300
            await asks.renew()
            assert (await asks.look(maps[turn % 5])).sky.at == eumetsat.last
            assert all((map, time) in asks._kept for map in maps for time in satellite.shown(eumetsat.last))
            assert len(asks._kept) <= len(maps) * 21
        pictures = Counter((params["bbox"], params.get("time")) for params in eumetsat.asked if params["request"] == "GetMap")
        assert set(pictures.values()) == {1}

    run(steps)


def test_little_is_asked_while_eumetsat_does_not_answer():
    async def steps(asks, eumetsat, clock):
        asks.follow([Map.of(PLACE, around, SMALL) for around in DISTANCES])
        eumetsat.last = at(12, 10)
        await asks._new_times()
        eumetsat.down = True
        for _ in range(4):
            asked = len(eumetsat.asked)
            await asks.renew()
            assert len(eumetsat.asked) - asked <= 2 * satellite.GIVE_UP
        eumetsat.down = False
        clock.now += satellite.RETRY_SECONDS + 1
        await asks.renew()
        assert (await asks.look(Map.of(PLACE, 500, SMALL))).sky.lines and asks.problem == ""
        asks.on, asked = False, len(eumetsat.asked)
        clock.now += 9000
        await asks.renew()
        assert len(eumetsat.asked) == asked

    run(steps)


@pytest.mark.parametrize("fails, sizes", [("borders", 4), ("a map", 1)])
def test_what_fails_does_not_keep_the_others_waiting(fails, sizes, caplog):
    """The borders of all the maps, or all the files of one map."""
    maps = [Map.of(PLACE, around, (298 + n, 168)) for n in range(sizes) for around in DISTANCES]
    repaired = []
    caplog.set_level("INFO")

    def answer(eumetsat):
        def other(request):
            bad = request.url.params.get("transparent") if fails == "borders" else request.url.params.get("bbox") == maps[0].box
            return httpx.Response(503) if bad and not repaired else eumetsat(request)
        return other

    async def steps(asks, eumetsat, clock):
        asks.follow(maps)
        good = [map for map in maps if fails == "borders" or map != maps[0]]
        await asks.renew()
        assert all((map, time) in asks._kept for map in good for time in satellite.shown(eumetsat.last))
        asked = 0
        count = asks._ask_map

        async def counted(map, time):
            nonlocal asked
            asked += 1
            await count(map, time)

        asks._ask_map = counted
        for _ in range(120):  # an hour
            await asks.renew()
            clock.now += 30
        assert 0 < asked <= (len(maps) if fails == "borders" else 2) * 12  # every ten minutes at the end
        assert asks.problem == "EUMETSAT refuses the question: HTTP 503"
        repaired.append(True)
        for _ in range(21):
            await asks.renew()
            clock.now += 30
        assert asks.problem == "" and all((map, None) in asks._kept for map in maps)

    run(steps, answer)
    assert [r.getMessage() for r in caplog.records if r.name == "voicepsm.satellite"] == [
        "EUMETSAT refuses the question: HTTP 503", "EUMETSAT answers again"]


def test_too_many_maps(monkeypatch, caplog):
    """The first ones are followed; the others are asked when a phone shows them, and keep their own room."""
    monkeypatch.setattr(satellite, "MOST_FOLLOWED", 2)
    monkeypatch.setattr(satellite, "MOST_KEPT", 4)
    caplog.set_level("INFO")
    maps = [Map.of(PLACE, around, SMALL) for around in DISTANCES]

    async def steps(asks, eumetsat, clock):
        for _ in range(3):
            asks.follow(maps)
        await asks.renew()
        asked = len(eumetsat.asked)
        for map in maps[2:]:
            assert (await asks.look(map)).sky.at == at(12, 10)
        while asks._asking:
            await asyncio.sleep(0)
        assert len(eumetsat.asked) == asked + 3 * 3 and len([key for key in asks._kept if key[0] not in maps[:2]]) == 4
        asks.follow(maps[:2])
        await asks.renew()
        assert len(eumetsat.asked) == asked + 3 * 3

    run(steps)
    assert [r.getMessage().rpartition(": ")[2] for r in caplog.records if "only when a phone" in r.getMessage()] == ["3", "none"]


# ----- the weather ----------------------------------------------------------------------------------------------------


def test_the_weather_is_asked_every_half_hour():
    meteo, clock, slow = FakeOpenMeteo(), Clock(), []

    async def other(request):
        if slow:
            await asyncio.sleep(60)
        return meteo(request)

    async def go():
        asks = Weather(httpx.MockTransport(other), clock)
        asks.follow([PLACE, NORTH, PLACE])
        for _ in range(3):
            await asks.renew()
        assert len(meteo.asked) == 2
        clock.now += weather.FRESH_SECONDS + 1
        slow.append(True)
        renewing = asyncio.create_task(asks.renew())
        await asyncio.sleep(0)
        async with asyncio.timeout(0.5):
            assert (await asks.forecast(PLACE)).temperature == 7  # the one that is there
        renewing.cancel()
        slow.clear()
        await asks.aclose()

        asks, meteo.temperature = Weather(httpx.MockTransport(other), clock), -3.0
        asks.follow([PLACE, NORTH])
        meteo.down, asked = True, len(meteo.asked)
        for expected in (1, 2, 2):  # one question at a time, and not again the one that has just failed
            await asks.renew()
            assert len(meteo.asked) == asked + expected
        clock.now += weather.RETRY_SECONDS  # then the one that waits for the longest time
        await asks.renew()
        clock.now += 1
        await asks.renew()
        assert [params["latitude"] for _host, _path, params in meteo.asked[asked:]] == ["45.75", "60.0", "45.75", "60.0"]
        asked += 2
        meteo.down = False
        clock.now += weather.RETRY_SECONDS + 1
        await asks.renew()
        assert len(meteo.asked) == asked + 4
        asks.options = Options(fahrenheit=True)  # another question
        await asks.renew()
        assert len(meteo.asked) == asked + 6 and (await asks.forecast(NORTH)).unit == "°F" and len(meteo.asked) == asked + 6
        asks.options = Options(on=False)
        clock.now += 9000
        await asks.renew()
        assert len(meteo.asked) == asked + 6
        await asks.aclose()

    asyncio.run(go())


# ----- the service ----------------------------------------------------------------------------------------------------


def test_it_goes_on_after_an_error(state, monkeypatch, caplog):
    monkeypatch.setattr(ahead, "EVERY", 0)
    turns, renewed = [], []

    async def look():
        turns.append(1)
        if len(turns) in (2, 3, 6):
            raise OSError("the disk is full")

    async def renew():
        renewed.append(len(turns))
        await asyncio.sleep(0.02)

    async def go():
        state.ahead.look, state.satellite.renew = look, renew
        watching = asyncio.create_task(state.ahead.watch())
        while len(renewed) < 2:
            await asyncio.sleep(0.001)
        watching.cancel()
        with pytest.raises(asyncio.CancelledError):
            await watching

    asyncio.run(go())
    assert renewed[0] == 1 and renewed[1] > 6  # the services are looked at while a long work goes on, which is not started twice
    assert len([r for r in caplog.records if "asked ahead" in r.getMessage()]) == 2  # once for each series of errors


def test_a_new_service_does_not_wait_for_the_others(state, monkeypatch, meteo, eumetsat):
    """The service as it runs: EUMETSAT is slow, and a weather service is added in the meantime."""
    monkeypatch.setattr(ahead, "EVERY", 0.01)

    async def slow(request):
        await asyncio.sleep(0.05)
        return eumetsat(request)

    state.satellite._transport = httpx.MockTransport(slow)
    state.store.allow(f"service:{service(state, 'Clouds', 'satellite')}", [COLOR_TOUCH])
    with TestClient(create_app(state, Views(state)), base_url=SITE, headers={"X-Voice-Psm-Https": "1"}) as client:
        while len(eumetsat.asked) < 3:
            client.get("/health")
        assert not meteo.asked
        state.store.allow(f"service:{service(state, 'Weather', 'days')}", [COLOR_TOUCH])
        while not meteo.asked:
            client.get("/health")
        assert len(eumetsat.asked) < 40  # of 66
