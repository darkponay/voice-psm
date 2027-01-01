"""The reading of the rooms of Home Assistant: what is in each area, what stays from one reading to the next, the WebSocket."""

import asyncio
import json
import logging
import sqlite3
import ssl
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from voiceapps_client.systems import System, SystemProblem
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from voicepsm.areas import Area, Areas, Reading, read
from voicepsm.homeassistant import HomeAssistant, Registries
from voicepsm.rooms import TEMPLATE, Entity, Room, group_of_lights, with_rooms
from voicepsm.store import Service

HOME = System(id="1", name="Home", kind="homeassistant", address="http://ha.example.net:8123", secret="a-token")


def given(house):
    """What a fake Home Assistant gives."""
    return Registries(house.areas, house.devices, house.entities, {
        one["entity_id"]: Entity(one["entity_id"], one["state"], one["attributes"]) for one in house.states_now()})


@pytest.fixture
def house(assistant):
    """Two rooms; and the states of the other tests, which no registry has."""
    assistant.area("living", "Salon")
    assistant.area("bedroom", "Chambre", temperature_entity_id="sensor.bed_temperature")
    assistant.add("light.sofa", "Salon Canapé", "living", "on")
    assistant.add("light.bed", "Chevet", "bedroom")
    return assistant


# ----- where things are -------------------------------------------------------------------------------------------------


def test_the_area_of_an_entity(house):
    house.devices += [{"id": "d1", "area_id": "bedroom", "parent_device_id": None}, {"id": "d2", "area_id": None, "parent_device_id": "d1"},
                      {"id": "d3", "area_id": None, "parent_device_id": "d3"}, {"id": "d4", "area_id": "gone"}]
    house.add("light.own", "", "living", device="d1")
    house.add("light.device", device="d1")
    house.add("light.part", device="d2")
    house.add("light.lost", device="d3")
    house.add("light.gone", device="d4")
    house.add("light.unknown", device="d9")
    found = read(given(house), None)
    places = {thing.id: thing.area for thing in found.things}
    assert places["light.own"] == "living" and places["light.device"] == places["light.part"] == "bedroom"
    assert places["light.lost"] == places["light.gone"] == places["light.unknown"] == ""
    assert found.areas == (Area("living", "Salon"), Area("bedroom", "Chambre", {"temperature": "sensor.bed_temperature"}))
    assert [thing.id for thing in found.inside("bedroom")] == ["light.bed", "light.device", "light.part"]


def test_what_is_never_in_a_room(house):
    house.add("light.hidden", "", "living", hidden="user")
    house.add("light.disabled", "", "living", disabled="integration")
    house.add("switch.child_lock", "", "living", category="config")
    house.add("sensor.signal", "", "living", category="diagnostic")
    house.add("lock.door", "", "living")
    found = read(given(house), None)
    assert [thing.id for thing in found.inside("living")] == ["light.sofa"]
    assert "light.disabled" not in found.by_id and "lock.door" not in found.by_id and "light.hidden" in found.by_id  # a scene may control it
    written = found.by_id["scene.living_movie"]  # by hand, without a number: no registry has it
    assert (written.key, written.area, written.shown) == ("scene.living_movie", "", False)


def test_a_lamp_without_a_room_is_where_its_only_group_is(house):
    house.add("light.one")
    house.add("light.two")
    house.add("light.group", "", "living", entity_id=["light.one", "light.two"])
    house.add("light.night", "", "bedroom", entity_id=["light.two", "light.bed"])
    found = read(given(house), None)
    assert found.place("light.one") == "living" and found.place("light.two") == "" and found.place("light.bed") == "bedroom"
    assert found.lights["living"] == ["light.sofa", "light.one", "light.group"]


def test_a_group_of_zigbee2mqtt(house):
    """Home Assistant gives its lamps under another name. A lamp of Philips Hue has its own segments there: it is no group."""
    house.add("light.group", "", "living", group_entities=["light.sofa", "light.bed"])
    found = read(given(house), None).by_id["light.group"].entity
    assert found.members == ["light.bed", "light.sofa"] and not group_of_lights(found)


def test_what_is_in_no_room_is_counted(house):
    house.add("scene.free")
    house.add("light.free")
    house.add("light.hidden_free", hidden="user")
    found = read(given(house), None)
    # The states of the other tests are in no registry: four scenes and three lights, two of them in the group that is in no room either.
    assert (found.nowhere("scene"), found.nowhere("light")) == (5, 4)


