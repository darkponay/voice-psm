"""Home Assistant: how the things of a house are now, and what a phone does to them. Voice Apps gives the servers and their tokens
(voiceapps_client.systems).

A press on a phone is never sent twice: when no answer comes, Home Assistant may have obeyed. What a phone then says is what Home
Assistant shows just after, never what was hoped for.

The token of a Home Assistant user can do everything in the house, the locks and the alarms too: Home Assistant has no smaller right.
Only PSM limits what the phones do: to the lines of the rooms, to four kinds of devices (rooms.SWITCHED), and to the scenes that
control nothing else, which is looked at again before each start.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from voiceapps_client.systems import System, SystemClient, SystemProblem

from voicepsm.rooms import START, SWITCH_OFF, Entity, Line, States, active, domain_of, outside, says_what

log = logging.getLogger(__name__)

LONGEST = 16 * 1024 * 1024  # bytes of the states of a whole house
KEPT_SECONDS = 60  # for the administrators' pages; a phone always sees the states of the moment
PAUSE_SECONDS = 5 * 60  # after a refusal of the token: each one counts as a wrong login, and Home Assistant may ban this server
PRESS_SECONDS = 5  # for all that a press does, the new states included
READ_SECONDS = 1.5  # of them, those that are left to read the states after the order
PATIENCE_SECONDS = 1.5  # until the new state is there
LOOK_SECONDS = 0.4  # between two looks at it
REFUSALS = (401, 403)

# What a press did: a word of phone/texts.py.
ON, OFF, STARTED, MAYBE_STARTED = "on", "off", "started", "maybe_started"
UNSURE, IN_PART, LOST, UNSAFE = "unsure", "in_part", "lost", "unsafe"
DOWN, REFUSED, FORBIDDEN = "ha_down", "ha_refused", "ha_forbidden"


@dataclass(frozen=True)
class Done:
    what: str  # one of these words
    states: States | None = None  # as they are after it; None: Home Assistant did not give them


class HomeAssistant:
    """All the servers. Each method may raise SystemProblem, whose text is a sentence for a page."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = SystemClient("voice-psm", transport=transport)
        self._kept: dict[System, tuple[float, States]] = {}
        self._paused: dict[tuple[System, bool], tuple[float, SystemProblem]] = {}  # (the server, is it for the orders?) -> until when
        self._problems: dict[System, str] = {}  # of the last questions

    def health(self, systems: tuple[System, ...]) -> str:
        """For GET /health: what the last answer of each of these servers was."""
        if not systems:
            return "no server"
        return " ".join(self._problems[system] for system in systems if self._problems.get(system)) or "no problem"

    def follow(self, systems: tuple[System, ...]) -> None:
        """Forgets what is known of the others: a server was deleted, or has another address or another token."""
        for known in (self._kept, self._problems):
            for system in [one for one in known if one not in systems]:
                del known[system]
        self._paused = {key: value for key, value in self._paused.items() if key[0] in systems}

    async def states(self, system: System, limit: float = 10) -> States:
        """Everything in the house, as it is now."""
        answer = await self._ask(system, "GET", "/api/states", limit)
        try:
            found = await asyncio.to_thread(_read, answer.json)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise self._problem(system, SystemProblem(f"“{system.name}” did not answer as a Home Assistant server does.",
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
        problem = await self._order(system, f"{domain_of(line.entity)}/turn_{wanted}", line.entity, end)
        if problem and not problem.sent and not problem.status:
            return Done(DOWN)

        def there(states: States) -> bool:
            return line.entity in states and states[line.entity].state == wanted

        states = await self._after(system, end, there, patient=not problem or problem.status not in REFUSALS)
        if problem and problem.status in REFUSALS:
            return Done(FORBIDDEN if states is not None else REFUSED, states)
        if problem and problem.status and line.press == SWITCH_OFF:  # several lamps, and one failed; or they were off already
            return Done(IN_PART, states)
        if states is None:
            return Done(UNSURE)
        if there(states):
            return Done(wanted, states)
        entity = states.get(line.entity)
        return Done(UNSURE if entity and entity.answers else LOST, states)

    async def _start(self, system: System, line: Line, end: float) -> Done:
        try:
            states = await self.states(system, end - time.monotonic() - READ_SECONDS)
        except SystemProblem as problem:
            return Done(REFUSED if problem.status in REFUSALS else DOWN)
        scene = states.get(line.entity)
        if scene is None or not scene.answers:
            return Done(LOST, states)
        if why := unsafe(scene, states, line.agreed):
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

    async def _order(self, system: System, service: str, entity: str, end: float) -> SystemProblem | None:
        """Sends one order, once. Returns what went wrong, None when Home Assistant says that it is done."""
        try:
            await self._ask(system, "POST", f"/api/services/{service}", end - time.monotonic() - READ_SECONDS, {"entity_id": entity})
        except SystemProblem as problem:
            log.warning("%s of %s: %s", service, entity, problem)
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
            raise self._problem(system, problem) from None
        if self._problems.pop(system, ""):
            log.info("“%s” answers again", system.name)
        return answer

    def _problem(self, system: System, problem: SystemProblem) -> SystemProblem:
        """Written once in the log, until something else happens. How long it was waited for is not something else."""
        said = re.sub(r" in [0-9.]+ seconds?\.", " in time.", str(problem))
        if self._problems.get(system) != said:
            self._problems[system] = said
            log.warning("Home Assistant: %s", said)
        return problem


def _read(as_json: Callable[[], list]) -> States:
    """In a thread: a large house has megabytes of states."""
    return {one["entity_id"]: Entity(one["entity_id"], str(one["state"]), one.get("attributes") or {}) for one in as_json()}


def unsafe(scene: Entity, states: States, agreed: bool) -> str:
    """Why a phone may not start a scene: a sentence, or "" when it may."""
    if found := outside(scene, states):
        return f"it also controls {', '.join(found[:5])}{'...' if len(found) > 5 else ''}"
    return "" if agreed or says_what(scene) else "Home Assistant does not say what it controls"
