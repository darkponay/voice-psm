"""Services > Menus.

    GET  /ui/menus               Find and List Menus
    GET  /ui/menus/new           Add New; with ?copy=<id>, a new menu with the entries of this one
    POST /ui/menus/new           its button Save
    GET  /ui/menus/<id>          one menu: its entries, its phones, its address
    POST /ui/menus/<id>/save

The entries are rows of fields, a few empty ones after the others. Save puts them in the order of their numbers, and takes away
those that are ticked. A picture menu that has no picture yet, or no zone, is a list on the phones.
"""

from __future__ import annotations

import dataclasses
import logging
import re
from collections.abc import Iterable, Sequence
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Session, forms, lists, texts
from voiceapps_client.forms import Cell, Fact, Field, Group, Row
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import SAVE, Button, add_new, delete, list_buttons

from voicepsm import pictures
from voicepsm.phone.xml import LONGEST_NAME, LONGEST_TITLE, MAX_ENTRIES
from voicepsm.store import Catalog, Entry, Menu, NameTaken, NewPicture, Zone
from voicepsm.templates import WIDE
from voicepsm.web.common import FORM_FIELDS, FORM_SIZE, MENU, PICTURE, WHOLE, Table, Tick, first_error, path_of

log = logging.getLogger(__name__)

KINDS = {"list": "List", "icons": "List with Icons", "picture": "Menu on a Picture"}
EMPTY_ROWS = 3
NO_PICTURE = "This menu has no picture yet: the phones show its list."
NO_ZONE = "No entry has a zone yet: the phones show the list of this menu."

NAME = Field("name", "Name", required=True, size=32, longest=LONGEST_TITLE,
             help="The name of the menu on these pages. No other menu has it.")
TITLE = Field("title", "Title on the Phone", size=32, longest=LONGEST_TITLE, help="At the top of the phone's screen, where a picture may cover it. Empty: the name.")
ABOUT = Field("about", "Description", longest=128, help="For the administrators. The phones do not show it.")
KIND = Field("kind", "Kind", "choice", tuple(KINDS.items()),
             help="A list, a list with an icon for each entry, or a picture whose places open the entries. A phone whose model "
                  "cannot show icons or pictures receives the list.")
FIELDS = (NAME, TITLE, ABOUT, KIND)
COLUMNS = (Column("name", "Name"), Column("about", "Description", sort=False), Column("kind", "Kind"), Column("entries", "Entries"),
           Column("phones", "Phones"))


def entry_fields(number: int, choices: tuple, kind: str) -> dict[str, Field]:
    """The fields of a row: "text.3" for the third one."""
    said = f"Entry {number}:"
    out = {
        "order": Field(f"order.{number}", f"{said} Order", "optint", size=3, longest=3, low=0, high=999),
        "text": Field(f"text.{number}", f"{said} Text", size=28, longest=LONGEST_NAME),
        "opens": Field(f"opens.{number}", f"{said} Opens", "choice", choices),
    }
    if kind == "icons":
        out["icon"] = Field(f"icon.{number}", f"{said} Icon", "choice", (("", "< None >"), *pictures.ICONS.items()))
    if kind == "picture":
        out["zone"] = Field(f"zone.{number}", f"{said} Zone", size=20, longest=40)
    return out


def zone_words(zone: Zone | None) -> str:
    return ", ".join(map(str, zone)) if zone else ""


def read_zone(text: str, size: tuple[int, int] | None) -> Zone:
    """Raises ValueError, with the sentence that says what a zone is."""
    numbers = re.fullmatch(r"\s*(\d{1,5})[\s,;]+(\d{1,5})[\s,;]+(\d{1,5})[\s,;]+(\d{1,5})\s*", text, re.ASCII)
    if numbers:
        left, top, right, bottom = map(int, numbers.groups())
        if left < right and top < bottom and (size is None or right <= size[0] and bottom <= size[1]):
            return left, top, right, bottom
    inside = f", inside the picture ({size[0]} x {size[1]})" if size else ""
    raise ValueError(f"Type its left, top, right and bottom, in points of the picture{inside}, as in 10, 20, 120, 80.")


def in_order(rows: Sequence[tuple[int | None, int | None, Entry]]) -> list[Entry]:
    """The entries in their new order. `rows`: (the number of the entry on the page, None for a new one; the number that was
    typed, None when it is empty; the entry). Those that move and the new ones go to the numbers that were typed, or to the
    end; the others keep their order around them. Of two with the same number, the one that goes up comes first."""
    out = [entry for number, typed, entry in rows if number is not None and typed == number]
    moving = [(MAX_ENTRIES * 10 if typed is None else typed, number is not None and (typed is None or typed > number), entry)
              for number, typed, entry in rows if number is None or typed != number]
    last = -1
    for typed, _down, entry in sorted(moving, key=lambda one: one[:2]):
        last = min(max(typed - 1, last + 1), len(out))
        out.insert(last, entry)
    return out