# ----- from one reading to the next ---------------------------------------------------------------------------------------


def test_home_assistant_starts_again(house):
    """Each thing is not available, then not there, for a while: nothing leaves the rooms, nothing is sorted again."""
    house.add("light.group", "Salon", "living", "on", entity_id=["light.sofa"])
    before = read(given(house), None)
    for id in ("light.group", "light.sofa"):
        house.states[id] = ["unavailable", {"restored": True, "friendly_name": "Salon"}]
    after = read(given(house), before)
    assert after.same(before) and after.by_id["light.group"].entity.members
    del house.states["light.group"]
    assert read(given(house), after).same(before)


def test_what_is_new_enters_once_it_answers(house):
    before = read(given(house), None)
    house.add("light.new", "Neuve", "living", "unavailable")
    first = read(given(house), before)
    assert [thing.id for thing in first.inside("living")] == ["light.sofa"]
    house.states["light.new"][0] = "off"
    second = read(given(house), first)
    assert [thing.id for thing in second.inside("living")] == ["light.sofa", "light.new"]


def test_a_thing_keeps_its_number(house):
    before = read(given(house), None)
    house.entry("light.sofa")["entity_id"] = "light.canape"
    house.states["light.canape"] = house.states.pop("light.sofa")
    after = read(given(house), before)
    assert before.by_id["light.sofa"].key == after.by_id["light.canape"].key == "n-light.sofa"


def test_how_things_are_now_is_not_kept(house):
    """Else the database would be written every minute."""
    house.states["light.sofa"][1] |= {"brightness": 120, "hue_scenes": {"b", "a"}, "lights": ["b", "a"]}
    before = read(given(house), None)
    house.states["light.sofa"] = ["off", {**house.states["light.sofa"][1], "brightness": None, "lights": ["a", "b"]}]
    assert read(given(house), before).same(before) and before.by_id["light.sofa"].attributes == {
        "friendly_name": "Salon Canapé", "lights": ["a", "b"]}
    assert Reading.load(json.loads(json.dumps(before.dump()))) == before


# ----- the servers ------------------------------------------------------------------------------------------------------


def house_of(state, servers):
    return state.store.save_service(with_rooms(Service(name="Maison", template=TEMPLATE), (), automatic=servers), "bjones")


def test_what_is_read_is_kept(state, server, fake, house):
    server.portal.call(state.areas.look)
    assert not house.connections and not state.areas.readings  # no service is filled by this server
    id = house_of(state, [fake.home, "deleted"])
    server.portal.call(state.areas.look)
    again = Areas(state)
    again.load(state.store.kept("areas"))
    assert list(again.readings) == [fake.home] and again.readings == state.areas.readings
    assert "a-token" not in state.store.kept("areas")
    house.down = True
    server.portal.call(state.areas.look)
    assert state.areas.readings[fake.home].area("living") and "it refuses the connection" in state.areas.problems[fake.home]
    state.store.delete([f"service:{id}"], "bjones")
    server.portal.call(state.areas.look)
    again.load(state.store.kept("areas"))
    assert not again.readings


def test_the_database_is_written_when_something_changed(state, server, fake, house, monkeypatch):
    house_of(state, [fake.home])
    written = []
    keep = state.store.keep
    monkeypatch.setattr(state.store, "keep", lambda what, text: (written.append(what), keep(what, text)))
    for _ in range(2):
        server.portal.call(state.areas.look)
    assert written == ["areas"]
    house.area("office", "Bureau")
    server.portal.call(state.areas.look)
    assert written == ["areas"] * 2


def test_a_write_that_fails_is_done_again(state, server, fake, house, monkeypatch):
    house_of(state, [fake.home])
    keep, fails = state.store.keep, [sqlite3.OperationalError("database or disk is full")]
    monkeypatch.setattr(state.store, "keep", lambda what, text: keep(what, text) if not fails else throw(fails.pop()))
    with pytest.raises(sqlite3.OperationalError):
        server.portal.call(state.areas.look)
    server.portal.call(state.areas.look)
    assert fake.home in state.store.kept("areas")


def throw(problem):
    raise problem


