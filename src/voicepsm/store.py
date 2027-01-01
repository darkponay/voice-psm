"""The database: SQLite, /var/lib/voice-psm/voice-psm.db.

It holds the menus, the services, their pictures, the phones that may open them, the settings, and the last copy of what
Voice Apps and CUCM gave: the account in CUCM with its password, the phones, the phone services and their subscriptions; and the
last copy of the rooms of Home Assistant.
voice-apps-install copies it before each upgrade, and puts it back when the new version does not run. It knows
whether the new version changed the tables by one number, PRAGMA user_version.

A menu and a service have a number that is never given again: a phone may keep an old address for a long time. In the code,
"menu:3" and "service:5" name them (a "reference").
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voicepsm import numbers

Zone = tuple[int, int, int, int]  # left, top, right, bottom, in points of the picture


def _one_weather(db: sqlite3.Connection) -> None:
    """The template "satellite" is a page of the template "weather", which has all of its pages: the satellite too, where it sees
    the city (less than 72 degrees from the point under it). A service that was the satellite's has this page alone."""
    for id, template, text in db.execute("SELECT id, template, fields FROM service "
                                         "WHERE template IN ('weather', 'satellite')").fetchall():
        fields, weather = json.loads(text), template == "weather"
        place = fields["place"]
        seen = math.cos(math.radians(place["latitude"])) * math.cos(math.radians(place["longitude"])) > math.cos(math.radians(72))
        fields |= {"days": weather, "hours": weather, "wind": weather, "satellite": seen or not weather}
        db.execute("UPDATE service SET template = 'weather', fields = ? WHERE id = ?",
                   (json.dumps({"around": "500", "wide": False, **fields}), id))


# One entry for each version of the tables: its SQL statements, or functions. To change the tables, add an entry at the end, and
# never edit one that was published: PRAGMA user_version is the number of entries that a database has had.
MIGRATIONS: list[list[str | Callable[[sqlite3.Connection], None]]] = [
    [
        """CREATE TABLE picture (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            name     TEXT NOT NULL,                       -- of the file that was sent
            type     TEXT NOT NULL,                       -- image/png or image/jpeg
            width    INTEGER NOT NULL,
            height   INTEGER NOT NULL,
            data     BLOB NOT NULL
        )""",
        """CREATE TABLE service (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            name     TEXT NOT NULL UNIQUE,
            about    TEXT NOT NULL,
            template TEXT NOT NULL,                       -- a key of templates.TEMPLATES
            fields   TEXT NOT NULL,                       -- JSON
            picture  INTEGER REFERENCES picture (id),
            set_at   TEXT NOT NULL,                       -- ISO, UTC
            set_by   TEXT NOT NULL                        -- the CUCM user ID
        )""",
        """CREATE TABLE menu (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            name     TEXT NOT NULL UNIQUE,
            title    TEXT NOT NULL,
            about    TEXT NOT NULL,
            kind     TEXT NOT NULL,                       -- list, icons, picture
            wide     INTEGER NOT NULL,
            picture  INTEGER REFERENCES picture (id),
            set_at   TEXT NOT NULL,
            set_by   TEXT NOT NULL
        )""",
        """CREATE TABLE entry (
            menu     INTEGER NOT NULL REFERENCES menu (id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            text     TEXT NOT NULL,                       -- empty: the name of what it opens
            service  INTEGER REFERENCES service (id) ON DELETE CASCADE,
            submenu  INTEGER REFERENCES menu (id) ON DELETE CASCADE,
            icon     TEXT NOT NULL,
            zone     TEXT NOT NULL,                       -- JSON; empty: none
            PRIMARY KEY (menu, position),
            CHECK ((service IS NULL) != (submenu IS NULL))
        )""",
        """CREATE TABLE allowed (
            phone    TEXT NOT NULL,                       -- its name in CUCM, in upper case
            service  INTEGER REFERENCES service (id) ON DELETE CASCADE,
            menu     INTEGER REFERENCES menu (id) ON DELETE CASCADE,
            UNIQUE (phone, service),
            UNIQUE (phone, menu),
            CHECK ((service IS NULL) != (menu IS NULL))
        )""",
        "CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL)",  # JSON; not there: the default
        "CREATE TABLE kept (key TEXT PRIMARY KEY, value TEXT NOT NULL)",  # the last copy of what Voice Apps gives
    ],
    [_one_weather],
    [],  # the tables are the same, but a service may have the template "home-assistant", which the versions before 0.5.0 do not know
    [],  # the same again: a room that Home Assistant fills, and the template "home-assistant-room", which 0.5.0 does not know
]