class MenuPages:
    """(a part of Views)"""

    def menu_routes(self) -> list[Route]:
        at = f"/ui{MENU.path}"
        return [
            Route(at, self.menu_list),
            Route(f"{at}/new", self.new_menu),
            Route(f"{at}/new", self.save_new_menu, methods=["POST"]),
            Route(f"{at}/{{id:number}}", self.menu),
            Route(f"{at}/{{id:number}}/save", self.save_menu, methods=["POST"]),
        ]

    async def menu_list(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        catalog = self.state.store.catalog()
        listing = lists.listing(request.query_params, session.lists, "menus", path=MENU.path, search=("name", "about", "opens"),
                                columns=COLUMNS, words={"opens": "What It Opens"})
        phones = {id: len(catalog.phones_of(menu.ref)) for id, menu in catalog.menus.items()}
        shown = listing.show(catalog.menus.values(), {
            "name": lambda m: m.name, "about": lambda m: m.about, "kind": lambda m: KINDS[m.kind],
            "opens": lambda m: [catalog.get(e.opens).name for e in m.entries],
        }, {"entries": lambda m: len(m.entries), "phones": lambda m: phones[m.id]})
        rows = [ListRow([Cell(m.name, to=path_of(m.ref)), m.about, KINDS[m.kind], len(m.entries), phones[m.id]], key=str(m.id))
                for m in shown]
        return self.page("voiceapps/findlist.html", session, title=MENU.list_title, topic="menus", name="Menus", object="Menus",
                         listing=listing, rows=rows, selected=f"{MENU.path}/delete", empty="No menu yet.",
                         buttons=list_buttons(listing, add=f"{MENU.path}/new", select=True), messages=listing.result)

    # ----- one menu ---------------------------------------------------------------------------------------------------

    def _choices(self, catalog: Catalog, menu: Menu) -> tuple:
        """What an entry may open: every service, every other menu."""
        services = sorted(catalog.services.values(), key=lambda s: s.name.casefold())
        menus = sorted((m for m in catalog.menus.values() if m.id != menu.id), key=lambda m: m.name.casefold())
        groups = [("", (("", "-- Not Selected --"),)), ("Services", tuple((s.ref, s.name) for s in services)),
                  ("Menus", tuple((m.ref, m.name) for m in menus))]
        return tuple(group for group in groups if group[1])

    def _menu_page(self, session: Session, catalog: Catalog, menu: Menu, status: int = 200, *, typed: forms.Typed | None = None,
                   entries: list[dict[str, Row]] | None = None, ticked: Iterable[int] = (), away: Iterable[str] = (),
                   picture_error: str = "", sent: bool = False, copy: Menu | None = None,
                   messages: Iterable[tuple[str, str]] = ()) -> Response:
        """`menu`: as it is saved; a new one has the id 0. `copy`: the menu that a new one is a copy of. The others are of a form
        that is refused, shown again: what was typed, the entries and the phones that were ticked, was a file sent with it?"""
        shown = {f.key: forms.as_text(f, getattr(menu, f.key)) for f in FIELDS} | {"wide": "1" if menu.wide else "0"}
        errors: dict[str, str] = {}
        if typed is not None:
            shown, errors = {**shown, **typed.texts}, typed.errors
        info: list[Any] = [Row(f, shown[f.key], errors.get(f.key, "")) for f in FIELDS]
        if menu.kind == "picture":
            info += [*self._picture_rows(catalog, menu, picture_error, sent=sent), Row(WIDE, shown["wide"])]
        if menu.id:
            info.append(Fact("Modified", self._change(menu)))
        if entries is None:
            entries = self._entry_rows(catalog, menu)
        ticked = set(ticked)
        last = "Zone (left, top, right, bottom)" if menu.kind == "picture" else "Icon"
        columns = ["Order", "Text", "Opens", *([] if menu.kind == "list" else [last]), "Remove"]
        cells = [[*row.values(), Tick("remove", str(i), f"Remove entry {i}", i in ticked) if i <= len(menu.entries) else ""]
                 for i, row in enumerate(entries, start=1)]
        groups: list[Group] = [Group("Menu Information", info), Table("Menu Entries", columns=columns, cells=cells)]
        messages = [*messages, *([("error", why) for why in self._refusals(typed, entries, picture_error, new=not menu.id)])]
        focus = forms.first_to_correct(groups) or first_error([cell for row in cells for cell in row])
        common: dict[str, Any] = {"title": MENU.title, "topic": "menus", "related": MENU.back, "upload": menu.kind == "picture",
                                  "focus": focus or None}
        if not menu.id:
            return self.page("record.html", session, status, new=True, buttons=[SAVE], save=f"{MENU.path}/new", groups=groups,
                             hidden={"copy": copy.id, "copied": forms.digest(copy)} if copy else {}, messages=messages, **common)
        path = path_of(menu.ref)
        if menu.kind == "picture" and typed is None:
            if not menu.picture:
                messages.append(("warning", NO_PICTURE))
            elif menu.entries and not any(entry.zone for entry in menu.entries):
                messages.append(("warning", NO_ZONE))
        groups += [self._phones_group(catalog, menu, away), self._address_group(menu)]
        return self.page("record.html", session, status, save=f"{path}/save", digest=forms.digest(menu), groups=groups,
                         buttons=[SAVE, delete(f"{path}/delete"), Button("Copy", "copy", to=f"{MENU.path}/new?copy={menu.id}"),
                                  add_new(f"{MENU.path}/new")], messages=messages, **common)

    @staticmethod
    def _refusals(typed: forms.Typed | None, entries: list[dict[str, Row]], picture_error: str, *, new: bool) -> list[str]:
        """The line of the Status box for a form that is refused."""
        if typed is None:
            return []
        wrong = {**typed.errors, **({PICTURE.key: picture_error} if picture_error else {}),
                 **{row.field.key: row.error for cells in entries for row in cells.values() if row.error}}
        fields = [*FIELDS, PICTURE, *(row.field for cells in entries for row in cells.values())]
        return [forms.refused(wrong, fields, new=new)] if wrong else []

    def _entry_rows(self, catalog: Catalog, menu: Menu) -> list[dict[str, Row]]:
        choices = self._choices(catalog, menu)
        out = []
        empty = min(EMPTY_ROWS, MAX_ENTRIES - len(menu.entries))
        for number in range(1, len(menu.entries) + empty + 1):
            entry = menu.entries[number - 1] if number <= len(menu.entries) else Entry("", "")
            shown = {"order": str(number), "text": entry.text, "opens": entry.opens, "icon": entry.icon, "zone": zone_words(entry.zone)}
            out.append({key: Row(field, shown[key]) for key, field in entry_fields(number, choices, menu.kind).items()})
        return out

    async def menu(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        catalog = self.state.store.catalog()
        menu = catalog.menus.get(id)
        return self._menu_page(session, catalog, menu) if menu else self._no_record(session, MENU, id)

    async def new_menu(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        catalog = self.state.store.catalog()
        model = self._copied_menu(catalog, request.query_params)
        if model is None:
            return self._menu_page(session, catalog, Menu())
        return self._menu_page(session, catalog, self._copy_menu(model), copy=model,
                               messages=[("info", f"This is a copy of “{model.name}”, without its name and its phones.")])

    @staticmethod
    def _copied_menu(catalog: Catalog, params: Any) -> Menu | None:
        """The menu that a new one is a copy of."""
        id = str(params.get("copy") or "")
        return catalog.menus.get(int(id)) if re.fullmatch(r"[0-9]{1,9}", id) else None

    @staticmethod
    def _copy_menu(menu: Menu) -> Menu:
        return dataclasses.replace(menu, id=0, name="", set_at="", set_by="")

    async def save_new_menu(self, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=MENU.path, max_files=1, max_fields=FORM_FIELDS, max_size=FORM_SIZE)
        if refused is not None:
            return refused
        picture, problem = await self._uploaded(form)
        catalog = self.state.store.catalog()
        if "copy" not in form:
            return self._save_menu(session, form, catalog, Menu(), picture, problem)
        # The copy takes what its page did not show too, such as the icons of a list: from the same menu as the page.
        model = self._copied_menu(catalog, form)
        if model is None:
            return self._menu_page(session, catalog, Menu(), 409, messages=[self._copied_gone(MENU)])
        if form.get("copied") != forms.digest(model):
            return self._menu_page(session, catalog, self._copy_menu(model), 409, copy=model, messages=[
                ("error", texts.changed_meanwhile(f"“{model.name}”", model.set_by))])
        return self._save_menu(session, form, catalog, self._copy_menu(model), picture, problem, copy=model)

    async def save_menu(self, request: Request) -> Response:
        id = request.path_params["id"]
        session, form, refused = await self._posted(request, back=f"{MENU.path}/{id}", max_files=1, max_fields=FORM_FIELDS,
                                                    max_size=FORM_SIZE)
        if refused is not None:
            return refused
        picture, problem = await self._uploaded(form)
        catalog = self.state.store.catalog()  # from here to the write, nothing else runs
        menu = catalog.menus.get(id)
        if menu is None:
            return self._no_record(session, MENU, id)
        if form.get("digest") != forms.digest(menu):
            return self._menu_page(session, catalog, menu, 409, messages=[("error", texts.changed_meanwhile("This menu", menu.set_by))])
        return self._save_menu(session, form, catalog, menu, picture, problem)

    def _save_menu(self, session: Session, form: Any, catalog: Catalog, saved: Menu, picture: NewPicture | None,
                   picture_error: str, copy: Menu | None = None) -> Response:
        """`saved`: the menu as the page showed it, for its number of rows and what a row does not show."""
        wanted = [*FIELDS, WIDE] if saved.kind == "picture" else FIELDS
        typed = forms.read(wanted, form)
        kept = catalog.pictures.get(saved.picture or 0)
        size = (picture.width, picture.height) if picture else (kept.width, kept.height) if kept else None
        table = self._read_entries(form, catalog, saved, size)
        if typed.absent or table is None or WHOLE not in form:
            return self._refuse(400, "The form is not complete.")
        rows, entries, ticked = table
        refused = bool(typed.errors or picture_error or any(row.error for cells in rows for row in cells.values()))
        again = {"typed": typed, "entries": rows, "ticked": ticked, "away": form.getlist("remove-phone"),
                 "picture_error": picture_error, "sent": picture is not None, "copy": copy}
        if refused:
            return self._menu_page(session, catalog, saved, 400, **again)
        menu = dataclasses.replace(saved, **typed.values, entries=tuple(entries))
        gone = self._phones_to_remove(form, catalog, saved.ref) if saved.id else []
        if menu == saved and saved.id and not picture and not gone:
            session.flash.append(("info", texts.NO_CHANGE))
            return self._redirect(path_of(saved.ref))
        id = saved.id
        if menu != saved or picture or not saved.id:
            try:
                id = self.state.store.save_menu(menu, session.userid, picture)
            except NameTaken:
                typed.errors[NAME.key] = texts.not_unique(NAME.label)
                return self._menu_page(session, catalog, saved, 409, **again)
        if gone:
            self.state.store.refuse(saved.ref, gone)
        log.info("%s %s the menu %d (%s)%s", session.userid, "changed" if saved.id else "added", id, menu.name,
                 f", taken away from {', '.join(gone)}" if gone else "")
        session.flash.append(("info", texts.UPDATED if saved.id else texts.ADDED))
        return self._redirect(f"{MENU.path}/{id}")

    def _read_entries(self, form: Any, catalog: Catalog, saved: Menu,
                      size: tuple[int, int] | None) -> tuple[list[dict[str, Row]], list[Entry], set[int]] | None:
        """(the rows as they were typed, with what is wrong; the entries in their new order; the rows that are ticked). None: a
        field of the table is missing."""
        choices = self._choices(catalog, saved)
        ticked = {int(v) for v in form.getlist("remove") if re.fullmatch(r"[0-9]{1,3}", str(v))}
        rows: list[dict[str, Row]] = []
        found: list[tuple[int | None, int | None, Entry]] = []
        for number in range(1, MAX_ENTRIES + 1):
            fields = entry_fields(number, choices, saved.kind)
            if number > len(saved.entries) and not any(field.name in form for field in fields.values()):
                break
            typed = forms.read(fields.values(), form)
            if typed.absent:
                return None
            shown = {key: typed.texts.get(field.key, "") for key, field in fields.items()}
            errors = {key: typed.errors.get(field.key, "") for key, field in fields.items()}
            old = saved.entries[number - 1] if number <= len(saved.entries) else None
            empty = old is None and not any(shown[key].strip() for key in shown if key != "order")
            zone = old.zone if old and "zone" not in fields else None
            if "zone" in fields and shown["zone"].strip():
                try:
                    zone = read_zone(shown["zone"], size)
                except ValueError as why:
                    errors["zone"] = texts.not_valid(fields["zone"].label, str(why))
            if not empty and not shown["opens"]:
                errors["opens"] = texts.required(fields["opens"].label)
            if empty or number in ticked and old is not None:
                errors = dict.fromkeys(errors, "")
            rows.append({key: Row(field, shown[key], errors[key]) for key, field in fields.items()})
            if empty or number in ticked and old is not None or any(errors.values()):
                continue
            icon = shown["icon"] if "icon" in fields else old.icon if old else ""
            found.append((number if old else None, typed.values[fields["order"].key],
                          Entry(typed.values[fields["text"].key], shown["opens"], icon, zone)))
        return rows, in_order(found), ticked
