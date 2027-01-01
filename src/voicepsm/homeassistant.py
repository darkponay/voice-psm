"""Home Assistant: how the things of a house are now, and what a phone does to them. Voice Apps gives the servers and their tokens
(voiceapps_client.systems).

A press on a phone is never sent twice: when no answer comes, Home Assistant may have obeyed. What a phone then says is what Home
Assistant shows just after, never what was hoped for.

The token of a Home Assistant user can do everything in the house, the locks and the alarms too: Home Assistant has no smaller right.
Only PSM limits what the phones do: to the lines of the rooms, to four kinds of devices (rooms.SWITCHED), and to the scenes that
control nothing else, which is looked at again before each start.

The states and the orders are asked over HTTP. The rooms, which Home Assistant calls areas, are only given by its WebSocket: one
connection for each reading, closed at its end. An account without administrator rights may read them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import ssl
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx
from voiceapps_client.systems import System, SystemClient, SystemProblem, tls_context
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus, WebSocketException

from voicepsm.rooms import START, SWITCH_OFF, Entity, Line, States, active, controlled, domain_of, outside, says_what

log = logging.getLogger(__name__)

LONGEST = 16 * 1024 * 1024  # bytes of the states of a whole house
KEPT_SECONDS = 60  # for the administrators' pages; a phone always sees the states of the moment
PAUSE_SECONDS = 5 * 60  # after a refusal of the token: each one counts as a wrong login, and Home Assistant may ban this server
PRESS_SECONDS = 5  # for all that a press does, the new states included
READ_SECONDS = 1.5  # of them, those that are left to read the states after the order
PATIENCE_SECONDS = 1.5  # until the new state is there
LOOK_SECONDS = 0.4  # between two looks at it
ROOMS_SECONDS = 20  # for a whole reading of the rooms
REFUSALS = (401, 403)

# What a reading of the rooms asks for, in this order. None of them is for administrators only.
COMMANDS = ("get_config", "config/area_registry/list", "config/device_registry/list", "config/entity_registry/list", "get_states")

HTTP, WEBSOCKET = "HTTP", "WebSocket"  # the two ways to ask

# What a press did: a word of phone/texts.py.
ON, OFF, STARTED, MAYBE_STARTED = "on", "off", "started", "maybe_started"
UNSURE, IN_PART, LOST, UNSAFE = "unsure", "in_part", "lost", "unsafe"
DOWN, REFUSED, FORBIDDEN = "ha_down", "ha_refused", "ha_forbidden"


@dataclass(frozen=True)
class Done:
    what: str  # one of these words
    states: States | None = None  # as they are after it; None: Home Assistant did not give them


@dataclass(frozen=True)
class Registries:
    """What Home Assistant knows of its rooms: its lists, as it gives them."""

    areas: Sequence[dict[str, Any]]
    devices: Sequence[dict[str, Any]]
    entities: Sequence[dict[str, Any]]
    states: States


class HomeAssistant:
    """All the servers. Each method may raise SystemProblem, whose text is a sentence for a page."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, connection: Callable[..., Any] = connect) -> None:
        """`transport` and `connection`: for the tests."""
        self._client = SystemClient("voice-psm", transport=transport)
        self._connection = connection
        self._kept: dict[System, tuple[float, States]] = {}
        self._paused: dict[tuple[System, bool], tuple[float, SystemProblem]] = {}  # (the server, is it for the orders?) -> until when
        self._refused: dict[System, SystemProblem] = {}  # the token: it is not sent again before something changes
        # Of the last questions, HTTP's and WEBSOCKET's: (what is said, did the server hear it?).
        self._problems: dict[tuple[System, str], tuple[str, bool]] = {}

    def health(self, systems: tuple[System, ...]) -> str:
        """For GET /health: what the last answer of each of these servers was."""
        if not systems:
            return "no server"
        found = (self._problems.get((system, way), ("", True))[0] for system in systems for way in (HTTP, WEBSOCKET))
        return " ".join(dict.fromkeys(problem for problem in found if problem)) or "no problem"

    def follow(self, systems: tuple[System, ...]) -> None:
        """Forgets what is known of the others: a server was deleted, or has another address or another token."""
        self._kept = {system: value for system, value in self._kept.items() if system in systems}
        self._refused = {system: value for system, value in self._refused.items() if system in systems}
        self._problems = {key: value for key, value in self._problems.items() if key[0] in systems}
        self._paused = {key: value for key, value in self._paused.items() if key[0] in systems}

    async def states(self, system: System, limit: float = 10) -> States:
        """Everything in the house, as it is now."""
        answer = await self._ask(system, "GET", "/api/states", limit)
        try:
            found = await asyncio.to_thread(_read, answer.json)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise self._problem(system, HTTP, SystemProblem(f"“{system.name}” did not answer as a Home Assistant server does.",
                                                            status=answer.status, sent=True)) from None
        self._kept[system] = (time.monotonic(), found)
        return found

    async def recent(self, system: System, limit: float = 10) -> States:
        """The same, as it was a minute ago at most: for the pages."""
        at, found = self._kept.get(system, (0.0, {}))
        return found if system in self._kept and time.monotonic() - at < KEPT_SECONDS else await self.states(system, limit)

    async def press(self, system: System, line: Line, wanted: str) -> Done:
        """Does what a line of a phone is for. `wanted`: START, or ON or OFF: the opposite of what the phone showed. Never raises
        SystemProblem."""
        end = time.monotonic() + PRESS_SECONDS
        return await (self._start(system, line, end) if wanted == START else self._switch(system, line, wanted, end))

    # ----- the orders -------------------------------------------------------------------------------------------------

    async def _switch(self, system: System, line: Line, wanted: str, end: float) -> Done:
        """One order, for the lights of a whole room too."""
        entities = list(line.lights) or [line.entity]
        problem = await self._order(system, f"{domain_of(entities[0])}/turn_{wanted}", list(line.lights) or line.entity, end)
        if problem and not problem.sent and not problem.status:
            return Done(DOWN)

        def there(states: States) -> bool:
            """A lamp that does not answer is not waited for, when others do."""
            answering = [states[id].state for id in entities if id in states and states[id].answers]
            return bool(answering) and all(state == wanted for state in answering)

        states = await self._after(system, end, there, patient=not problem or problem.status not in REFUSALS)
        if problem and problem.status in REFUSALS:
            return Done(FORBIDDEN if states is not None else REFUSED, states)
        if problem and problem.status and line.press == SWITCH_OFF:  # several lamps, and one failed; or they were off already
            return Done(IN_PART, states)
        if states is None:
            return Done(UNSURE)
        if there(states):
            return Done(wanted, states)
        return Done(UNSURE if any(id in states and states[id].answers for id in entities) else LOST, states)

    async def _start(self, system: System, line: Line, end: float) -> Done:
        try:
            states = await self.states(system, end - time.monotonic() - READ_SECONDS)
        except SystemProblem as problem:
            return Done(REFUSED if problem.status in REFUSALS else DOWN)
        scene = states.get(line.entity)
        if scene is None or not scene.answers:
            return Done(LOST, states)
        if why := unsafe(scene, states, line.agreed, line.controls):
            log.warning("%s is not started: %s", line.entity, why)
            return Done(UNSAFE, states)
        problem = await self._order(system, "scene/turn_on", line.entity, end)
        if problem and not problem.sent and not problem.status:
            return Done(DOWN, states)

        def there(now: States) -> bool:
            return line.entity in now and now[line.entity].state != scene.state and active(now[line.entity], now) is not False

        after = await self._after(system, end, there, patient=not problem or not problem.status)
        # The state of a scene is the time of its last start, which Home Assistant writes before it sends anything to the lamps.
        began = after is not None and line.entity in after and after[line.entity].state != scene.state
        if problem and problem.status in REFUSALS:
            return Done(FORBIDDEN if after is not None else REFUSED, after)
        if problem and problem.status:
            return Done(IN_PART, after)
        if problem:
            return Done(MAYBE_STARTED if began else UNSURE, after)
        return Done(STARTED if began or after is None else UNSURE, after)

    async def _order(self, system: System, service: str, entity: str | list[str], end: float) -> SystemProblem | None:
        """Sends one order, once. Returns what went wrong, None when Home Assistant says that it is done."""
        try:
            await self._ask(system, "POST", f"/api/services/{service}", end - time.monotonic() - READ_SECONDS, {"entity_id": entity})
        except SystemProblem as problem:
            log.warning("%s of %s: %s", service, entity if isinstance(entity, str) else ", ".join(entity), problem)
            return problem
        return None

    async def _after(self, system: System, end: float, there: Callable[[States], bool], *, patient: bool) -> States | None:
        """The states after an order: as soon as the new one is there, or as they are when the patience is over."""
        states, last = None, min(end, time.monotonic() + PATIENCE_SECONDS) if patient else 0.0
        while True:
            try:
                states = await self.states(system, max(0.2, end - time.monotonic()))
            except SystemProblem:
                return states
            if there(states) or time.monotonic() + LOOK_SECONDS >= last:
                return states
            await asyncio.sleep(LOOK_SECONDS)

    # ----- the questions ----------------------------------------------------------------------------------------------

    async def _ask(self, system: System, method: str, path: str, limit: float, data: dict | None = None):
        if refused := self._refused.get(system):
            raise SystemProblem(str(refused), status=refused.status)
        key = (system, method == "POST")
        for paused in (key, (system, False)):
            until, problem = self._paused.get(paused, (0.0, None))
            if problem and time.monotonic() < until:
                raise SystemProblem(str(problem), status=problem.status)
        try:
            answer = await self._client.ask(system, method, path, data=data, limit=round(max(0.2, limit), 1), longest=LONGEST)
        except SystemProblem as problem:
            if problem.status in REFUSALS:
                self._paused[key] = (time.monotonic() + PAUSE_SECONDS, problem)
            raise self._problem(system, HTTP, problem) from None
        self._well(system, HTTP)
        return answer

    def _well(self, system: System, way: str) -> None:
        if self._problems.pop((system, way), None):
            log.info("“%s” answers again", system.name)

    def _problem(self, system: System, way: str, problem: SystemProblem) -> SystemProblem:
        """Written once in the log, until something else happens. How long it was waited for is not something else."""
        said = re.sub(r" in [0-9.]+ seconds?\.", " in time.", str(problem))
        before, _heard = self._problems.get((system, way), ("", True))
        self._problems[system, way] = said, problem.sent or bool(problem.status)
        if before != said:
            log.warning("Home Assistant: %s", said)
        return problem

    # ----- the rooms ----------------------------------------------------------------------------------------------------

    async def registries(self, system: System, *, asked: bool = False) -> Registries:
        """The rooms of a house, and the states of the same moment. A token that was refused is not sent again by itself: each time
        counts as a wrong login. `asked`: by an administrator, now."""
        # The pause of a phone does not stop it: this one question, once refused, stops them all.
        if not asked and (refused := self._refused.get(system)):
            raise SystemProblem(str(refused), status=refused.status)
        try:
            found = await self._listen(system)
        except SystemProblem as problem:
            if problem.status in REFUSALS:
                self._refused[system] = problem
                self._paused[system, False] = (time.monotonic() + PAUSE_SECONDS, problem)
            raise self._problem(system, WEBSOCKET, problem) from None
        self._refused.pop(system, None)
        self._paused.pop((system, False), None)
        if asked:  # the account may have more rights now: the next press says it
            self._paused.pop((system, True), None)
        self._well(system, WEBSOCKET)
        if not self._problems.get((system, HTTP), ("", True))[1]:  # it could not be reached: it can now
            self._well(system, HTTP)
        self._kept[system] = (time.monotonic(), found.states)
        return found

    def no_rooms(self, system: System) -> None:
        """Its rooms are not asked for any more: what the last question about them gave counts no longer."""
        self._refused.pop(system, None)
        self._problems.pop((system, WEBSOCKET), None)

    async def _listen(self, system: System) -> Registries:
        name = f"“{system.name}”"
        if not system.secret:
            raise SystemProblem(f"{name} was not asked: its token is not set.")
        try:
            async with asyncio.timeout(ROOMS_SECONDS):
                async with self._connection(**_address(system)) as way:
                    return await self._talk(way, system, name)
        except TimeoutError:
            raise SystemProblem(f"{name} did not give its rooms in {ROOMS_SECONDS} seconds.") from None
        except InvalidStatus as problem:
            status = problem.response.status_code  # said, and not given: the token was not sent, and the phones may go on over HTTP
            raise SystemProblem(f"{name} refuses this server ({status})." if status in REFUSALS else
                                f"{name} does not give its rooms: it answered {status} to the WebSocket connection. A proxy in front of it "
                                "must let WebSocket through.", sent=True) from None
        except (OSError, WebSocketException, ValueError) as problem:  # ValueError: a redirection, which is not followed; no JSON
            raise SystemProblem(f"{name} does not give its rooms: {_why(problem)}.") from None

    @staticmethod
    async def _talk(way: Any, system: System, name: str) -> Registries:
        """What it says first, the token, then all the questions at once."""
        strange = SystemProblem(f"{name} did not give its rooms as a Home Assistant server does.", sent=True)
        hello = await _next(way)
        if hello.get("type") != "auth_required":
            raise strange
        await way.send(json.dumps({"type": "auth", "access_token": system.secret}))
        if (said := await _next(way)).get("type") != "auth_ok":
            raise SystemProblem(f"{name} refuses the token.", status=401, sent=True) if said.get("type") == "auth_invalid" else strange
        for number, command in enumerate(COMMANDS, start=1):
            await way.send(json.dumps({"id": number, "type": command}))
        results: dict[int, Any] = {}
        while len(results) < len(COMMANDS):
            answer = await _next(way)
            number = answer.get("id")
            if answer.get("type") != "result" or not isinstance(number, int) or not 1 <= number <= len(COMMANDS):
                continue
            if not answer.get("success"):
                why = str((answer.get("error") or {}).get("message") or "no reason given")[:200]
                raise SystemProblem(f"{name} does not answer to {COMMANDS[number - 1]}: {why}.", sent=True)
            results[number] = answer.get("result")
        config, areas, devices, entities, states = (results[number] for number in range(1, len(COMMANDS) + 1))
        if isinstance(config, dict) and config.get("state", "RUNNING") != "RUNNING":  # half of the house is not there yet
            raise SystemProblem(f"{name} is starting: its rooms are read once it runs.", sent=True)
        if not all(isinstance(one, list) for one in (areas, devices, entities, states)):
            raise strange
        try:
            return Registries(areas, devices, entities, await asyncio.to_thread(_read, lambda: states))
        except (KeyError, TypeError, AttributeError):
            raise strange from None