def test_the_time_of_the_last_reading_is_kept_at_the_end(state, server, fake, house):
    house_of(state, [fake.home])
    server.portal.call(state.areas.look)
    later = replace(state.areas.readings[fake.home], at="2027-01-19T12:00:00+00:00")
    state.areas.readings[fake.home] = later
    server.portal.call(state.areas.save)
    assert "2027-01-19" not in state.store.kept("areas")  # nothing else changed
    server.portal.call(state.areas.keep_times)
    assert "2027-01-19" in state.store.kept("areas")


def test_what_is_no_longer_asked_is_no_problem(state, server, fake, house):
    """A server that no longer fills rooms, or never did: its phones go on over HTTP."""
    house.refuses = refused(400)
    with pytest.raises(SystemProblem):
        server.portal.call(lambda: state.areas.read(state.houses[0], asked=True))
    assert "it answered 400" in state.house.health(state.houses)
    server.portal.call(state.areas.look)
    assert state.house.health(state.houses) == "no problem"


def test_a_proxy_that_refuses_the_websocket(state, server, fake, house):
    """The token was not sent: the phones are not cut, and the next minute asks again."""
    house_of(state, [fake.home])
    house.refuses = refused(403)
    server.portal.call(state.areas.look)
    assert "refuses this server (403)" in state.areas.problems[fake.home] and server.portal.call(state.house.states, state.houses[0])
    house.refuses = None
    server.portal.call(state.areas.look)
    assert state.areas.readings and not state.areas.problems


def test_a_token_that_is_refused_waits_for_somebody(state, server, fake, house, monkeypatch):
    """Each time counts as a wrong login in Home Assistant, which may then refuse the address of the server for good."""
    monkeypatch.setattr("voicepsm.homeassistant.PAUSE_SECONDS", 0)
    house_of(state, [fake.home])
    house.token = "another"
    for _ in range(3):
        server.portal.call(state.areas.look)
    assert house.logins == 1 and "refuses the token" in state.areas.problems[fake.home]
    with pytest.raises(SystemProblem, match="refuses the token"):
        server.portal.call(state.house.states, state.houses[0])
    assert house.reads == house.wrong == 0  # the phones do not send it either, for as long as it takes
    house.token = "a-token"
    server.portal.call(state.areas.look)
    assert house.logins == 1
    server.portal.call(lambda: state.areas.read(state.houses[0], asked=True))  # the button Refresh
    server.portal.call(state.areas.look)
    assert house.logins == 3 and not state.areas.problems
    house.token = "b-token"
    server.portal.call(state.areas.look)
    state.settings = replace(state.settings, systems=(replace(state.houses[0], secret="b-token"),))
    state.house.follow(state.houses)
    server.portal.call(state.areas.look)
    assert house.logins == 5 and not state.areas.problems  # it was changed in Voice Apps


def test_a_phone_meets_the_refusal_first(state, server, fake, house):
    """Its pause does not stop the reading of the minute, which then stops everything until somebody does something."""
    house_of(state, [fake.home])
    house.token = "another"
    for _ in range(3):
        with pytest.raises(SystemProblem):
            server.portal.call(state.house.states, state.houses[0])
        server.portal.call(state.areas.look)
        state.house._paused.clear()  # five minutes later
    assert (house.wrong, house.logins) == (1, 1)


def test_what_health_says_once_home_assistant_is_back(state, server, fake, house):
    """A phone found nobody: the next reading of the rooms did. What it answered to the phone itself stays said."""
    house_of(state, [fake.home])
    house.down = True
    with pytest.raises(SystemProblem):
        server.portal.call(state.house.states, state.houses[0])
    assert "does not answer" in state.house.health(state.houses)
    house.down = False
    server.portal.call(state.areas.look)
    assert state.house.health(state.houses) == "no problem"
    house.status["GET"] = 502
    with pytest.raises(SystemProblem):
        server.portal.call(state.house.states, state.houses[0])
    server.portal.call(state.areas.look)
    assert "502" in state.house.health(state.houses)


# ----- the WebSocket ----------------------------------------------------------------------------------------------------


def ask(house, system=HOME):
    return asyncio.run(HomeAssistant(httpx.MockTransport(house), house.connection).registries(system))


