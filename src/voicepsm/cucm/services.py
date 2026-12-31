"""CUCM's IP Phone Services that open a service of PSM, and the phones that CUCM's administrators subscribed to them.

PSM creates such a service in CUCM when an administrator asks for it on its page; the phones are subscribed in CUCM. A phone that is
subscribed may open the service in PSM too: nobody chooses it twice. PSM never writes a subscription.

A service of CUCM is known by its Service URL, never by its name: CUCM allows two services with the same name, and an
administrator may write one by hand. The whole address counts, with the name of the server: another PSM may be on the same CUCM.

What a phone may open, as CUCM decides it:
- a service with Enterprise Subscription is on every phone, and nobody is subscribed to it;
- else, those that the phone is subscribed to; and when somebody is logged in on it with Extension Mobility, those of their device
  profile. PSM accepts both;
- each subscription has its own copy of the Service URL, which stays when the service changes, until "Update Subscriptions" in
  CUCM, which restarts the phones. This copy is what the phone opens, and what counts here. It has a copy of the name too, which
  "Update Subscriptions" does not change;
- a service that is not enabled is on no phone.

All of it is read every quarter of an hour, and at once when a phone that is not known as subscribed opens a service.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import ssl
import time
import unicodedata
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from functools import cached_property
from urllib.parse import urlsplit

import httpx
from voiceapps_client import Settings
from voiceapps_client.forms import digest

from voicepsm import numbers
from voicepsm.cucm.axl import Axl, AxlError, Guard, NotDone, one_line

log = logging.getLogger(__name__)

EVERY = 900.0  # seconds between two readings
RETRY = 60.0  # after one that failed
AGAIN = 10.0  # between two readings that phones ask for
PATIENCE = 5.0  # what a phone waits for a reading

LONGEST_NAME = 32  # of a service: CUCM's own rule, and PSM's too (phone/xml.py)
NOT_ASCII_NAME = re.compile(r"[^A-Za-z0-9 !#$%&'()*+,./:;<=>?@\[\]^_{|}~-]")  # what CUCM refuses in an ASCII Service Name
LETTERS = str.maketrans({"’": "'", "‘": "'", "–": "-", "—": "-", "œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE", "ß": "ss", "ø": "o",
                         "Ø": "O", "ł": "l", "Ł": "L"})
UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
IN_ONE_QUERY = 200  # services
PROFILE = "254"  # typeclass: Device Profile
PREFIX = "SEP"  # of the phones: a softphone, an analog gateway show no page

SERVICES = """
SELECT {paging} ts.pkid AS pkid, ts.name AS name, ts.urltemplate AS url, ts.secureurltemplate AS secureurl,
       ts.enabled AS enabled, ts.enterprisesubscription AS enterprise
FROM telecasterservice ts
ORDER BY ts.pkid
"""
# {where}: the subscriptions of these services, or those whose own copy of the address opens a service of PSM.
SUBSCRIPTIONS = """
SELECT {paging} tss.pkid AS pkid, tss.fktelecasterservice AS service, ts.enabled AS enabled, d.name AS devicename,
       d.tkclass AS tkclass, d.description AS devdesc, tm.name AS modelname, tss.serviceurl AS suburl
