"""The weather: what is asked of Open-Meteo, how often, and what is given when it does not answer."""

import asyncio
from datetime import date, datetime

import httpx
import pytest
from conftest import FakeOpenMeteo

from voicepsm import weather
from voicepsm.weather import Options, Place, Weather, WeatherError

PLACE = Place(1, "Lyon", "Auvergne-Rhône-Alpes", "France", 45.74846, 4.84671)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def run(steps, meteo=None):
    """`steps(weather, meteo, clock)`, in a loop of its own."""
    meteo, clock = meteo or FakeOpenMeteo(), Clock()

    async def go():
        asks = Weather(httpx.MockTransport(meteo), clock)
        try:
            return await steps(asks, meteo, clock)
        finally:
            await asks.aclose()

    return asyncio.run(go())


def test_a_forecast():
    async def steps(asks, meteo, clock):
        found = await asks.forecast(PLACE)
        assert (found.temperature, found.kind, found.daylight, found.unit) == (7, "partly", True, "°C")
        assert [(d.kind, d.low, d.high) for d in found.days] == [("partly", -4, 9), ("rain", 2, 11), ("snow", -12, -3), ("storm", 14, 28)]
        params = meteo.asked[0][2]
        assert params["latitude"] == "45.75" and params["temperature_unit"] == "celsius" and "apikey" not in params
        assert len(found.hours) == weather.HOURS and (found.rain_unit, found.wind_unit) == ("mm", "km/h")
        first, sixth = found.hours[0], found.hours[5]
        assert (first.time, first.daylight, first.temperature, first.rain, first.wind, first.gusts) == (
            datetime(2026, 12, 30, 14), True, 6.0, 0.0, 12.0, 30.0)
        assert (sixth.daylight, sixth.rain, sixth.gusts) == (False, 0.4, None)

    run(steps)


@pytest.mark.parametrize("today, zone, difference, hours", [
    # Open-Meteo gives 14:00, 15:00... in the present difference to UTC, for the 48 hours.
    (date(2026, 3, 28), "Europe/Paris", 3600, {0: "28 14:00", 11: "29 01:00", 12: "29 03:00", 40: "30 07:00"}),
    (date(2026, 10, 24), "Europe/Paris", 7200, {0: "24 14:00", 12: "25 02:00", 13: "25 02:00", 40: "26 05:00"}),
    (date(2026, 4, 23), "Africa/Cairo", 7200, {9: "23 23:00", 10: "24 01:00"}),
    (date(2026, 3, 28), "Nowhere/Land", 3600, {0: "28 14:00", 40: "30 06:00"}),
])
def test_the_hours_are_those_of_the_clocks_of_the_place(today, zone, difference, hours):
    meteo = FakeOpenMeteo()
    meteo.today = today

    def other(request):
        return httpx.Response(200, json={**meteo(request).json(), "timezone": zone, "utc_offset_seconds": difference})

    async def steps(asks, _meteo, clock):
        found = (await asks.forecast(PLACE)).hours
        assert {index: f"{found[index].time:%d %H:%M}" for index in hours} == hours

    run(steps, other)


def test_the_phones_that_ask_together_make_one_question():
    async def steps(asks, meteo, clock):
        found = await asyncio.gather(*(asks.forecast(PLACE) for _ in range(20)))
        assert len(meteo.asked) == 1 and len(set(map(id, found))) == 1
        clock.now += weather.FRESH_SECONDS - 1
        await asks.forecast(PLACE)
        assert len(meteo.asked) == 1
        clock.now += 2
        await asks.forecast(PLACE)
        assert len(meteo.asked) == 2

    run(steps)


def test_the_last_forecast_stays_for_a_while():
    async def steps(asks, meteo, clock):
        first = await asks.forecast(PLACE)
        meteo.down = True
        clock.now += weather.FRESH_SECONDS + 1
        assert await asks.forecast(PLACE) is first and "does not answer" in asks.problem
        asked = len(meteo.asked)
        assert await asks.forecast(PLACE) is first and len(meteo.asked) == asked  # it is not asked at each request
        clock.now += weather.OLDEST_SECONDS
        assert await asks.forecast(PLACE) is None
        meteo.down = False
        clock.now += weather.RETRY_SECONDS + 1
        assert (await asks.forecast(PLACE)).temperature == 7 and asks.problem == ""

    run(steps)


