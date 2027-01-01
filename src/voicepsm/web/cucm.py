"""A service of PSM in CUCM, at the bottom of its page: the group "CUCM Service", and what its buttons do.

    GET, POST /ui/services/<id>/cucm/publish       Publish to CUCM: what will be written, then the write
    GET, POST /ui/services/<id>/cucm/update        Update in CUCM: its name and its address, when PSM's are others now
    GET, POST /ui/services/<id>/cucm/delete        Delete from CUCM
    POST      /ui/services/<id>/cucm/refresh       Refresh: CUCM is read now

Each write has its question before. The phones are subscribed in CUCM: PSM writes no subscription.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Session, forms, texts
from voiceapps_client.forms import Fact, Field, Group, Row
from voiceapps_client.pages import Button

from voicepsm.cucm.axl import AxlError
from voicepsm.cucm.services import Changed, InCucm, Unsure, ascii_name, service_name
from voicepsm.rooms import ONE_ROOM, TEMPLATE
from voicepsm.store import Service
from voicepsm.web import rooms
from voicepsm.web.common import ON_EVERY_PHONE, SERVICE, path_of, shortened, words_of

log = logging.getLogger(__name__)

EVERYWHERE = Field("everywhere", "On All Phones", "bool", after="(Enterprise Subscription: this choice cannot change later)")
PUBLISH = "Publish to CUCM"
UPDATE = "Update in CUCM"
DELETE = "Delete from CUCM"
LEGEND = "Service in CUCM"
ON_EVERY = {TEMPLATE: rooms.EVERYWHERE, ONE_ROOM: rooms.EVERYWHERE_ROOM}  # what the question of Publish to CUCM says too

BUSY = "CUCM takes long to answer. PSM goes on: open this page again in a moment to see the result."
NOTHING = "Nothing was written in CUCM."
SUBSCRIBE = "Now subscribe the phones to it in CUCM, then Apply Config."
ON_ALL = "The phones show it after Apply Config or a restart."
OFF_ALL = "The phones no longer list it after Apply Config or a restart."
OLD_NAME = "The phones that are already subscribed keep the old name: change Service Name in the subscription of each one in CUCM."
OLD_ADDRESS = ("Its subscriptions keep the old address: then click “Update Subscriptions” on the page of this service in CUCM, which "
               "restarts the phones that are subscribed to it.")


def _copies(changes: Iterable[str]) -> list[str]:
    """What stays old in the subscriptions after an update. `changes`: AXL's names."""
    changes = set(changes)
    return [*([OLD_NAME] if "newServiceName" in changes else []),
            *([OLD_ADDRESS] if changes & {"serviceUrl", "secureServiceUrl"} else [])]


