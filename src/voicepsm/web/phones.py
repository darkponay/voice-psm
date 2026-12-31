"""Device > Phones, and Device > Phone Models.

    GET  /ui/phones                  Find and List Phones: CUCM's, as Voice Apps reads them
    GET  /ui/phones/<name>           one phone: the menus and the services that it may open, their addresses
    POST /ui/phones/<name>/save
    GET  /ui/models                  what each model can show

Nothing is written in CUCM: PSM keeps what is chosen here for each phone, and shows beside it the services that the phone is
subscribed to in CUCM.
"""

from __future__ import annotations

import logging
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Refused, Session, Unavailable, forms, lists, texts
from voiceapps_client.forms import Cell, Fact, Field, Grid, Group, Row
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import SAVE
from voiceapps_client.phones import Phone

from voicepsm import models
from voicepsm.models import MODELS, Model
from voicepsm.phone.texts import LANGUAGES
from voicepsm.store import Catalog, Service
from voicepsm.web.common import KINDS, NO_LIST, WHOLE, kind_of, path_of

log = logging.getLogger(__name__)

PATH = "/phones"
TITLE = "Phone Configuration"
BACK = [("phones", "Back To Find/List")]
COLUMNS = (Column("name", "Device Name"), Column("about", "Description"), Column("model", "Device Type"),
           Column("owner", "Owner User ID"), Column("opens", "Menus and Services", sort=False))
MODEL_COLUMNS = ("Models", "Menus and Texts", "Icons", "Pictures", "Menu on a Picture", "Size of a Page", "Colors")
LOOKS = {models.COLOR: "Color", models.GRAYS: "Grays", models.BLACK_AND_WHITE: "Black and white", "": ""}


def size_words(model: Model) -> str:
    """"298 x 168, wide 320 x 168"."""
    sizes = [("", model.size), ("wide ", model.wide)]
    return ", ".join(f"{word}{size[0]} x {size[1]}" for word, size in sizes if size)


def look_words(model: Model) -> str:
    return LOOKS[model.look] + (f", {model.bits} bits" if model.bits else "")


