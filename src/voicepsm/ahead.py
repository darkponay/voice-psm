"""What PSM asks of the services outside before a phone does, so that a phone does not wait for them.

Every half minute, it looks at which services a phone may open: the cities of the weather, and the maps of the satellite, one for
each distance and for each size of page of these phones. weather.py and satellite.py then ask for what is missing or old. A
service that no phone may open costs nothing.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from voicepsm import models
from voicepsm.satellite import Map
from voicepsm.store import Service
from voicepsm.templates import DISTANCES, views
from voicepsm.weather import Place

if TYPE_CHECKING:
    from voicepsm.server import State

log = logging.getLogger(__name__)

EVERY = 30.0  # seconds


class Ahead:
    def __init__(self, state: State) -> None:
        self.state = state
        self._failing: set[Callable] = set()

    async def watch(self) -> None:
        """Until cancelled. The services are looked at while the questions go on: a new one does not wait for the end of them, and
        the weather does not wait for the satellite."""
        works = {self.state.weather.renew: None, self.state.satellite.renew: None}
        async with asyncio.TaskGroup() as group:
            while True:
                await self._try(self.look)
                for work, task in works.items():
                    if task is None or task.done():
                        works[work] = group.create_task(self._try(work))
                await asyncio.sleep(EVERY)

    async def _try(self, work: Callable[[], Awaitable[None]]) -> None:
        """An error does not stop the rest. It is written once, until the work succeeds."""
        try:
            await work()
            self._failing.discard(work)
        except Exception:
            if work not in self._failing:
                log.exception("the weather and the satellite could not be asked ahead")
            self._failing.add(work)

    async def look(self) -> None:
        """Which services may a phone open now? None of those that are off."""
        places, maps = await asyncio.to_thread(self.wanted)
        self.state.weather.follow(places if self.state.weather.options.on else ())
        self.state.satellite.follow(maps if self.state.satellite.on else ())

    def wanted(self) -> tuple[list[Place], list[Map]]:
        """The cities of the weather; the maps of the satellite, those that the phones show first before the others."""
        catalog = self.state.store.catalog()
        places: dict[Place, None] = {}
        shown: dict[tuple[Place, int, models.Size], None] = {}
        for name in sorted(self.state.served(catalog)):
            phone = self.state.phones.get(name)
            if phone is None:  # no longer in CUCM
                continue
            model = models.of(phone.model)
            for ref in sorted(self.state.opened_by(catalog, name)):
                service = catalog.get(ref)
                if not isinstance(service, Service):
                    continue
                if service.template != "weather":
                    continue
                pages, place = {view.key for view in views(service.fields, model.pictures)}, Place.load(service.fields["place"])
                if pages - {"satellite"}:
                    places[place] = None
                if "satellite" in pages:
                    page, _wide = models.page_of(model, service.fields["wide"])
                    assert page  # of a model with pictures
                    shown[(place, int(service.fields["around"]), page)] = None
        maps = [Map.of(place, around, page) for rank in range(len(DISTANCES)) for place, first, page in shown
                for around in sorted(DISTANCES, key=lambda d: abs(DISTANCES.index(d) - DISTANCES.index(first)))[rank:rank + 1]]
        return list(places), maps