class CucmPages:
    """(a part of Views)"""

    def cucm_routes(self) -> list[Route]:
        at = f"/ui{SERVICE.path}/{{id:number}}/cucm"
        return [
            Route(f"{at}/publish", self.ask_publish), Route(f"{at}/publish", self.publish, methods=["POST"]),
            Route(f"{at}/update", self.ask_update), Route(f"{at}/update", self.update, methods=["POST"]),
            Route(f"{at}/delete", self.ask_remove), Route(f"{at}/delete", self.remove, methods=["POST"]),
            Route(f"{at}/refresh", self.refresh, methods=["POST"]),
        ]

    def _cucm_group(self, service: Service) -> Group:
        """What CUCM has of this service, as it was read last."""
        cucm, at = self.state.cucm, f"{path_of(service.ref)}/cucm"
        reading = cucm.reading
        found = reading.of(service.id)
        refresh = Button("Refresh", "refresh", post=f"{at}/refresh") if cucm.ready else None
        rows = []
        for known in found:
            rows.append(Fact("Service", f"“{known.name}”, {'enabled' if known.enabled else 'not enabled: no phone shows it'}",
                             "" if known.enabled else "warning", button=Button(DELETE, "delete", to=f"{at}/delete?uuid={known.uuid}")))
            if known.enabled and known.everywhere:
                rows.append(Fact("Phones", ON_EVERY_PHONE))
            if others := [what for _key, what, _old, _new in cucm.differences(known, service.name) if what != "ASCII Service Name"]:
                rows.append(Fact("Not as in PSM", " and ".join(others), "warning",
                                 button=Button(UPDATE, "submit", to=f"{at}/update?uuid={known.uuid}")))
            if old := [s for s in reading.to(known.uuid) if s.opens != service.id]:
                rows.append(Fact("Old Address", f"in the subscription of {shortened([words_of(s) for s in old])}: click “Update "
                                                "Subscriptions” on the page of this service in CUCM, which restarts the phones that are "
                                                "subscribed to it", "warning"))
        if not found:
            rows.append(Fact("Service", "not in CUCM yet", button=Button(PUBLISH, "submit", to=f"{at}/publish") if cucm.ready else None)
                        if reading.at else Fact("Service", "CUCM was not read yet"))
        rows.append(Fact("Service URL", cucm.url(service.id), fixed=True))
        if reading.at:
            rows.append(Fact("Read from CUCM", self.when(reading.at), button=refresh))
        if cucm.problem:
            rows.append(Fact("Last Answer", f"{cucm.problem}.", "error", button=None if reading.at else refresh))
        elif not reading.at:
            rows.append(Fact("Read from CUCM", "not yet", button=refresh))
        return Group("CUCM Service", rows, text=[
            f"The service “{other.name}” of CUCM opens a service with this number on another server: {other.url}. If it is this server, give "
            "it the Service URL above in CUCM, then click “Update Subscriptions” there, which restarts its phones."
            for other in reading.elsewhere(service.id)])

    # ----- the questions ----------------------------------------------------------------------------------------------

    async def _asked(self, request: Request) -> tuple[Session, Service, None] | tuple[None, None, Response]:
        """The page before a write."""
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return None, None, refused
        id = request.path_params["id"]
        service = self.state.store.catalog().services.get(id)
        return (session, service, None) if service else (None, None, self._no_record(session, SERVICE, id))

    async def _read_now(self, session: Session) -> bool:
        """CUCM as it is now, for a question. False: the reason is said."""
        async def read() -> bool:
            try:
                await self.state.cucm.read()
            except AxlError as problem:
                session.flash.append(("error", f"{problem}."))
                return False
            return True

        return bool(await self.bounded(session, read(), BUSY))

    async def _in_question(self, session: Session, service: Service, uuid: str) -> InCucm | None:
        """The service of CUCM that a button named, as it is now. None: the reason is said."""
        if not await self._read_now(session):
            return None
        found = next((s for s in self.state.cucm.reading.of(service.id) if s.uuid == uuid), None)
        if found is None:
            session.flash.append(("error", "CUCM no longer has this service, or it opens something else now."))
        return found

    def _cucm_question(self, session: Session, service: Service, question: str, button: Button, action: str, rows: list[Any],
                       hidden: dict[str, str], messages: list[tuple[str, str]] | None = None) -> Response:
        path = path_of(service.ref)
        return self.question(session, title=SERVICE.title, topic="services", related=SERVICE.back, question=question, button=button,
                             path=f"{path}/cucm/{action}", back=path, groups=[Group(LEGEND, rows)], messages=messages or [],
                             hidden={"seen": forms.digest(service.name), **hidden})

    async def ask_publish(self, request: Request) -> Response:
        session, service, refused = await self._asked(request)
        if refused is not None:
            return refused
        name, plain = service_name(service.name), ascii_name(service.name, service.id)
        return self._cucm_question(
            session, service, "You are about to create this service in CUCM. Continue?", Button(PUBLISH, "submit"), "publish", [
                Fact("Service Name", name), *([Fact("ASCII Service Name", plain)] if plain != name else []),
                Fact("Service URL", self.state.cucm.url(service.id), fixed=True),
                Fact("Service Category", "XML Service"), Fact("Service Type", "Standard IP Phone Service"), Fact("Enable", "Yes"),
                Row(EVERYWHERE, "0")], {}, [("warning", ON_EVERY[service.template])] if service.template in ON_EVERY else None)

    async def ask_update(self, request: Request) -> Response:
        session, service, refused = await self._asked(request)
        if refused is not None:
            return refused
        found = await self._in_question(session, service, request.query_params.get("uuid", ""))
        changes = self.state.cucm.differences(found, service.name) if found else []
        if not changes:
            if found:
                session.flash.append(("info", texts.NO_CHANGE))
            return self._redirect(path_of(service.ref))
        return self._cucm_question(
            session, service, f"You are about to change the service “{found.name}” in CUCM. Continue?", Button(UPDATE, "submit"), "update",
            [Fact(what, f"{old} → {new}" if old else new) for _key, what, old, new in changes],
            {"uuid": found.uuid, "digest": found.digest},
            [("warning", text) for text in _copies(key for key, *_ in changes)] if self.state.cucm.reading.to(found.uuid) else [])

    async def ask_remove(self, request: Request) -> Response:
        session, service, refused = await self._asked(request)
        if refused is not None:
            return refused
        found = await self._in_question(session, service, request.query_params.get("uuid", ""))
        if found is None:
            return self._redirect(path_of(service.ref))
        subscribers = self.state.cucm.reading.to(found.uuid)
        profiles = sum(s.profile for s in subscribers)
        phones, warnings = len(subscribers) - profiles, []
        if phones:
            warnings.append(("warning", texts.plural(
                "{n} phone is subscribed to it: CUCM deletes its subscription too, and restarts it at once.",
                "{n} phones are subscribed to it: CUCM deletes their subscriptions too, and restarts them at once.",
                phones).format(n=phones)))
        if profiles:
            warnings.append(("warning", texts.plural(
                "{n} device profile of Extension Mobility is subscribed to it: CUCM deletes its subscription too.",
                "{n} device profiles of Extension Mobility are subscribed to it: CUCM deletes their subscriptions too.",
                profiles).format(n=profiles)))
        return self._cucm_question(
            session, service, f"You are about to permanently delete the service “{found.name}” from CUCM. It stays in PSM. Continue?",
            Button(DELETE, "delete"), "delete", [
                Fact("Service Name", found.name), Fact("Service URL", found.url, fixed=True),
                Fact("Phones", ON_EVERY_PHONE if found.enabled and found.everywhere else
                     shortened([words_of(s) for s in subscribers]) or "None")],
            {"uuid": found.uuid, "digest": found.digest, "who": self.state.cucm.reading.who(found.uuid)}, warnings)

    # ----- the writes -------------------------------------------------------------------------------------------------

    async def _write_in_cucm(self, request: Request, write: Callable[[Any, Service], Awaitable[Any]],
                             said: Callable[[Any, Service, Any], list[str]], what: str) -> Response:
        """`write(form, service)`: of cucm/services.py. `said(form, service, its result)`: the messages when it is done. `what`: what it
        then is, for the log."""
        id = request.path_params["id"]
        path = f"{SERVICE.path}/{id}"
        session, form, refused = await self._posted(request, back=path)
        if refused is not None:
            return refused
        service = self.state.store.catalog().services.get(id)
        if service is None:
            return self._no_record(session, SERVICE, id)
        if form.get("seen") != forms.digest(service.name):  # the question named another one
            session.flash.append(("error", texts.changed_meanwhile("This service", service.set_by)))
            return self._redirect(path)

        async def work() -> None:
            try:
                result = await write(form, service)
            except (Changed, AxlError) as why:
                log.warning("%s: the service %d (%s) is not %s: %s", session.userid, id, service.name, what, why)
                session.flash.append(("error", f"{why}. {NOTHING}"))
            except Unsure as why:
                log.warning("%s: PSM does not know whether the service %d (%s) is %s: %s", session.userid, id, service.name, what, why)
                session.flash.append(("error", f"{why}, so PSM does not know whether it is done. Look at this page again in a minute, "
                                               "before you try again."))
            else:
                log.info("%s: the service %d (%s) is %s", session.userid, id, service.name, what)
                session.flash += [("info", text) for text in said(form, service, result)]

        await self.bounded(session, work(), BUSY)
        return self._redirect(path)

    def _same(self, service: Service) -> Callable[[], bool]:
        """Is it still in PSM, with the name that the question showed?"""
        def same() -> bool:
            now = self.state.store.catalog().services.get(service.id)
            return now is not None and now.name == service.name

        return same

    async def publish(self, request: Request) -> Response:
        def everywhere(form: Any) -> bool:
            return forms.read([EVERYWHERE], form).values.get(EVERYWHERE.key) is True

        return await self._write_in_cucm(
            request, lambda form, service: self.state.cucm.publish(service.id, service.name, everywhere(form), self._same(service)),
            lambda form, service, _done: [texts.ADDED, f"Service “{service_name(service.name)}” created in CUCM. "
                                                       f"{ON_ALL if everywhere(form) else SUBSCRIBE}"], "created in CUCM")

    async def update(self, request: Request) -> Response:
        return await self._write_in_cucm(
            request, lambda form, service: self.state.cucm.update(service.id, str(form.get("uuid")), str(form.get("digest")), service.name,
                                                                  self._same(service)),
            lambda form, _service, changes: [
                texts.UPDATED, *(_copies(changes) if self.state.cucm.reading.to(str(form.get("uuid"))) else [])], "changed in CUCM")

    async def remove(self, request: Request) -> Response:
        return await self._write_in_cucm(
            request, lambda form, service: self.state.cucm.remove(service.id, str(form.get("uuid")), str(form.get("digest")),
                                                                  str(form.get("who"))),
            lambda _form, _service, done: [texts.DELETED, *(
                ["CUCM restarts the phones that were subscribed to it."] if done.phones else [OFF_ALL] if done.everywhere else [])],
            "deleted from CUCM")

    async def refresh(self, request: Request) -> Response:
        id = request.path_params["id"]
        session, _form, refused = await self._posted(request, back=f"{SERVICE.path}/{id}")
        if refused is not None:
            return refused
        await self._read_now(session)
        return self._redirect(f"{SERVICE.path}/{id}")