class StoreError(Exception):
    """A database that cannot be used: the text says why."""


class NameTaken(Exception):
    """Another menu, or another service, has this name."""


@dataclass(frozen=True)
class Picture:
    id: int
    name: str
    type: str
    width: int
    height: int


@dataclass(frozen=True)
class NewPicture:
    """A picture that is not in the database yet: pictures.take()."""

    name: str
    type: str
    width: int
    height: int
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class Entry:
    text: str
    opens: str  # a reference
    icon: str = ""
    zone: Zone | None = None


@dataclass(frozen=True)
class Menu:
    id: int = 0  # 0: a new one
    name: str = ""
    title: str = ""  # on the phone; empty: the name
    about: str = ""
    kind: str = "icons"
    wide: bool = False
    picture: int | None = None
    entries: tuple[Entry, ...] = ()
    set_at: str = ""
    set_by: str = ""

    @property
    def ref(self) -> str:
        return f"menu:{self.id}"


@dataclass(frozen=True)
class Service:
    id: int = 0
    name: str = ""
    about: str = ""
    template: str = ""
    fields: Mapping[str, Any] = field(default_factory=dict)
    picture: int | None = None
    set_at: str = ""
    set_by: str = ""

    @property
    def ref(self) -> str:
        return f"service:{self.id}"