class PhonePages:
    """(a part of Views)"""

    def phone_routes(self) -> list[Route]:
        return [
            Route(f"/ui{PATH}", self.phone_list),
            Route(f"/ui{PATH}/{{name:str}}", self.phone),
            Route(f"/ui{PATH}/{{name:str}}/save", self.save_phone, methods=["POST"]),
            Route("/ui/models", self.model_list),
        ]

    async def phone_list(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        catalog = self.state.store.catalog()
        listing = lists.listing(request.query_params, session.lists, "phones", path=PATH, columns=COLUMNS,
                                search=("about", "name", "model", "owner", "opens"))

        def opens(phone: Phone) -> list[str]:
            refs = {*catalog.allowed.get(phone.name.upper(), ()), *(service.ref for service in self._subscribed(catalog, phone))}
            return sorted((catalog.get(ref).name for ref in refs), key=str.casefold)

        shown = listing.show(self._desk_phones(), {"name": lambda p: p.name, "about": lambda p: p.description,
                                                   "model": lambda p: p.model, "owner": lambda p: p.owner, "opens": opens})
        rows = [ListRow([Cell(p.name, to=f"{PATH}/{p.name}"), p.description, p.model, p.owner, ", ".join(opens(p))]) for p in shown]
        return self.page("voiceapps/findlist.html", session, title="Find and List Phones", topic="phones", name="Phones",
                         object="Phones", listing=listing, rows=rows, messages=listing.result,
                         empty="No phone in CUCM." if self.state.phones.ready else NO_LIST)

    # ----- one phone --------------------------------------------------------------------------------------------------

    @staticmethod
    def _fields(catalog: Catalog) -> list[Field]:
        """A list of check boxes for the menus, another one for the services."""
        return [Field(kind.topic, kind.names, "checks", tuple(
            (str(r.id), r.name) for r in sorted(records.values(), key=lambda r: r.name.casefold())))
            for kind, records in zip(KINDS.values(), (catalog.menus, catalog.services), strict=True)]

    def _subscribed(self, catalog: Catalog, phone: Phone) -> list[Service]:
        """The services that the phone is subscribed to in CUCM; those of every phone too, and those of who is logged in on it."""
        ids = self.state.cucm.reading.opened_by(phone.name)
        return sorted((s for id, s in catalog.services.items() if id in ids), key=lambda s: s.name.casefold())

    async def _registration(self, name: str) -> list[Fact]:
        """Where CUCM shows the phone: PSM answers it at this address only."""
        try:
            known = (await self.state.phones.addresses([name])).get(name.upper())
        except (Unavailable, Refused):
            known = self.state.phones.address(name)
        if known is None:
            return [Fact("Registration", "Unknown", "warning")]
        if not known.registered:
            return [Fact("Registration", "Not registered", "warning")]
        return [Fact("Registration", f"Registered with {known.node}" if known.node else "Registered"),
                Fact("IP Address", ", ".join(known.ips))]

    async def _phone_page(self, session: Session, phone: Phone, status: int = 200, messages: Any = ()) -> Response:
        registration = await self._registration(phone.name)
        catalog = self.state.store.catalog()
        model = models.of(phone.model)
        chosen = catalog.allowed.get(phone.name.upper(), frozenset())
        protocol = f", {phone.protocol}" if phone.protocol else ""
        rows: list[Row | Fact] = [Row(field, tuple(ref.partition(":")[2] for ref in chosen if ref.startswith(f"{kind.key}:")))
                for field, kind in zip(self._fields(catalog), KINDS.values(), strict=True)]
        if subscribed := self._subscribed(catalog, phone):
            first, *others = (Cell(s.name, to=path_of(s.ref)) for s in subscribed)
            rows.append(Fact("Subscribed in CUCM", first.text, to=first.to, more=tuple(others)))
        records = sorted((catalog.get(ref) for ref in chosen), key=lambda r: (kind_of(r.ref).key, r.name.casefold()))
        groups = [
            Group("Phone Information", [
                Fact("Device Name", phone.name), Fact("Description", phone.description),
                Fact("Device Type", f"{phone.model}{protocol}"), Fact("Owner User ID", phone.owner or "None"),
                Fact("What This Model Shows", model.shows, more=size_words(model)),
                Fact("Language of PSM's Texts", LANGUAGES[self.state.language(phone)]), *registration]),
            Group("Menus and Services on This Phone", rows),
            Group("Addresses for a Key or a CUCM Service", grid=Grid(("Name", "Kind", "Address"), [
                (Cell(r.name, to=path_of(r.ref)), kind_of(r.ref).name, Cell(self._phone_address(r.ref), fixed=True))
                for r in records], empty="Nothing is chosen for this phone yet.")),
        ]
        return self.page("record.html", session, status, title=TITLE, topic="phones", related=BACK, groups=groups,
                         buttons=[SAVE], save=f"{PATH}/{phone.name}/save", digest=forms.digest(sorted(chosen)), messages=messages)

    def _no_phone(self, session: Session, name: str) -> Response:
        return self.missing(session, title=TITLE, key=name[:50], topic="phones", related=BACK,
                            text="" if self.state.phones.ready else NO_LIST)

    async def phone(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        phone = self.state.phones.get(request.path_params["name"])
        return await self._phone_page(session, phone) if phone else self._no_phone(session, request.path_params["name"])

    async def save_phone(self, request: Request) -> Response:
        name = request.path_params["name"]
        session, form, refused = await self._posted(request, back=PATH)
        if refused is not None:
            return refused
        phone = self.state.phones.get(name)
        if phone is None:
            return self._no_phone(session, name)
        catalog = self.state.store.catalog()
        chosen = catalog.allowed.get(phone.name.upper(), frozenset())
        if form.get("digest") != forms.digest(sorted(chosen)):
            return await self._phone_page(session, phone, 409, [("error", texts.changed_meanwhile("This phone"))])
        fields = self._fields(catalog)
        typed = forms.read(fields, form)
        if typed.absent or WHOLE not in form:
            return self._refuse(400, "The form is not complete.")
        # A menu or a service that was deleted while the page was open.
        gone = [("error", texts.gone(id)) for field in fields for id in form.getlist(field.name)
                if id and id not in {value for value, _word in field.choices}]
        wanted = {f"{kind.key}:{id}" for field, kind in zip(fields, KINDS.values(), strict=True) for id in typed.values[field.key]}
        if wanted == chosen:
            session.flash += gone or [("info", texts.NO_CHANGE)]
        else:
            self.state.store.set_phone(phone.name, wanted)
            log.info("%s lets %s open: %s", session.userid, phone.name, ", ".join(sorted(wanted)) or "nothing")
            session.flash += [("info", texts.UPDATED), *gone]
        return self._redirect(f"{PATH}/{phone.name}")

    # ----- the models -------------------------------------------------------------------------------------------------

    async def model_list(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        listing = lists.listing(request.query_params, session.lists, "models", path="/models",
                                columns=[Column(str(i), word, sort=False) for i, word in enumerate(MODEL_COLUMNS)])

        def yes(value: bool) -> str:
            return "Yes" if value else "No"

        rows = [ListRow([", ".join(m.names), yes(m.menus), yes(m.icons), yes(m.pictures),
                         "Touch" if m.touch else "Numbers, then the list" if m.pictures else "No, the list",
                         size_words(m), look_words(m)]) for m in listing.show(MODELS, {})]
        return self.page("voiceapps/findlist.html", session, title="Phone Models", topic="models", name="Phone Models",
                         listing=listing, rows=rows)