def _read(as_json: Callable[[], list]) -> States:
    """In a thread: a large house has megabytes of states."""
    return {one["entity_id"]: Entity(one["entity_id"], str(one["state"]), one.get("attributes") or {}) for one in as_json()}


def unsafe(scene: Entity, states: States, agreed: bool, may: Sequence[str] | None = None) -> str:
    """Why a phone may not start a scene: a sentence, or "" when it may. `may`: all that it may control, for a scene that came by itself
    in a room or that was accepted there: it may have changed since."""
    if found := outside(scene, states):
        return f"it also controls {', '.join(found[:5])}{'...' if len(found) > 5 else ''}"
    # Home Assistant sends nothing to what does not answer. A group whose lamps are all cut no longer names them, and stands for itself.
    if may is not None and (found := [id for id in controlled(scene, states) if id not in may and id in states and states[id].answers]):
        return f"it now also controls {', '.join(found[:5])}{'...' if len(found) > 5 else ''}"
    return "" if agreed or says_what(scene) else "Home Assistant does not say what it controls"


# ----- a WebSocket ------------------------------------------------------------------------------------------------------


def _address(system: System) -> dict[str, Any]:
    """How to reach it. With the host and the port, a redirection to another server is not followed: the token stays here."""
    url = httpx.URL(system.address)
    safe = url.scheme == "https"
    return {"uri": str(url.copy_with(scheme="wss" if safe else "ws", path="/api/websocket")), "host": url.host,
            "port": url.port or (443 if safe else 80), "ssl": tls_context(system.check_certificate) if safe else None, "proxy": None,
            "compression": None, "max_size": LONGEST, "open_timeout": None, "close_timeout": 2, "user_agent_header": "voice-psm"}


async def _next(way: Any) -> dict[str, Any]:
    """Its next message. In a thread: a large house has megabytes of states."""
    found = await asyncio.to_thread(json.loads, await way.recv())
    return found if isinstance(found, dict) else {}


def _why(problem: BaseException | None) -> str:
    while problem is not None:
        if isinstance(problem, ssl.SSLCertVerificationError):
            return f"its certificate is not accepted ({problem.verify_message})"
        if isinstance(problem, ssl.SSLError):
            return "no secure connection could be made (is https right for this port?)"
        if isinstance(problem, socket.gaierror):
            return "its name is not known"
        if isinstance(problem, ConnectionRefusedError):
            return "it refuses the connection"
        if isinstance(problem, OSError):
            return "no connection could be made"
        problem = problem.__cause__ or problem.__context__
    return "no whole answer came from its WebSocket"