def test_how_the_server_is_reached(house):
    assert len(ask(house).areas) == 2
    ask(house, replace(HOME, address="https://ha.example.net", check_certificate=False))
    plain, safe = house.connections
    assert (plain["uri"], plain["host"], plain["port"], plain["ssl"]) == ("ws://ha.example.net:8123/api/websocket", "ha.example.net", 8123, None)
    assert (safe["uri"], safe["port"]) == ("wss://ha.example.net/api/websocket", 443) and isinstance(safe["ssl"], ssl.SSLContext)
    assert plain["proxy"] is None and "a-token" not in repr(house.connections)


def refused(status):
    return InvalidStatus(Response(status, "no", Headers(), b""))


@pytest.mark.parametrize("what, said", [
    (lambda house: setattr(house, "running", "STARTING"), "“Home” is starting"),
    (lambda house: setattr(house, "areas", None), "does not answer to config/area_registry/list: Unknown command."),
    (lambda house: setattr(house, "areas", {}), "as a Home Assistant server does"),
    (lambda house: setattr(house, "refuses", refused(403)), "refuses this server (403)"),
    (lambda house: setattr(house, "refuses", refused(404)), "it answered 404 to the WebSocket connection"),
    (lambda house: setattr(house, "refuses", ValueError("cross-origin redirect")), "does not give its rooms"),
    (lambda house: setattr(house, "refuses", TimeoutError()), "did not give its rooms in 20 seconds"),
    (lambda house: setattr(house, "down", True), "does not give its rooms")])
def test_what_may_go_wrong(house, what, said):
    what(house)
    with pytest.raises(SystemProblem) as problem:
        ask(house)
    assert said in str(problem.value) and "a-token" not in str(problem.value)


def test_an_area_that_is_not_one(state, server, fake, house, caplog):
    house_of(state, [fake.home])
    house.areas.append({"name": "Nowhere"})
    for _ in range(2):
        server.portal.call(state.areas.look)
    assert "did not give its rooms as Home Assistant does" in state.areas.problems[fake.home]
    assert sum("did not give its rooms" in record.message for record in caplog.records if record.levelno >= logging.WARNING) == 1


def test_without_a_token(house):
    with pytest.raises(SystemProblem, match="its token is not set"):
        ask(house, replace(HOME, secret=""))
    assert not house.connections


def test_a_real_connection(house):
    """The library and the protocol, on this computer: a large house, then a redirection to another server."""
    for number in range(1500):
        house.add(f"sensor.s{number}", "x" * 900, "living")
    moved, tokens = [], []

    async def answer(way):
        fake = house.connection()
        await way.send(await fake.recv())
        async for text in way:
            tokens.append(text)
            await fake.send(text)
            await way.send(await fake.recv())

    def first(connection, _request):
        return connection.respond(302, "elsewhere") if moved else None

    def address(_connection, _request, response):
        if moved:
            response.headers["Location"] = moved[0]

    async def work():
        async with serve(answer, "127.0.0.1", 0, process_request=first, process_response=address, max_size=None) as server, \
                serve(answer, "127.0.0.1", 0) as other:
            port, elsewhere = (one.sockets[0].getsockname()[1] for one in (server, other))
            system, client = replace(HOME, address=f"http://127.0.0.1:{port}"), HomeAssistant()
            found = await client.registries(system)
            assert len(found.areas) == 2 and len(found.states) > 1500
            moved.append(f"ws://127.0.0.1:{elsewhere}/api/websocket")
            count = len(tokens)
            with pytest.raises(SystemProblem):
                await client.registries(system, asked=True)
            assert len(tokens) == count  # the token did not go there

    asyncio.run(work())


def test_nothing_stops_the_next_minute(state, monkeypatch):
    areas, times = Areas(SimpleNamespace(followed=lambda: 1 / 0, houses=())), []

    async def sleep(seconds):
        times.append(seconds)
        if len(times) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr("voicepsm.areas.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(areas.watch())
    assert times == [60.0] * 3


def test_the_rooms_follow_the_readings(state, server, fake, house):
    id = house_of(state, [fake.home])
    server.portal.call(state.areas.look)
    assert [room.name for room in state.rooms(state.store.catalog().services[id]).shown] == ["Salon", "Chambre"]
    assert state.followed() == {fake.home} and isinstance(state.rooms(state.store.catalog().services[id]).shown[0], Room)
