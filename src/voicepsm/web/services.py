"""Services > Services.

    GET  /ui/services            Find and List Services
    GET  /ui/services/new        Add New: the choice of the template; then, with ?template=<key>, a new service; with
                                 ?copy=<id>, a new service with the values of this one
    POST /ui/services/new        its button Save
    GET  /ui/services/<id>       one service: what its template asks for, the service in CUCM (web/cucm.py), its phones. With
                                 ?places=1, the places that have the name of its city, to choose another one
    POST /ui/services/<id>/save

A city is looked up when it is saved, and when its other places are asked for. When several places have its name, the page shows them, and the next Save keeps the one
that is chosen: the phones never choose.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Session, forms, lists, texts
from voiceapps_client.forms import Cell, Fact, Field, Group, Row
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import SAVE, Button, add_new, delete, list_buttons

from voicepsm import rooms, satellite
from voicepsm.automatic import Rooms
from voicepsm.phone.xml import LONGEST_TITLE
from voicepsm.store import Catalog, NameTaken, NewPicture, Service
from voicepsm.templates import TEMPLATES, VIEWS, Template
from voicepsm.weather import Place, WeatherError
from voicepsm.web.automatic import AUTOMATIC, ROOMS_CHANGED
from voicepsm.web.common import FORM_FIELDS, FORM_SIZE, PICTURE, SERVICE, WHOLE, LinkRow, Text, path_of, shown_by
from voicepsm.web.rooms import NO_SERVER, order_fields, ticked

log = logging.getLogger(__name__)

NAME = Field("name", "Name", required=True, size=32, longest=LONGEST_TITLE,
             help="In the menus, and at the top of the phone's screen, where a picture may cover it. No other service has it.")
ABOUT = Field("about", "Description", longest=128, help="For the administrators. The phones do not show it.")
FIELDS = (NAME, ABOUT)
TEMPLATE = Field("template", "Template", "choice", tuple((t.key, f"{t.name}: {t.about[0].lower()}{t.about[1:]}")
                                                         for t in TEMPLATES.values()), required=True)
COLUMNS = (Column("name", "Name"), Column("about", "Description", sort=False), Column("template", "Template"),
           Column("menus", "Menus", sort=False), Column("phones", "Phones"))

ROOM = Field("room", "Room", "choice", required=True,
             help="One of the rooms of the houses: of the services made from the template “Home Assistant”. The phones of this service see "
                  "this room, and nothing else of the house.")
ROOM_IN_HELP = dataclasses.replace(ROOM, kind="text")  # without "Allowed values"

FIRST_VALUES = {"around": "500", **{view.key: True for view in VIEWS}}  # of the fields of a new service that are not empty

SEVERAL = "Several places have this name: choose one, then click Save."
OTHERS = "Choose a place, then click Save."
NO_OTHER = "No other place has this name."
NO_CITY = "No place has this name. Try the name alone, without its region or its country."
OFF = "Open-Meteo is off: turn it on in System > Settings to look up a city."
WEATHER_OFF = "Open-Meteo is off in System > Settings: the phones say that the weather is not available."
SATELLITE_OFF = "EUMETSAT is off in System > Settings: the phones say that the satellite picture is not available."
NO_PAGE = "Choose at least one page of the phones."
NOT_YET = "Home Assistant was not read yet: try again in a minute."
NO_ROOM = "No service of the template “Home Assistant” has a room yet: add the house and its rooms first."
ROOM_GONE = "The room of this service no longer exists: its phones say so. Choose another one, then click Save."
NOT_SEEN = ("The satellite does not see this city: it is above the equator, south of Ghana, and this city is too far from there. "
            "Untick Satellite Picture.")


@dataclass(frozen=True)
class Offered:
    """A room, in the list of the field Room."""

    house: int  # the id of the service
    key: str
    name: str
    words: str
    there: bool = True  # False: Home Assistant no longer has it

    @property
    def fields(self) -> dict[str, Any]:
        """Of the service that shows it. `called`: its name then, to say when it is another one."""
        return {"house": self.house, "room": self.key, "called": self.name}


def place_field(places: Iterable[Place]) -> Field:
    return Field("place", "Place", "choice", tuple((str(place.id), place.words) for place in places), required=True)


class ServicePages:
    """(a part of Views)"""

    def service_routes(self) -> list[Route]:
        at = f"/ui{SERVICE.path}"
        return [
            Route(at, self.service_list),
            Route(f"{at}/new", self.new_service),
            Route(f"{at}/new", self.save_new_service, methods=["POST"]),
            Route(f"{at}/{{id:number}}", self.service),
            Route(f"{at}/{{id:number}}/save", self.save_service, methods=["POST"]),
        ]

    async def service_list(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        catalog = self.state.store.catalog()
        listing = lists.listing(request.query_params, session.lists, "services", path=SERVICE.path,
                                search=("name", "about", "template", "menus"), columns=COLUMNS)
        menus = {id: [m.name for m in catalog.used_by(service.ref)] for id, service in catalog.services.items()}
        reading = self.state.cucm.reading
        phones = {id: math.inf if reading.everywhere(id) else len(self._who_opens(catalog, service.ref)[0])
                  for id, service in catalog.services.items()}
        shown = listing.show(catalog.services.values(), {
            "name": lambda s: s.name, "about": lambda s: s.about, "template": lambda s: TEMPLATES[s.template].name,
            "menus": lambda s: menus[s.id]}, {"phones": lambda s: phones[s.id]})
        rows = [ListRow([Cell(s.name, to=path_of(s.ref)), s.about, TEMPLATES[s.template].name, ", ".join(menus[s.id]),
                         "All" if phones[s.id] == math.inf else phones[s.id]], key=str(s.id)) for s in shown]
        return self.page("voiceapps/findlist.html", session, title=SERVICE.list_title, topic="services", name="Services",
                         object="Services", listing=listing, rows=rows, selected=f"{SERVICE.path}/delete", empty="No service yet.",
                         buttons=list_buttons(listing, add=f"{SERVICE.path}/new", select=True), messages=listing.result)

    # ----- one service ------------------------------------------------------------------------------------------------

    def _service_page(self, session: Session, catalog: Catalog, service: Service, status: int = 200, *,
                      typed: forms.Typed | None = None, places: Iterable[Place] = (), away: Iterable[str] = (), rooms_away: Iterable[str] = (),
                      picture_error: str = "", sent: bool = False, copy: Service | None = None,
                      messages: Iterable[tuple[str, str]] = ()) -> Response:
        """`service`: as it is saved; a new one has the id 0. `copy`: the service that a new one is a copy of. `places`: those that
        have the name of the city, to choose one. The others are of a form that is shown again: what was typed, the phones and the
        rooms that were ticked, was a file sent with it?"""
        template = TEMPLATES[service.template]
        shown = {f.key: forms.as_text(f, getattr(service, f.key)) for f in FIELDS}
        shown |= {f.key: forms.as_text(f, service.fields.get(f.key, FIRST_VALUES.get(f.key))) for f in template.fields}
        errors: Mapping[str, str] = {}
        if typed is not None:
            shown, errors = {**shown, **typed.texts}, typed.errors
        info: list[Any] = [Row(f, shown[f.key], errors.get(f.key, "")) for f in FIELDS]
        info.append(Fact("Template", template.name))
        if service.id:
            info.append(Fact("Modified", self._change(service)))
        frames: list[tuple[str, list[Any]]] = [(name, [
            (Text if field.kind == "pem" else Row)(field, shown[field.key], errors.get(field.key, "")) for field in fields])
            for name, fields in template.groups]
        rows = frames[0][1] if frames else []
        if template.picture:
            rows[:0] = self._picture_rows(catalog, service, picture_error, required=True, sent=sent)
        places = list(places)
        if places:
            known = str(service.fields["place"]["id"]) if service.fields.get("place") and typed is None else ""
            rows.append(Row(place_field(places), shown.get("place") or known or str(places[0].id), errors.get("place", "")))
        elif template.city and service.fields.get("place") and typed is None:
            rows.append(Fact("Place", Place.load(service.fields["place"]).words, more=(
                Cell("Choose another place with this name", to=f"{path_of(service.ref)}?places=1"),) if service.id else ""))
        groups: list[Group] = [Group("Service Information", info), *(Group(name, rows) for name, rows in frames)]
        messages = list(messages)
        house = self.state.rooms(service) if template.key == rooms.TEMPLATE else None
        if house:
            groups += [self._automatic_group(house, typed), self._rooms_group(house, typed, rooms_away)]
            if not self.state.houses:
                messages.append(("warning", NO_SERVER))
        if template.key == rooms.ONE_ROOM:
            row, problem = self._room_row(catalog, service, typed)
            groups.append(Group("Home Assistant Settings", [row]))
            if problem:
                messages.append(("warning", problem))
        if errors or picture_error:
            wrong = {**errors, **({PICTURE.key: picture_error} if picture_error else {})}
            wanted = [*FIELDS, PICTURE, *template.fields, place_field(places),
                      AUTOMATIC, ROOM, *(order_fields(house) if house else ())]
            messages.append(("error", forms.refused(wrong, wanted, new=not service.id)))
        if typed is None and template.key == "weather":
            ticked = {view.key for view in VIEWS if shown[view.key] == "1"}
            if ticked - {"satellite"} and not self.state.weather.options.on:
                messages.append(("warning", WEATHER_OFF))
            if "satellite" in ticked and not self.state.satellite.on:
                messages.append(("warning", SATELLITE_OFF))
        common: dict[str, Any] = {"title": SERVICE.title, "topic": "services", "related": SERVICE.back, "upload": template.picture}
        listed = {"listed": " ".join(one.room.key for one in house.every)} if house else {}  # the rooms, in the order of their numbers
        if not service.id:
            return self.page("record.html", session, status, new=True, buttons=[SAVE], save=f"{SERVICE.path}/new", groups=groups,
                             hidden={"template": template.key, **listed, **({"copy": copy.id, "copied": self._seen_service(copy)} if copy else {})},
                             messages=messages, **common)
        path = path_of(service.ref)
        if used := catalog.used_by(service.ref):
            info.append(Fact("Used by the Menus", Cell(used[0].name, to=path_of(used[0].ref)).text, to=path_of(used[0].ref),
                             more=tuple(Cell(m.name, to=path_of(m.ref)) for m in used[1:])))
        groups += [self._cucm_group(service), self._phones_group(catalog, service, away)]
        return self.page("record.html", session, status, save=f"{path}/save", digest=self._seen_service(service), groups=groups, hidden=listed,
                         buttons=[SAVE, delete(f"{path}/delete"), Button("Copy", "copy", to=f"{SERVICE.path}/new?copy={service.id}"),
                                  add_new(f"{SERVICE.path}/new")], messages=messages, **common)

    def _seen_service(self, service: Service) -> str:
        """What a page shows of a service: a digest of what is saved, and for a house one of its rooms, which Home Assistant may change."""
        house = self.state.rooms(service) if service.template == rooms.TEMPLATE else None
        return f"{forms.digest(service)}.{forms.digest([one.room.key for one in house.every]) if house else ''}"

    # ----- the service of one room ------------------------------------------------------------------------------------

    def _every_room(self, catalog: Catalog, service: Service) -> dict[str, Offered]:
        """What the field Room offers, by "4:1a2b3c4d": the id of the house, the key of the room."""
        now, out = (service.fields.get("house"), service.fields.get("room")), {}
        for house in sorted((one for one in catalog.services.values() if one.template == rooms.TEMPLATE), key=lambda one: one.name.casefold()):
            found = self.state.rooms(house)
            for one in found.every:
                if not one.empty or (house.id, one.room.key) == now:
                    out[f"{house.id}:{one.room.key}"] = Offered(house.id, one.room.key, one.room.name, f"{house.name}: {one.room.name}")
            for room in found.gone:  # it may come back: the service that shows it can be saved
                if (house.id, room.key) == now:
                    name = room.name or room.changes.called
                    out[f"{house.id}:{room.key}"] = Offered(house.id, room.key, name, f"{house.name}: {name} (deleted in Home Assistant)", False)
        return out

    @staticmethod
    def _room_field(offered: Mapping[str, Offered]) -> Field:
        return dataclasses.replace(ROOM, choices=(("", "-- Not Selected --"), *((key, room.words) for key, room in offered.items())))

    def _room_row(self, catalog: Catalog, service: Service, typed: forms.Typed | None) -> tuple[Row, str]:
        """(the field Room, what is to know of the room that the service shows)"""
        offered = self._every_room(catalog, service)
        now = f"{service.fields['house']}:{service.fields['room']}" if service.fields else ""
        room, problem = offered.get(now), ""
        if not offered:
            problem = NO_ROOM
        elif now and not room:
            problem = ROOM_GONE
        elif room and service.id and room.name != service.fields["called"]:
            problem = (f"This room was called “{service.fields['called']}”, and is now “{room.name}”. The name of this service, here and in CUCM, "
                       "does not change by itself.")
        link = Cell("Edit Room", to=f"{SERVICE.path}/{room.house}/rooms/{room.key}") if room and room.there else None
        return LinkRow(self._room_field(offered), typed.texts.get(ROOM.key, "") if typed else now if room else "",
                       typed.errors.get(ROOM.key, "") if typed else "", link=link), problem

    def _service_of_room(self, catalog: Catalog, key: str) -> Service:
        """A new service that shows this room: its name is the room's, when no other service has it."""
        new = Service(template=rooms.ONE_ROOM)
        room = self._every_room(catalog, new).get(key)
        if room is None:
            return new
        taken = {service.name.casefold() for service in catalog.services.values()}
        name = next((name for name in (room.name, room.words[:LONGEST_TITLE].rstrip()) if name.casefold() not in taken), "")
        return dataclasses.replace(new, name=name, fields=room.fields)

    async def service(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        service = self.state.store.catalog().services.get(id)
        places, messages = [], []
        if service and TEMPLATES[service.template].city and "places" in request.query_params:
            places, problem = await self._look_up(service.fields["city"])
            places = self._with_saved(places, service, service.fields["city"])
            messages = [("error", problem) if problem else ("info", OTHERS if len(places) > 1 else NO_OTHER)]
        catalog = self.state.store.catalog()
        service = catalog.services.get(id)
        if service is None:
            return self._no_record(session, SERVICE, id)
        return self._service_page(session, catalog, service, places=places if len(places) > 1 else (), messages=messages)

    @staticmethod
    def _with_saved(places: list[Place], service: Service, city: str) -> list[Place]:
        """The places with the name of the city; first the one that is saved, when Open-Meteo no longer gives it."""
        saved = service.fields.get("place")
        if not places or not saved or city != service.fields.get("city") or any(place.id == saved["id"] for place in places):
            return places
        return [Place.load(saved), *places]

    @staticmethod
    def _copied_service(catalog: Catalog, params: Any) -> Service | None:
        """The service that a new one is a copy of."""
        id = str(params.get("copy") or "")
        return catalog.services.get(int(id)) if re.fullmatch(r"[0-9]{1,9}", id) else None

    @staticmethod
    def _copy_service(service: Service) -> Service:
        return dataclasses.replace(service, id=0, name="", set_at="", set_by="")

    async def new_service(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        catalog = self.state.store.catalog()
        model = self._copied_service(catalog, request.query_params)
        if model is not None:
            return self._service_page(session, catalog, self._copy_service(model), copy=model, messages=[
                ("info", f"This is a copy of “{model.name}”, without its name and its phones.")])
        typed = forms.read([TEMPLATE], request.query_params)
        if typed.values.get("template") == rooms.ONE_ROOM:  # with room=: the button Add Service of a room
            return self._service_page(session, catalog, self._service_of_room(catalog, str(request.query_params.get("room"))))
        if typed.values:
            return self._service_page(session, catalog, Service(template=typed.values["template"]))
        return self.page("voiceapps/form.html", session, title="Add a New Service", topic="services", related=SERVICE.back, new=True,
                         buttons=[Button("Next", "next", action="next")], save=f"{SERVICE.path}/new", method="get",
                         messages=[("error", why) for why in typed.errors.values()],
                         groups=[Group("Service Information", [Row(TEMPLATE, error=typed.errors.get("template", ""))])])

    async def save_new_service(self, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=SERVICE.path, max_files=1, max_size=FORM_SIZE)
        if refused is not None:
            return refused
        typed = forms.read([TEMPLATE], form)  # a hidden field of the page
        if not typed.values:
            return self._redirect(f"{SERVICE.path}/new")
        picture, problem = await self._uploaded(form)
        new = Service(template=typed.values["template"])
        if "copy" not in form:
            return await self._save_service(session, form, new, picture, problem)
        catalog = self.state.store.catalog()
        model = self._copied_service(catalog, form)
        if model is None:
            return self._service_page(session, catalog, new, 409, messages=[self._copied_gone(SERVICE)])
        return await self._save_service(session, form, self._copy_service(model), picture, problem, copy=model)

    async def save_service(self, request: Request) -> Response:
        id = request.path_params["id"]
        session, form, refused = await self._posted(request, back=f"{SERVICE.path}/{id}", max_files=1, max_fields=FORM_FIELDS,
                                                    max_size=FORM_SIZE)
        if refused is not None:
            return refused
        picture, problem = await self._uploaded(form)
        service = self.state.store.catalog().services.get(id)
        if service is None:
            return self._no_record(session, SERVICE, id)
        return await self._save_service(session, form, service, picture, problem)

    async def _save_service(self, session: Session, form: Any, saved: Service, picture: NewPicture | None, picture_error: str,
                            copy: Service | None = None) -> Response:
        """`saved`: the service as it is; a new one has the id 0. `copy`: the service that it is a copy of."""
        template = TEMPLATES[saved.template]
        offered = self._every_room(self.state.store.catalog(), saved) if template.key == rooms.ONE_ROOM else {}
        own = {rooms.TEMPLATE: self._automatic_field(), rooms.ONE_ROOM: self._room_field(offered)}.get(template.key)
        typed = forms.read([*FIELDS, *template.fields, *([own] if own else [])], form, check=_rule)
        if typed.absent or WHOLE not in form:
            return self._refuse(400, "The form is not complete.")
        if template.picture and not picture and not picture_error and not saved.picture:
            picture_error = texts.required(PICTURE.label)
        values: dict[str, Any] = {f.key: typed.values.get(f.key) for f in template.fields}
        places: list[Place] = []
        if template.city and "city" in typed.values:
            place, places = await self._place(form, saved, typed)
            values["place"] = place.dump() if place else None
            if values["satellite"] and place and not satellite.sees(place):
                typed.errors["satellite"] = NOT_SEEN
        if template.key == "weather" and not any(values[view.key] for view in VIEWS):
            typed.errors[VIEWS[0].key] = NO_PAGE
        catalog = self.state.store.catalog()  # from here to the write, nothing else runs
        seen, _dot, rooms_seen = str(form.get("copied" if copy else "digest")).partition(".")
        if saved.id:
            now = catalog.services.get(saved.id)
            if now is None:
                return self._no_record(session, SERVICE, saved.id)
            if seen != forms.digest(now):
                return self._service_page(session, catalog, now, 409, messages=[
                    ("error", texts.changed_meanwhile("This service", now.set_by))])
        if copy:
            now = catalog.services.get(copy.id)
            if now is None:
                return self._service_page(session, catalog, Service(template=saved.template), 409, messages=[self._copied_gone(SERVICE)])
            if seen != forms.digest(now):
                return self._service_page(session, catalog, self._copy_service(now), 409, copy=now, messages=[
                    ("error", texts.changed_meanwhile(f"“{now.name}”", now.set_by))])
        again: dict[str, Any] = {"typed": typed, "places": places, "away": form.getlist("remove-phone"), "sent": picture is not None,
                                 "copy": copy, "rooms_away": ticked(form, "remove-room")}
        shown_away: list[str] = []
        if template.key == rooms.TEMPLATE:
            house = self.state.rooms(saved)
            keys, gone_rooms = self._read_rooms(form, house, typed)
            if (saved.id or copy) and rooms_seen != forms.digest([one.room.key for one in house.every]):
                for number, key in enumerate(str(form.get("listed") or "").split(), start=1):
                    if typed.texts.get(f"rooms.{key}.order") == str(number):  # nobody changed it: the room has the number of its place now
                        del typed.texts[f"rooms.{key}.order"]
                return self._service_page(session, catalog, saved, 409, messages=[("error", ROOMS_CHANGED)],
                                          **{**again, "typed": dataclasses.replace(typed, errors={})})
            if typed.absent:
                return self._refuse(400, "The form is not complete.")
            if not typed.errors:
                values |= self._house_values(house, typed, keys, gone_rooms)
            shown_away = [service.name for key in gone_rooms for service in shown_by(catalog, saved.id, key)] if saved.id else []
        if template.key == rooms.ONE_ROOM and ROOM.key in typed.values:
            values = offered[typed.values[ROOM.key]].fields
        if typed.errors or picture_error:
            return self._service_page(session, catalog, saved, 400, picture_error=picture_error, **again)
        if template.city and values["place"] is None:
            return self._service_page(session, catalog, saved, 200, messages=[("warning", SEVERAL)], **again)
        service = dataclasses.replace(saved, name=typed.values["name"], about=typed.values["about"], fields=values)
        gone = self._phones_to_remove(form, catalog, saved.ref) if saved.id else []
        more = "/rooms/new" if form.get("action") == "room" else ""  # the button Add Room
        if template.key == rooms.TEMPLATE and (new := [id for id in typed.values[AUTOMATIC.key] if id not in rooms.followed(saved)]):
            more = f"/automatic?{'&'.join(f'server={id}' for id in new)}"  # a server that is ticked now: the page of its rooms first
        if service == saved and saved.id and not picture and not gone:
            if more:
                return self._redirect(path_of(saved.ref) + more)
            session.flash.append(("info", texts.NO_CHANGE))
            return self._redirect(path_of(saved.ref))
        id = saved.id
        if service != saved or picture or not saved.id:
            try:
                id = self.state.store.save_service(service, session.userid, picture)
            except NameTaken:
                typed.errors[NAME.key] = texts.not_unique(NAME.label)
                return self._service_page(session, catalog, saved, 409, **again)
        if gone:
            self.state.store.refuse(saved.ref, gone)
        log.info("%s %s the service %d (%s, %s)%s", session.userid, "changed" if saved.id else "added", id, service.name,
                 template.name, f", taken away from {', '.join(gone)}" if gone else "")
        session.flash += [("info", texts.UPDATED if saved.id else texts.ADDED),
                          *(("warning", f"The service “{name}” showed a room that is removed now: its phones say that it no longer exists.")
                            for name in sorted(set(shown_away)))]
        return self._redirect(f"{SERVICE.path}/{id}{more}")

    def _house_values(self, house: Rooms, typed: forms.Typed, keys: list[str], away: set[str]) -> Mapping[str, Any]:
        """What is saved of a house: its rooms, in their new order, without those that are ticked; and the servers that fill them, without
        those that are not ticked any more. A mistake goes to typed.errors."""
        ticked_now, service = typed.values[AUTOMATIC.key], house.service
        if away or keys != [one.room.key for one in house.every]:
            service = self._without(house, away, [*keys, *sorted(away)])
        for server in (system.id for system in self.state.houses if system.id in house.automatic and system.id not in ticked_now):
            if any(one.follows and not one.area and one.room.server == server for one in house.every):
                typed.errors[AUTOMATIC.key] = texts.not_valid(AUTOMATIC.label, NOT_YET)
                break
            service = self.state.rooms(service).unfollow(server)
        return {"rooms": [], **service.fields}

    async def _place(self, form: Any, saved: Service, typed: forms.Typed) -> tuple[Place | None, list[Place]]:
        """(the place of the city that was typed, those to choose from); a mistake goes to typed.errors."""
        city = typed.values["city"]
        chosen = str(form.get("place") or "")
        known = saved.fields.get("place")
        if known and city == saved.fields.get("city") and chosen in ("", str(known["id"])):
            return Place.load(known), []
        places, problem = await self._look_up(city)
        if problem:
            typed.errors["city"] = problem
            return None, []
        places = self._with_saved(places, saved, city)
        found = next((place for place in places if str(place.id) == chosen), None)
        typed.texts["place"] = chosen if found else ""  # the one that was chosen may be of another city
        if found or len(places) == 1:
            return found or places[0], places
        return None, places

    async def _look_up(self, city: str) -> tuple[list[Place], str]:
        """(the places with this name, the sentence that says why there is none)"""
        if not self.state.weather.options.on:
            return [], f"City could not be looked up. {OFF}"
        try:
            places = await self.state.weather.places(city)
        except WeatherError as problem:
            return [], f"City could not be looked up. {problem}. Try again later."
        return places, "" if places else texts.not_valid("City", NO_CITY)


def _rule(field: Field, value: Any) -> str | None:
    """Of the kind "pem": its length is not checked by the kit."""
    return f"{field.longest} characters at most." if field.kind == "pem" and len(value) > field.longest else None


def used(template: Template) -> tuple[Field, ...]:
    """For the online help: every field of a template."""
    return (*((PICTURE,) if template.picture else ()), *template.fields, *((ROOM_IN_HELP,) if template.key == rooms.ONE_ROOM else ()))