@dataclass(frozen=True)
class Catalog:
    """Everything but the pictures' contents, as it is at one moment."""

    menus: Mapping[int, Menu]
    services: Mapping[int, Service]
    pictures: Mapping[int, Picture]
    allowed: Mapping[str, frozenset[str]]  # a phone's name, in upper case -> the references chosen for it

    def get(self, ref: str) -> Menu | Service | None:
        kind, _colon, number = ref.partition(":")
        records: Mapping[int, Any] = {"menu": self.menus, "service": self.services}.get(kind, {})
        return records.get(numbers.read(number))

    def opened_by(self, phone: str) -> set[str]:
        """What is chosen for a phone in PSM, and all that these menus lead to. State.opened_by adds CUCM's subscriptions."""
        found: set[str] = set()
        waiting = list(self.allowed.get(phone.upper(), ()))
        while waiting:
            ref = waiting.pop()
            if ref in found:
                continue
            found.add(ref)
            record = self.get(ref)
            if isinstance(record, Menu):
                waiting += [entry.opens for entry in record.entries]
        return found

    def phones_of(self, ref: str) -> list[str]:
        """The phones that it is chosen for."""
        return sorted(name for name, refs in self.allowed.items() if ref in refs)

    def used_by(self, ref: str) -> list[Menu]:
        """The menus that have an entry for it."""
        return sorted((m for m in self.menus.values() if any(e.opens == ref for e in m.entries)), key=lambda m: m.name.casefold())


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(self._open()) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("BEGIN IMMEDIATE")  # all the changes, or none if one fails
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise StoreError(f"{path} was made by a newer version of PSM")
            for statements in MIGRATIONS[version:]:
                for statement in statements:
                    if callable(statement):
                        statement(db)
                    else:
                        db.execute(statement)
            db.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
            db.execute("COMMIT")

    def _open(self) -> sqlite3.Connection:
        """A connection for one use: the pages run in several threads."""
        try:
            db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
            db.execute("PRAGMA foreign_keys = ON")
            return db
        except sqlite3.Error as err:
            raise StoreError(f"cannot open the database {self.path}: {err}") from None

    @contextmanager
    def _writing(self) -> Iterator[sqlite3.Connection]:
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    # ----- reading ----------------------------------------------------------------------------------------------------

    def catalog(self) -> Catalog:
        with closing(self._open()) as db:
            db.execute("BEGIN")  # one moment for all the tables
            entries: dict[int, list[Entry]] = {}
            for menu, text, service, submenu, icon, zone in db.execute(
                    "SELECT menu, text, service, submenu, icon, zone FROM entry ORDER BY menu, position"):
                opens = f"service:{service}" if service is not None else f"menu:{submenu}"
                entries.setdefault(menu, []).append(Entry(text, opens, icon, tuple(json.loads(zone)) if zone else None))
            menus = {row[0]: Menu(row[0], row[1], row[2], row[3], row[4], bool(row[5]), row[6], tuple(entries.get(row[0], ())),
                                  row[7], row[8])
                     for row in db.execute("SELECT id, name, title, about, kind, wide, picture, set_at, set_by FROM menu")}
            services = {row[0]: Service(row[0], row[1], row[2], row[3], json.loads(row[4]), *row[5:]) for row in db.execute(
                "SELECT id, name, about, template, fields, picture, set_at, set_by FROM service")}
            pictures = {row[0]: Picture(*row) for row in db.execute("SELECT id, name, type, width, height FROM picture")}
            allowed: dict[str, set[str]] = {}
            for phone, service, menu in db.execute("SELECT phone, service, menu FROM allowed"):
                allowed.setdefault(phone, set()).add(f"service:{service}" if service is not None else f"menu:{menu}")
        return Catalog(menus, services, pictures, {name: frozenset(refs) for name, refs in allowed.items()})

    def picture(self, id: int) -> tuple[Picture, bytes] | None:
        with closing(self._open()) as db:
            row = db.execute("SELECT id, name, type, width, height, data FROM picture WHERE id = ?", (id,)).fetchone()
        return (Picture(*row[:5]), row[5]) if row else None

    # ----- menus and services -------------------------------------------------------------------------------------------

    def save_menu(self, menu: Menu, by: str, picture: NewPicture | None = None) -> int:
        """Adds it (id 0) or replaces it. `picture`: takes the place of the one it has. Raises NameTaken."""
        with self._writing() as db:
            self._free(db, "menu", menu.name, menu.id)
            values = (menu.name, menu.title, menu.about, menu.kind, int(menu.wide),
                      self._add_picture(db, picture) if picture else menu.picture, _now(), by)
            if menu.id:
                db.execute("UPDATE menu SET name = ?, title = ?, about = ?, kind = ?, wide = ?, picture = ?, set_at = ?, "
                           "set_by = ? WHERE id = ?", (*values, menu.id))
                id = menu.id
            else:
                id = db.execute("INSERT INTO menu (name, title, about, kind, wide, picture, set_at, set_by) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", values).lastrowid
            db.execute("DELETE FROM entry WHERE menu = ?", (id,))
            for position, entry in enumerate(menu.entries, start=1):
                kind, _colon, number = entry.opens.partition(":")
                db.execute("INSERT INTO entry (menu, position, text, service, submenu, icon, zone) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (id, position, entry.text, int(number) if kind == "service" else None,
                            int(number) if kind == "menu" else None, entry.icon, json.dumps(entry.zone) if entry.zone else ""))
            self._forget_pictures(db)
        return id

    def save_service(self, service: Service, by: str, picture: NewPicture | None = None) -> int:
        with self._writing() as db:
            self._free(db, "service", service.name, service.id)
            values = (service.name, service.about, service.template, json.dumps(dict(service.fields)),
                      self._add_picture(db, picture) if picture else service.picture, _now(), by)
            if service.id:
                db.execute("UPDATE service SET name = ?, about = ?, template = ?, fields = ?, picture = ?, set_at = ?, "
                           "set_by = ? WHERE id = ?", (*values, service.id))
                id = service.id
            else:
                id = db.execute("INSERT INTO service (name, about, template, fields, picture, set_at, set_by) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)", values).lastrowid
            self._forget_pictures(db)
        return id

    def delete(self, refs: Iterable[str], by: str) -> None:
        """Menus and services, with the entries that open them and the phones chosen for them. A menu that loses an entry is
        changed by the same administrator."""
        with self._writing() as db:
            for ref in refs:
                kind, _colon, number = ref.partition(":")
                column = "submenu" if _table(kind) == "menu" else "service"
                db.execute(f"UPDATE menu SET set_at = ?, set_by = ? WHERE id IN (SELECT menu FROM entry WHERE {column} = ?)",
                           (_now(), by, int(number)))
                db.execute(f"DELETE FROM {_table(kind)} WHERE id = ?", (int(number),))
            self._forget_pictures(db)

    @staticmethod
    def _free(db: sqlite3.Connection, table: str, name: str, id: int) -> None:
        """Without case: two names that a reader takes for the same are refused."""
        if any(other.casefold() == name.casefold() for (other,) in db.execute(f"SELECT name FROM {table} WHERE id != ?", (id,))):
            raise NameTaken(name)

    @staticmethod
    def _add_picture(db: sqlite3.Connection, picture: NewPicture) -> int | None:
        return db.execute("INSERT INTO picture (name, type, width, height, data) VALUES (?, ?, ?, ?, ?)",
                          (picture.name, picture.type, picture.width, picture.height, picture.data)).lastrowid

    @staticmethod
    def _forget_pictures(db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM picture WHERE id NOT IN (SELECT picture FROM menu WHERE picture IS NOT NULL "
                   "UNION SELECT picture FROM service WHERE picture IS NOT NULL)")

    # ----- the phones ---------------------------------------------------------------------------------------------------

    def allow(self, ref: str, phones: Iterable[str]) -> None:
        kind, _colon, number = ref.partition(":")
        with self._writing() as db:
            db.executemany(f"INSERT OR IGNORE INTO allowed (phone, {_table(kind)}) VALUES (?, ?)",
                           [(name.upper(), int(number)) for name in phones])

    def refuse(self, ref: str, phones: Iterable[str]) -> None:
        kind, _colon, number = ref.partition(":")
        with self._writing() as db:
            db.executemany(f"DELETE FROM allowed WHERE phone = ? AND {_table(kind)} = ?",
                           [(name.upper(), int(number)) for name in phones])

    def set_phone(self, phone: str, refs: Iterable[str]) -> None:
        """All that a phone has, in the place of what it had."""
        with self._writing() as db:
            db.execute("DELETE FROM allowed WHERE phone = ?", (phone.upper(),))
            for ref in refs:
                kind, _colon, number = ref.partition(":")
                db.execute(f"INSERT INTO allowed (phone, {_table(kind)}) VALUES (?, ?)", (phone.upper(), int(number)))

    # ----- the settings, and what is kept -------------------------------------------------------------------------------

    def settings(self) -> dict[str, Any]:
        """Those that are saved; the others have their defaults."""
        with closing(self._open()) as db:
            return {key: json.loads(value) for key, value in db.execute("SELECT key, value FROM setting")}

    def set_settings(self, values: Mapping[str, Any]) -> None:
        """None: back to the default."""
        with self._writing() as db:
            for key, value in values.items():
                if value is None:
                    db.execute("DELETE FROM setting WHERE key = ?", (key,))
                else:
                    db.execute("INSERT OR REPLACE INTO setting (key, value) VALUES (?, ?)", (key, json.dumps(value)))

    def keep(self, key: str, text: str) -> None:
        with self._writing() as db:
            db.execute("INSERT OR REPLACE INTO kept (key, value) VALUES (?, ?)", (key, text))

    def kept(self, key: str) -> str:
        with closing(self._open()) as db:
            row = db.execute("SELECT value FROM kept WHERE key = ?", (key,)).fetchone()
        return row[0] if row else ""


def _table(kind: str) -> str:
    if kind not in ("menu", "service"):
        raise ValueError(f"not a reference: {kind}")
    return kind


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