FROM telecastersubscribedservice tss
INNER JOIN telecasterservice ts ON ts.pkid = tss.fktelecasterservice
INNER JOIN device d ON d.pkid = tss.fkdevice
LEFT OUTER JOIN typemodel tm ON tm.enum = d.tkmodel
WHERE {where}
ORDER BY tss.pkid
"""
COPIES = "tss.serviceurl LIKE '%/phone/service/%'"
LOGINS = """
SELECT {paging} emd.pkid AS pkid, d.name AS devicename, p.name AS profilename
FROM extensionmobilitydynamic emd
INNER JOIN device d ON d.pkid = emd.fkdevice
INNER JOIN device p ON p.pkid = emd.fkdevice_currentloginprofile
WHERE d.tkclass = 1
ORDER BY emd.pkid
"""

NOT_SET_UP = "CUCM is not set up yet in Voice Apps Administration"
NO_ACCOUNT = "Voice Apps has not given PSM its account in CUCM yet"
CHANGED_HERE = "This service was changed or deleted in PSM since the question"


class Changed(Exception):
    """CUCM is no longer as the page showed it: nothing was written. The text says what is new."""


class Unsure(Exception):
    """CUCM did not say whether the write is done, and does not show it either. The text says what happened."""


@dataclass(frozen=True)
class InCucm:
    """An IP Phone Service of CUCM that opens a service of PSM."""

    uuid: str
    name: str
    url: str
    secure_url: str
    enabled: bool
    everywhere: bool  # Enterprise Subscription
    opens: int  # the number of PSM's service
    here: bool  # False: the same address, on another server

    @property
    def digest(self) -> str:
        return digest(self.name, self.url, self.secure_url, self.enabled)


@dataclass(frozen=True)
class Subscriber:
    """A subscription: of a phone, or of a device profile of Extension Mobility."""

    device: str
    about: str
    model: str
    profile: bool
    service: str  # the uuid
    enabled: bool  # is this service?
    opens: int | None  # the number of PSM's service that its own copy of the address opens


@dataclass(frozen=True)
class Removed:
    """What went with a service that PSM deleted from CUCM."""

    phones: int  # that were subscribed: CUCM restarts them. The device profiles do not count
    everywhere: bool


@dataclass(frozen=True)
class Reading:
    """What CUCM had at one moment."""

    publisher: str
    base: str  # the address of PSM's phone pages: http://svc.example.net/psm/phone
    at: str = ""  # ISO, UTC; "": nothing was read yet
    services: tuple[InCucm, ...] = ()
    subscribers: tuple[Subscriber, ...] = ()
    logins: Mapping[str, str] = field(default_factory=dict)  # a phone -> the device profile of who is logged in; upper case

    def of(self, id: int) -> list[InCucm]:
        """CUCM's services that open this one."""
        return [s for s in self.services if s.opens == id and s.here]

    def elsewhere(self, id: int) -> list[InCucm]:
        """Those that open the same address on another server."""
        return [s for s in self.services if s.opens == id and not s.here]

    def to(self, uuid: str) -> list[Subscriber]:
        """Who is subscribed to a service of CUCM; once each, by name."""
        found = {s.device.upper(): s for s in self.subscribers if s.service == uuid}
        return [found[name] for name in sorted(found)]

    def who(self, uuid: str) -> str:
        """A digest of who is subscribed to it: a question names them."""
        return digest(*(s.device.upper() for s in self.to(uuid)))

    def everywhere(self, id: int) -> bool:
        """Is it on every phone?"""
        return any(s.enabled and s.everywhere for s in self.of(id))

    @cached_property
    def _opened(self) -> dict[str, dict[int, Subscriber]]:
        """What each phone and each device profile opens by a subscription; its name in upper case."""
        found: dict[str, dict[int, Subscriber]] = {}
        for subscriber in self.subscribers:
            if subscriber.enabled and subscriber.opens is not None and (subscriber.profile or subscriber.device.upper().startswith(PREFIX)):
                found.setdefault(subscriber.device.upper(), {})[subscriber.opens] = subscriber
        return found

    def subscribed(self, id: int) -> list[Subscriber]:
        """The phones and the device profiles that open this service by a subscription; once each, by name."""
        return [opened[id] for _name, opened in sorted(self._opened.items()) if id in opened]

    def opened_by(self, phone: str) -> set[int]:
        """The numbers of the services that this phone may open."""
        name = phone.upper()
        everywhere = {s.opens for s in self.services if s.here and s.enabled and s.everywhere}
        return everywhere | set(self._opened.get(name, ())) | set(self._opened.get(self.logins.get(name, ""), ()))

    @property
    def phones(self) -> set[str]:
        """The phones that open something by a subscription, their own or the one of a device profile; in upper case."""
        own = {name for name, opened in self._opened.items() if not any(s.profile for s in opened.values())}
        return own | {phone for phone, profile in self.logins.items() if profile in self._opened and phone.startswith(PREFIX)}


def service_name(name: str) -> str:
    """The Service Name of a service of PSM: its own, without the double quote that CUCM refuses."""
    return name.replace('"', "'")


def ascii_name(name: str, id: int) -> str:
    """The ASCII Service Name, for the phones that do not show the other one: "Meteo a Besancon"."""
    plain = NOT_ASCII_NAME.sub("", unicodedata.normalize("NFKD", service_name(name).translate(LETTERS)))
    return " ".join(plain.split())[:LONGEST_NAME].strip() or f"Service {id}"