def test_a_customer_s_key_goes_to_the_customers_address_only():
    async def steps(asks, meteo, clock):
        asks.options = Options(fahrenheit=True, key="abc-123")
        found = await asks.forecast(PLACE)
        assert (found.unit, found.rain_unit, found.wind_unit) == ("°F", "in", "mph")
        host, _path, params = meteo.asked[0]
        assert (params["temperature_unit"], params["precipitation_unit"], params["wind_speed_unit"]) == ("fahrenheit", "inch", "mph")
        assert host == "customer-api.open-meteo.com" and params["apikey"] == "abc-123"
        meteo.down = True
        clock.now += weather.FRESH_SECONDS + 1
        await asks.forecast(PLACE)
        assert "abc-123" not in asks.problem

    run(steps)


def test_off_nothing_is_asked():
    async def steps(asks, meteo, clock):
        asks.options = Options(on=False)
        assert await asks.forecast(PLACE) is None and meteo.asked == []

    run(steps)


def test_the_places_of_a_name():
    async def steps(asks, meteo, clock):
        assert [p.words for p in await asks.places("Paris")] == ["Paris, Île-de-France, France", "Paris, Texas, United States"]
        assert await asks.places("Nowhere") == []
        await asks.places("PARIS")
        assert len(meteo.asked) == 2
        assert Place.load(PLACE.dump()) == PLACE
        assert Place(1, "Monaco", "", "Monaco", 1, 1).words == "Monaco"

    run(steps)


@pytest.mark.parametrize("answer, said", [
    (httpx.Response(400, json={"error": True, "reason": "Latitude must be in range"}), "refuses the question: Latitude"),
    (httpx.Response(502, text="<html>"), "not understood (HTTP 502)"),
    (httpx.Response(200, json=[1]), "not understood"),
    (httpx.Response(200, json={"results": [{"id": 1}]}), "not understood"),
])
def test_an_answer_that_is_not_the_one_expected(answer, said):
    async def steps(asks, meteo, clock):
        with pytest.raises(WeatherError) as problem:
            await asks.places("Lyon")
        assert said in str(problem.value) and asks.problem == str(problem.value)
        assert await asks.forecast(PLACE) is None

    run(steps, lambda request: answer)


def test_an_answer_that_cannot_be_read_is_said_once(caplog):
    caplog.set_level("INFO")
    meteo = FakeOpenMeteo()

    def other(request):
        data = meteo(request).json()
        data["daily"]["weather_code"][0] = None
        return httpx.Response(200, json=data)

    async def steps(asks, _meteo, clock):
        for _ in range(3):
            assert await asks.forecast(PLACE) is None
            clock.now += weather.RETRY_SECONDS + 1
        assert [r.getMessage() for r in caplog.records if r.name == "voicepsm.weather"] == ["Open-Meteo's answer is not understood"]

    run(steps, other)


def test_an_answer_that_never_ends(monkeypatch):
    """A few bytes now and then: httpx's own limit starts again at each piece."""
    monkeypatch.setattr(weather, "TIMEOUT", 0.2)

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(0.02)
                yield b" "

    async def steps(asks, _meteo, clock):
        assert await asks.forecast(PLACE) is None and asks.problem == "Open-Meteo does not answer (TimeoutError)"
        assert await asyncio.wait_for(asks.forecast(PLACE), 0.1) is None  # not asked again at once: the phones do not wait

    run(steps, lambda request: httpx.Response(200, stream=Slow()))


def test_a_phone_does_not_wait_for_a_question_that_fails_later(monkeypatch, caplog):
    """It has the last forecast, and the log has the problem once: nothing of asyncio's own."""
    monkeypatch.setattr(weather, "PHONE_WAIT", 0.05)
    monkeypatch.setattr(weather, "TIMEOUT", 0.15)
    meteo, mute = FakeOpenMeteo(), []

    async def other(request):
        if mute:
            await asyncio.sleep(60)
        return meteo(request)

    async def steps(asks, _meteo, clock):
        last = await asks.forecast(PLACE)
        mute.append(True)
        clock.now += weather.FRESH_SECONDS
        for _ in range(2):
            clock.now += weather.RETRY_SECONDS + 1
            assert await asks.forecast(PLACE) is last
            await asyncio.sleep(0.2)
        assert asks.problem == "Open-Meteo does not answer (TimeoutError)"

    run(steps, other)
    assert [(r.name, r.getMessage()) for r in caplog.records if r.levelname in ("WARNING", "ERROR")] == [
        ("voicepsm.weather", "Open-Meteo does not answer (TimeoutError)")]


def test_a_code_that_is_not_known_is_not_a_mistake():
    meteo = FakeOpenMeteo()

    def other(request):
        data = meteo(request).json()
        data["current"]["weather_code"] = 42
        return httpx.Response(200, json=data)

    async def steps(asks, _meteo, clock):
        assert (await asks.forecast(PLACE)).kind == ""

    run(steps, other)
