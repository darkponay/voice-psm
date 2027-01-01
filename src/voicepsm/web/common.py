"""What the pages of the menus and those of the services share: the list's deletions, the question before one, a copy, the phones
that may open the record, the address of a menu.

    POST /ui/<menus|services>/delete          Delete Selected: the question, then the deletion
    GET, POST /ui/<...>/<id>/delete           the question, then the deletion
    GET, POST /ui/<...>/<id>/phones           Add Phones: the phones that it is not chosen for yet
    GET /ui/<...>/<id>/picture                its picture, as it is kept; a menu's with its zones
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Session, lists, texts
from voiceapps_client.forms import Cell, Fact, Field, Grid, Group, Row
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import Button, cancel, list_buttons
from voiceapps_client.phones import Phone

from voicepsm import models, pictures
from voicepsm.cucm.services import PREFIX, Subscriber
from voicepsm.phone.views import zones_of
from voicepsm.rooms import ONE_ROOM, TEMPLATE
from voicepsm.store import Catalog, Menu, NewPicture, Picture, Service

log = logging.getLogger(__name__)

DELETE = Button("Delete", "delete")  # of the questions
FORM_FIELDS = 1200  # of a menu's page: 100 entries, and the phones
FORM_SIZE = pictures.LARGEST_FILE + 512 * 1024
MOST_PHONES = 100  # of a record's page
NO_LIST = "The list of CUCM's phones was not read yet. Voice Apps gives it: see Help > Contents, Troubleshooting."
NOT_IN_CUCM = "Not in CUCM"
ON_EVERY_PHONE = "all (Enterprise Subscription)"
ONE_ROOM_ONLY = "A phone of this service opens this room only, unless another service or a menu opens the house, or another room, for it."
HOW_TO_ALLOW = "Subscribe the phones in CUCM. Add Phones is for a phone that opens this service without a subscription."

WHOLE = "whole"  # the last field of a page that has a table (record.html): without it, the form was sent before the page was all there
FILE_NOT_KEPT = "The file was not kept: choose it again."

PICTURE = Field("picture", "Picture File", note=f"PNG or JPEG, {pictures.LARGEST_FILE // 1024 // 1024} MB at most.",
                help="Each phone model receives the picture at its own size and in its own colors, all of it, on white. A file as large as "
                     "the screen of your best phones is enough: 560 x 265 points for an 8845, 298 x 168 for a 7975. A picture that is "
                     f"larger than {pictures.LARGEST[0]} x {pictures.LARGEST[1]} points is reduced to this size.")


@dataclass(frozen=True)
class Kind:
    key: str  # "menu", as in a reference
    path: str
    name: str
    names: str
    topic: str

    @property
    def title(self) -> str:
        return f"{self.name} Configuration"

    @property
    def list_title(self) -> str:
        return f"Find and List {self.names}"

    @property
    def back(self) -> list[tuple[str, str]]:
        return [(self.topic, "Back To Find/List")]


MENU = Kind("menu", "/menus", "Menu", "Menus", "menus")
SERVICE = Kind("service", "/services", "Service", "Services", "services")
KINDS = {"menu": MENU, "service": SERVICE}


def kind_of(ref: str) -> Kind:
    return KINDS[ref.partition(":")[0]]


def path_of(ref: str) -> str:
    """The page of a record."""
    kind, _colon, number = ref.partition(":")
    return f"{KINDS[kind].path}/{number}"


# ----- what templates/record.html draws, and the kit does not ----------------------------------------------------------


@dataclass(frozen=True)
class File(Row):
    accept: str = pictures.ACCEPT


@dataclass(frozen=True)
class Text(Row):
    """Of a field of the kind "pem": the lines are kept as they are typed."""

    lines: int = 6


@dataclass(frozen=True)
class IconRow(Row):
    """A choice of an icon, after the icon that it has now."""

    picture: str = ""  # a key of icons.py


@dataclass(frozen=True)
class IconCell(Cell):
    picture: str = ""


@dataclass(frozen=True)
class LinkRow(Row):
    """A field, and after it a link to what is chosen."""

    link: Cell | None = None


@dataclass(frozen=True)
class Tick:
    """A check box alone in a cell."""

    tick: str  # its name
    value: str
    label: str
    ticked: bool = False


@dataclass(frozen=True)
class Table(Group):
    """A small table whose cells are fields (Row), check boxes (Tick), texts or Cells."""

    columns: Sequence[str] = ()
    cells: Sequence[Sequence[Any]] = ()
    empty: str = ""
    button: Button | None = None  # under it


def shown_by(catalog: Catalog, house: int, room: str = "") -> list[Service]:
    """The services of the template "Home Assistant Room" that show this room of a house; without `room`, any of its rooms."""
    return sorted((service for service in catalog.services.values() if service.template == ONE_ROOM and service.fields["house"] == house
                   and room in ("", service.fields["room"])), key=lambda service: service.name.casefold())


def shows_it(service: Service, what: str = "it") -> str:
    """Said before a room, or its house, is deleted."""
    return f"The service “{service.name}” shows {what}: its phones then say that it no longer exists."


def words_of(subscriber: Subscriber) -> str:
    return f"{subscriber.about or subscriber.device}{' (device profile)' if subscriber.profile else ''}"


def shortened(names: Sequence[str]) -> str:
    more = len(names) - MOST_PHONES
    return ", ".join(names[:MOST_PHONES]) + (f", and {more} more" if more > 0 else "")


class Shared:
    """(a part of Views)"""

    def shared_routes(self) -> list[Route]:
        out = []
        for kind in KINDS.values():
            at = f"/ui{kind.path}"
            out += [
                Route(f"{at}/delete", partial(self._delete_selected, kind), methods=["POST"]),
                Route(f"{at}/{{id:number}}/delete", partial(self._ask_delete, kind)),
                Route(f"{at}/{{id:number}}/delete", partial(self._delete_one, kind), methods=["POST"]),
                Route(f"{at}/{{id:number}}/phones", partial(self._more_phones, kind)),
                Route(f"{at}/{{id:number}}/phones", partial(self._add_phones, kind), methods=["POST"]),
                Route(f"{at}/{{id:number}}/picture", partial(self._see_picture, kind)),
            ]
        return out

    async def _posted(self, request: Request, back: str, **limits: int) -> tuple[Any, Any, Response | None]:
        """(the session, the form, None) of a post; or (None, None, the response to send instead). A form that was already sent
        does nothing again, and leads to `back`. `limits`: read_form()'s."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return None, None, refused
        form, refused = await self.read_form(request, session, back=back, **limits)
        return session, form, refused

    def _change(self, record: Menu | Service) -> str:
        return f"{self.when(record.set_at)} by {record.set_by}"

    def _no_record(self, session: Session, kind: Kind, id: object) -> Response:
        return self.missing(session, title=kind.title, key=id, topic=kind.topic, related=kind.back)

    def _copied_gone(self, kind: Kind) -> tuple[str, str]:
        return ("error", f"Add failed. The {kind.name.lower()} that this page copied was deleted while this page was open. "
                         "The page is empty now: fill it in, then click Save.")

    # ----- deletions --------------------------------------------------------------------------------------------------

    def _lost(self, catalog: Catalog, refs: Iterable[str]) -> list[tuple[str, str]]:
        """What goes with these records, said under the question."""
        refs = set(refs)
        menus = sum(any(e.opens in refs for e in m.entries) for m in catalog.menus.values() if m.ref not in refs)
        phones = len({name for ref in refs for name in self._who_opens(catalog, ref)[0]})
        out = []
        if menus:
            out.append(("warning", texts.plural("The entry of {n} menu that opens it is deleted too.",
                                                "The entries of {n} menus that open it are deleted too.", menus).format(n=menus)))
        if any(self._on_every_phone(ref) for ref in refs):
            out.append(("warning", "Every phone opens it: the keys and the CUCM services that have its address stay."))
        elif phones:
            out.append(("warning", texts.plural("{n} phone opens it: the key or the CUCM service that has its address stays.",
                                                "{n} phones open it: the keys and the CUCM services that have its address stay.",
                                                phones).format(n=phones)))
        for ref in sorted(ref for ref in refs if ref.startswith("service:")):
            for service in self.state.cucm.reading.of(int(ref.partition(":")[2])):
                out.append(("warning", f"The service “{service.name}” stays in CUCM, and the phones that open it say that it was deleted: "
                                       "click Delete from CUCM on its page first."))
            out += [("warning", shows_it(service, "a room of it")) for service in shown_by(catalog, int(ref.partition(":")[2]))
                    if service.ref not in refs]
        return out

    async def _delete_selected(self, kind: Kind, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=kind.path)
        if refused is not None:
            return refused
        catalog = self.state.store.catalog()
        keys = lists.selected(form)
        found = [record for key in keys if (record := catalog.get(f"{kind.key}:{key}"))]
        gone = [("error", texts.gone(key)) for key in keys if not catalog.get(f"{kind.key}:{key}")]
        refs = [record.ref for record in found]
        if not found:
            session.flash += gone or [("error", texts.none_selected(kind.names))]
        elif form.get("action") != "yes":  # the button of the question
            return self.question(
                session, title=kind.list_title, question=texts.delete_several(kind.names), button=DELETE,
                path=f"{kind.path}/delete", back=kind.path, topic=kind.topic, related=kind.back,
                messages=[*self._lost(catalog, refs), *gone], hidden={"selected": [str(record.id) for record in found]},
                groups=[Group(f"{kind.names} to Delete", grid=Grid(("Name", "Description"), [(r.name, r.about) for r in found]))])
        else:
            self.state.store.delete(refs, session.userid)
            log.info("%s deleted %s", session.userid, ", ".join(f"{r.ref} ({r.name})" for r in found))
            session.flash += [("info", texts.records_deleted(len(found))), *gone]
        return self._redirect(kind.path)

    async def _ask_delete(self, kind: Kind, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        catalog = self.state.store.catalog()
        record = catalog.get(f"{kind.key}:{id}")
        if record is None:
            return self._no_record(session, kind, id)
        facts = [Fact("Name", record.name)]
        if used := catalog.used_by(record.ref):
            facts.append(Fact("Used by the Menus", ", ".join(m.name for m in used)))
        phones, subscribed = self._who_opens(catalog, record.ref)
        if self._on_every_phone(record.ref):
            facts.append(Fact("Phones", ON_EVERY_PHONE))
        elif phones:
            facts.append(Fact("Phones", shortened([words_of(subscribed[name]) if name in subscribed else self._phone_words(name)
                                                   for name in phones])))
        return self.question(session, title=kind.title, question=texts.delete_one(kind.name), button=DELETE,
                             path=f"{kind.path}/{id}/delete", back=f"{kind.path}/{id}", topic=kind.topic, related=kind.back,
                             legend=f"{kind.name} Information", facts=facts, messages=self._lost(catalog, [record.ref]))

    async def _delete_one(self, kind: Kind, request: Request) -> Response:
        id = request.path_params["id"]
        session, _form, refused = await self._posted(request, back=kind.path)
        if refused is not None:
            return refused
        record = self.state.store.catalog().get(f"{kind.key}:{id}")
        if record is None:
            return self._no_record(session, kind, id)
        self.state.store.delete([record.ref], session.userid)
        log.info("%s deleted %s (%s)", session.userid, record.ref, record.name)
        session.flash.append(("info", texts.DELETED))
        return self._redirect(kind.path)

    # ----- the phones -------------------------------------------------------------------------------------------------

    def _desk_phones(self) -> list[Phone]:
        """CUCM's phones whose name begins with SEP: the desk phones and the cordless ones."""
        return [phone for key, phone in self.state.phones.phones.items() if key.startswith(PREFIX)]

    def _phone_words(self, name: str) -> str:
        phone = self.state.phones.get(name)
        return (phone.description or phone.name) if phone else name

    def _who_opens(self, catalog: Catalog, ref: str) -> tuple[list[str], dict[str, Subscriber]]:
        """(the phones that open a record by itself, those that are subscribed to it in CUCM first; these ones). The names are in upper
        case. A device profile of Extension Mobility is there as a phone."""
        kind, _colon, number = ref.partition(":")
        reading = self.state.cucm.reading
        subscribed = {s.device.upper(): s for s in reading.subscribed(int(number))} if kind == SERVICE.key else {}
        return [*subscribed, *(name for name in catalog.phones_of(ref) if name not in subscribed)], subscribed

    def _on_every_phone(self, ref: str) -> bool:
        kind, _colon, number = ref.partition(":")
        return kind == SERVICE.key and self.state.cucm.reading.everywhere(int(number))

    def _phones_group(self, catalog: Catalog, record: Menu | Service, ticked: Iterable[str] = ()) -> Table:
        """The phones of a record, on its page: Save takes away those that are ticked. The subscriptions are CUCM's: they have no check
        box."""
        ticked, kind, service = set(ticked), kind_of(record.ref), isinstance(record, Service)
        one_room = service and record.template == ONE_ROOM
        chosen, (names, subscribed) = set(catalog.phones_of(record.ref)), self._who_opens(catalog, record.ref)
        kept = set(sorted(names, key=lambda name: name not in chosen)[:MOST_PHONES])  # those that have a check box, before the others
        cells = []
        for name in (name for name in names if name in kept):
            phone, subscriber = self.state.phones.get(name), subscribed.get(name)
            device, about, model = ((phone.name, phone.description, phone.model) if phone else
                                    (subscriber.device, subscriber.about, subscriber.model) if subscriber else
                                    (name, NOT_IN_CUCM if self.state.phones.ready else "", ""))
            row = [Cell(device, to=f"/phones/{device}" if phone else ""), about,
                   f"{model} (device profile)" if subscriber and subscriber.profile else model, models.of(model).shows if model else ""]
            if service:
                row.append(", ".join([*(["CUCM subscription"] if subscriber else []), *(["PSM"] if name in chosen else [])]))
            if one_room:
                others = self._other_rooms(catalog, record, name)
                row.append(dataclasses.replace(others[0], more=tuple(others[1:])) if others else "")
            cells.append([*row, Tick("remove-phone", name, f"Remove {device}", name in ticked) if name in chosen else ""])
        away = [name for name in names if name not in kept]
        others = "Device > Phones" + (", and CUCM for the device profiles" if any(
            name in subscribed and subscribed[name].profile for name in away) else "")
        return Table("Phones", cells=cells, columns=("Device Name", "Description", "Device Type", "What This Model Shows",
                                                     *(["Allowed By"] if service else []), *(["Also Opens"] if one_room else []), "Remove"),
                     empty="Every phone may open it: see Phones, above." if self._on_every_phone(record.ref) else
                     "No phone may open it yet, except from a menu that opens it.",
                     text=[*([f"And {len(away)} more: see {others}."] if away else []), *([HOW_TO_ALLOW] if service else []),
                           *([ONE_ROOM_ONLY] if one_room else [])],
                     button=Button("Add Phones", to=f"{kind.path}/{record.id}/phones"))

    def _other_rooms(self, catalog: Catalog, record: Service, phone: str) -> list[Cell]:
        """Of a phone that has the service of one room: the houses and the other rooms that it may open too, and why."""
        opened, out = self.state.opened_by(catalog, phone), []
        for other in sorted(catalog.services.values(), key=lambda service: service.name.casefold()):
            if other.ref not in opened or other.id == record.id or other.template not in (TEMPLATE, ONE_ROOM):
                continue
            if phone in catalog.phones_of(other.ref):
                how = "allowed by PSM"
            elif self.state.cucm.reading.everywhere(other.id):
                how = "on all phones"
            elif other.id in self.state.cucm.reading.opened_by(phone):
                how = "subscribed in CUCM"
            else:
                how = "from a menu"
            out.append(Cell(f"{other.name}, {how}", icon="warning", to=path_of(other.ref)))
        return out

    def _address_group(self, record: Menu) -> Group:
        return Group("Address", [Fact("For a Key or a CUCM Service", self._phone_address(record.ref), fixed=True)])

    def _phone_address(self, ref: str) -> str:
        """The address to give to CUCM: the phone writes its own name in the place of #DEVICENAME#."""
        return f"{self.state.config.phone_base_url}/{ref.replace(':', '/')}?name=#DEVICENAME#"

    async def _more_phones(self, kind: Kind, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        catalog = self.state.store.catalog()
        record = catalog.get(f"{kind.key}:{id}")
        if record is None:
            return self._no_record(session, kind, id)
        path = f"{kind.path}/{id}/phones"
        listing = lists.listing(request.query_params, session.lists, "more phones", path=path, search=("about", "name", "model", "owner"),
                                columns=(Column("name", "Device Name"), Column("about", "Description"), Column("model", "Device Type"),
                                         Column("owner", "Owner User ID"), Column("shows", "What This Model Shows")))
        chosen = set(catalog.phones_of(record.ref))
        shown = listing.show([p for p in self._desk_phones() if p.name.upper() not in chosen], {
            "name": lambda p: p.name, "about": lambda p: p.description, "model": lambda p: p.model, "owner": lambda p: p.owner,
            "shows": lambda p: models.of(p.model).shows})
        rows = [ListRow([p.name, p.description, p.model, p.owner, models.of(p.model).shows], key=p.name) for p in shown]
        buttons = [b for b in list_buttons(listing, select=True) if b.word != "Delete Selected"]
        if rows:
            buttons.append(Button("Add Selected", "new", action="add", form="listform"))
        return self.page("voiceapps/findlist.html", session, title=f"Add Phones to “{record.name}”", topic=kind.topic,
                         name="Phones", object="Phones", listing=listing, rows=rows, selected=path,
                         empty="No other phone." if self.state.phones.ready else NO_LIST,
                         buttons=[*buttons, cancel(f"{kind.path}/{id}")], messages=listing.result)

    async def _add_phones(self, kind: Kind, request: Request) -> Response:
        id = request.path_params["id"]
        back = f"{kind.path}/{id}"
        session, form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        ref = f"{kind.key}:{id}"
        if self.state.store.catalog().get(ref) is None:
            return self._no_record(session, kind, id)
        known = {p.name for p in self._desk_phones()}
        names = [name for name in lists.selected(form) if name in known]
        if not names:
            session.flash.append(("error", texts.none_selected("Phones")))
            return self._redirect(f"{back}/phones")
        self.state.store.allow(ref, names)
        log.info("%s lets %s open %s", session.userid, ", ".join(names), ref)
        session.flash.append(("info", texts.UPDATED))
        return self._redirect(back)

    def _phones_to_remove(self, form: Any, catalog: Catalog, ref: str) -> list[str]:
        ticked = {str(name) for name in form.getlist("remove-phone")}
        return [name for name in catalog.phones_of(ref) if name in ticked]

    # ----- the pictures -----------------------------------------------------------------------------------------------

    def _picture_rows(self, catalog: Catalog, record: Menu | Service, error: str = "", required: bool = False,
                      sent: bool = False) -> list[Row | Fact]:
        """The picture that a record has, and the field for another one. `sent`: a file came with the form that is shown again,
        and a browser never sends it twice by itself."""
        kept: Picture | None = catalog.pictures.get(record.picture or 0)
        rows: list[Row | Fact] = []
        if kept:
            words = f"{kept.name}, {kept.width} x {kept.height}"
            rows.append(Fact("Picture", words, to=f"{path_of(record.ref)}/picture" if record.id else ""))
        field = PICTURE if kept or not required else dataclasses.replace(PICTURE, required=True)
        return [*rows, File(field, error=error, note=f"{FILE_NOT_KEPT} {field.note}" if sent and not error else "")]

    async def _uploaded(self, form: Any) -> tuple[NewPicture | None, str]:
        """(the picture of a posted form, what is wrong with it); (None, "") when no file was chosen."""
        file = form.get(PICTURE.name)
        if not isinstance(file, UploadFile) or not file.filename:
            return None, ""
        data = await file.read()
        try:
            return await asyncio.to_thread(pictures.take, file.filename, data), ""
        except pictures.PictureError as problem:
            return None, texts.not_valid(PICTURE.label, str(problem))

    async def _see_picture(self, kind: Kind, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        record = self.state.store.catalog().get(f"{kind.key}:{id}")
        kept = self.state.store.picture(record.picture) if record and record.picture else None
        if kept is None:
            return self._no_record(session, kind, id)
        picture, data = kept
        media_type = picture.type
        if isinstance(record, Menu) and (zones := zones_of(record)):
            data, media_type = await asyncio.to_thread(pictures.with_zones, data, zones), "image/png"
        return Response(data, media_type=media_type, headers=self._headers)


def first_error(cells: Iterable[Any]) -> str:
    """The name of the first field with a mistake in a table, for the cursor; "" when there is none."""
    return next((cell.field.name for cell in cells if isinstance(cell, Row) and cell.error), "")