class Cucm:
    """CUCM, for its IP Phone Services: what was read last, and the writes."""

    def __init__(self, base: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """`transport`: for the tests."""
        self.base = base
        self.problem = NOT_SET_UP  # why CUCM cannot be asked, or why the last reading failed; "": all is well
        self.reading = Reading("", base)
        self._transport = transport
        self._axl: Axl | None = None
        self._connection: tuple[str, ...] = ()
        self._guards: dict[str, Guard] = {}  # by account and password
        self._lock = asyncio.Lock()  # one thing at a time: a reading, or a write with the readings around it
        self._wake = asyncio.Event()
        self._tried_at: float | None = None  # the last reading, good or not
        self._due = 0.0  # the next one
        self._logged = ""
        self._asked: asyncio.Task | None = None  # the reading that a phone waits for

    @property
    def ready(self) -> bool:
        """May CUCM be asked?"""
        return self._axl is not None

    def url(self, id: int) -> str:
        """The Service URL of a service: the phone writes its own name in the place of #DEVICENAME#."""
        return f"{self.base}/service/{id}?name=#DEVICENAME#"

    # ----- what is kept -----------------------------------------------------------------------------------------------

    def dump(self) -> str:
        """The last reading, for the next run: the phones that are subscribed then work also when CUCM does not answer."""
        return json.dumps(asdict(self.reading))

    def load(self, text: str) -> None:
        data = json.loads(text)
        reading = Reading(**{**data, "services": tuple(InCucm(**s) for s in data["services"]),
                             "subscribers": tuple(Subscriber(**s) for s in data["subscribers"])})
        if reading.base == self.base:  # else the server has another name now
            self.reading = reading

    # ----- the connection ---------------------------------------------------------------------------------------------

    async def take(self, settings: Settings) -> None:
        """Voice Apps' settings, at the start and each time they change. Raises nothing: `problem` says what is wrong."""
        connection = (settings.publisher, settings.axl_version, settings.ca_pem, settings.renewed_pem, settings.api_user,
                      settings.password)
        async with self._lock:
            if connection == self._connection:
                return
            old, self._axl, self._connection = self._axl, None, connection
            if old:
                await old.aclose()
            publisher = settings.publisher.casefold()
            if self.reading.publisher != publisher:  # another CUCM: nothing that was read is true there
                self.reading = Reading(publisher, self.base)
            if not (publisher and settings.api_user and settings.password):
                self.problem = NO_ACCOUNT if publisher else NOT_SET_UP
            else:
                login = digest(publisher, settings.api_user, settings.password)
                try:
                    self._axl = Axl(settings, self._guards.setdefault(login, Guard()), self._transport)
                    self.problem = ""
                except (ssl.SSLError, ValueError) as problem:
                    self.problem = f"CUCM's certificate, in Voice Apps Administration, cannot be used ({problem})"
                    log.error("%s", self.problem)
            self._due, self._tried_at = 0.0, None  # what the last reading said is not true of this connection
        self._wake.set()

    async def aclose(self) -> None:
        if self._asked:
            self._asked.cancel()
            with suppress(asyncio.CancelledError):
                await self._asked
        if self._axl:
            await self._axl.aclose()

    # ----- the readings -----------------------------------------------------------------------------------------------

    async def watch(self, keep: Callable[[], Awaitable[None]]) -> None:
        """Until cancelled: reads every quarter of an hour, and at once with a new connection. `keep` is called when CUCM has something
        new, whoever asked for the reading."""
        kept = replace(self.reading, at="")
        while True:
            self._wake.clear()
            if self.ready and time.monotonic() >= self._due:
                await self._quietly()
            now = replace(self.reading, at="")
            if now != kept:
                try:
                    await keep()
                    kept = now
                except Exception:
                    log.exception("the copy of CUCM's phone services could not be kept")
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), max(0.0, self._due - time.monotonic()) if self.ready else None)

    async def read(self) -> None:
        """Now. Raises AxlError: what was read before stays."""
        async with self._lock:
            await self._read()

    async def _quietly(self) -> None:
        with suppress(AxlError):  # `problem` has it
            await self.read()

    async def ask_again(self) -> str:
        """A phone that is not known as subscribed opens a service: it may have been subscribed since the last reading. CUCM is
        asked now, and the phone waits for a few seconds. Returns why CUCM did not say; "" when it did."""
        if self.ready and (self._asked is None or self._asked.done()) and (
                self._tried_at is None or time.monotonic() - self._tried_at >= AGAIN):
            self._asked = asyncio.create_task(self._quietly())
        if self._asked and not self._asked.done():
            await asyncio.wait([self._asked], timeout=PATIENCE)
            if not self._asked.done():
                return "CUCM has not answered yet"
        return self.problem

    async def _read(self) -> None:
        """(the lock is held)"""
        if self._axl is None:
            raise NotDone(self.problem)
        try:
            self.reading = await self._ask(self._axl)
            self.problem = ""
        except AxlError as problem:
            self.problem = str(problem)
            raise
        except Exception:  # an answer that no CUCM gives: it must not stop the next readings
            log.exception("CUCM's answer about its phone services is not understood")
            self.problem = "CUCM's answer is not understood"
            raise AxlError(self.problem) from None
        finally:
            self._tried_at = time.monotonic()
            self._due = self._tried_at + (RETRY if self.problem else EVERY)
            self._log()
            self._wake.set()

    def _log(self) -> None:
        """A problem is written once, then its end. The minutes that a sentence counts do not make another one."""
        said = re.sub(r"[0-9]+", "", self.problem)
        if said and said != self._logged:
            log.warning("CUCM's phone services could not be read: %s", self.problem)
        elif self._logged and not said:
            log.info("CUCM's phone services are read again")
        self._logged = said

    async def _ask(self, axl: Axl) -> Reading:
        services = [s for row in await axl.rows(SERVICES) if (s := self._service(row))]
        uuids = [s.uuid for s in services if s.here]  # of the form UUID: they go in a query
        lists = ["', '".join(uuids[i:i + IN_ONE_QUERY]) for i in range(0, len(uuids), IN_ONE_QUERY)]
        wheres = [COPIES, *(f"tss.fktelecasterservice IN ('{some}')" for some in lists)]
        rows = {row["pkid"]: row for where in wheres for row in await axl.rows(SUBSCRIPTIONS.replace("{where}", where))}
        subscribers = [self._subscriber(row) for row in rows.values()]
        subscribers = [s for s in subscribers if s.opens is not None or s.service in uuids]
        logins = await axl.rows(LOGINS) if any(s.profile for s in subscribers) else []
        return Reading(self.reading.publisher, self.base, datetime.now(UTC).isoformat(timespec="seconds"),
                       tuple(sorted(services, key=lambda s: (s.name.casefold(), s.uuid))),
                       tuple(sorted(subscribers, key=lambda s: (s.device.upper(), s.service, s.opens or 0))),
                       dict(sorted((row["devicename"].upper(), row["profilename"].upper()) for row in logins)))

    def _service(self, row: Mapping[str, str]) -> InCucm | None:
        """None: it opens nothing of PSM."""
        found, uuid = self._opens(row["url"]), row["pkid"].strip("{}").lower()
        if found is None or not UUID.fullmatch(uuid):
            return None
        return InCucm(uuid, row["name"], row["url"], row["secureurl"], row["enabled"] == "t", row["enterprise"] == "t", *found)

    def _subscriber(self, row: Mapping[str, str]) -> Subscriber:
        found = self._opens(row["suburl"])
        return Subscriber(row["devicename"], row["devdesc"], row["modelname"], row["tkclass"] == PROFILE,
                          row["service"].strip("{}").lower(), row["enabled"] == "t", found[0] if found and found[1] else None)

    def _opens(self, url: str) -> tuple[int, bool] | None:
        """(the number of the service that an address opens, is it on this server?); None: it is not an address of PSM."""
        address = url.partition("?")[0].strip()  # not urlsplit alone: "#DEVICENAME#" is no fragment
        try:
            place, own = urlsplit(address), urlsplit(self.base)
            path, _slash, number = place.path.rpartition("/")
            id = numbers.read(number)
            if id is None or path != f"{own.path}/service" or place.scheme not in ("http", "https"):
                return None
            return id, (place.scheme, place.hostname, place.port or 80) == (own.scheme, own.hostname, own.port or 80)
        except ValueError:  # a port or an address that is none
            return None

    # ----- the writes -------------------------------------------------------------------------------------------------

    # Each one: CUCM is read, the write is sent once, CUCM is read again. They raise Changed or AxlError when nothing was written,
    # Unsure when it may be. `same`: is the service still in PSM, with this name? CUCM may have been slow to answer.

    async def publish(self, id: int, name: str, everywhere: bool, same: Callable[[], bool] = lambda: True) -> None:
        """Creates the service in CUCM. No phone restarts."""
        async with self._lock:
            await self._read()
            if found := self.reading.of(id):
                raise Changed(f"This service is already in CUCM, as “{one_line(found[0].name)}”")
            if not same():
                raise Changed(CHANGED_HERE)
            log.info("creating CUCM's phone service “%s”%s", service_name(name), ", on all phones" if everywhere else "")
            await self._write(self._axl.add_service(name=service_name(name), ascii_name=ascii_name(name, id), about=f"PSM: service {id}",
                                                    url=self.url(id), everywhere=everywhere), lambda: bool(self.reading.of(id)))

    async def update(self, id: int, uuid: str, seen: str, name: str, same: Callable[[], bool] = lambda: True) -> list[str]:
        """Gives the service of CUCM the name and the address of PSM's. `seen`: the digest of what the question showed. Returns AXL's
        names of what changed."""
        async with self._lock:
            now = await self._still(id, uuid, seen)
            if not same():
                raise Changed(CHANGED_HERE)
            changes = self.differences(now, name)
            log.info("changing CUCM's phone service “%s” (%s): %s", one_line(now.name), uuid,
                     ", ".join(f"{what} {new!r}" for _key, what, _old, new in changes))
            await self._write(self._axl.update_service(uuid, {key: new for key, _what, _old, new in changes}),
                              lambda: any(s.uuid == uuid and not self.differences(s, name) for s in self.reading.services))
            return [key for key, _what, _old, _new in changes]

    async def remove(self, id: int, uuid: str, seen: str, who: str) -> Removed:
        """Deletes the service from CUCM, with its subscriptions; CUCM restarts these phones at once. `who`: Reading.who, when the
        question named them."""
        async with self._lock:
            now = await self._still(id, uuid, seen)
            found = self.reading.to(uuid)
            if self.reading.who(uuid) != who:
                raise Changed("The phones that are subscribed to it are no longer those of the question")
            log.info("deleting CUCM's phone service “%s” (%s), subscriptions: %d", one_line(now.name), uuid, len(found))
            await self._write(self._axl.remove_service(uuid), lambda: all(s.uuid != uuid for s in self.reading.services))
            return Removed(sum(not s.profile for s in found), now.enabled and now.everywhere)

    def differences(self, service: InCucm, name: str) -> list[tuple[str, str, str, str]]:
        """What "Update in CUCM" writes: (AXL's element, its name on CUCM's page, the old value, the new one)."""
        name, url, out = service_name(name), self.url(service.opens), []
        if service.name != name:
            out += [("newServiceName", "Service Name", service.name, name),
                    ("asciiServiceName", "ASCII Service Name", "", ascii_name(name, service.opens))]
        if service.url != url:
            out.append(("serviceUrl", "Service URL", service.url, url))
        if service.secure_url not in ("", url):  # the phones that know HTTPS open this one
            out.append(("secureServiceUrl", "Secure-Service URL", service.secure_url, url))
        return out

    async def _still(self, id: int, uuid: str, seen: str) -> InCucm:
        """(the lock is held) The service as CUCM has it now; it must be as the question showed it."""
        await self._read()
        now = next((s for s in self.reading.of(id) if s.uuid == uuid), None)
        if now is None:
            raise Changed("CUCM no longer has this service, or it opens something else now")
        if now.digest != seen:
            raise Changed("This service was changed in CUCM since the page was shown")
        return now

    async def _write(self, write: Awaitable[None], done: Callable[[], bool]) -> None:
        """(the lock is held)"""
        unsure: AxlError | None = None
        try:
            await write
        except NotDone:
            raise
        except AxlError as problem:
            unsure = problem
        try:
            await self._read()
            if unsure is None or done():
                return
        except AxlError:  # `problem` has it, and the page shows it
            pass
        if unsure:
            raise Unsure(str(unsure))
