"""AXL, CUCM's interface for programs: one query, and the three writes of an IP Phone Service.

The requests are written by hand: Cisco's WSDL files are large, and few operations are used. Cisco asks for one request at a
time and for the session cookie to be used again: cucm/services.py does the first, httpx the second.

The account is the one of all the applications of the server. CUCM locks it after a few wrong passwords: once CUCM has refused
it, nothing is sent for longer than CUCM's lock lasts, then one request tries again (Guard).
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Mapping
from xml.etree.ElementTree import Element
from xml.sax.saxutils import escape

import httpx
from defusedxml import ElementTree
from voiceapps_client import Settings

log = logging.getLogger(__name__)

TIMEOUT = 30.0  # seconds, for an answer
CONNECT_TIMEOUT = 5.0  # for its beginning
PAUSE = 35 * 60  # seconds after a refused password; CUCM's Default Credential Policy locks the account for 30 minutes
PAGE = 2000  # rows of one answer, whose size CUCM limits
TRIES = 3  # of a query whose rows change while they are read
# In the order of the schema.
UPDATE_FIELDS = ("newServiceName", "asciiServiceName", "serviceUrl", "secureServiceUrl")


class AxlError(Exception):
    """CUCM gave no answer, or not the one that was expected. The text says why, for a page. After a write: it may be done."""


class NotDone(AxlError):
    """CUCM answered no: what was asked is not done."""


class PasswordRefused(NotDone):
    """The account or its password (HTTP 401)."""


class NoRole(NotDone):
    """The account is good, and has not the role that this needs (HTTP 403)."""


class SessionOver(AxlError):
    """CUCM forgot the session of the cookie (HTTP 404): the next request logs in again."""


class Guard:
    """The memory of a refused password. It outlives the connections: a new certificate does not make the password good."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until = 0.0
        self._refused = False

    def check(self) -> None:
        """Raises PasswordRefused as long as nothing may be sent."""
        left = self._until - self._clock() if self._refused else 0
        if left > 0:
            raise PasswordRefused("CUCM refused the password of Voice Apps' account. PSM tries it again in "
                                  f"{math.ceil(left / 60)} min, so that CUCM does not lock the account")

    def refused(self) -> None:
        log.error("CUCM refused the password of Voice Apps' account: nothing is sent to it for %d minutes", PAUSE // 60)
        self._refused, self._until = True, self._clock() + PAUSE

    def accepted(self) -> None:
        if self._refused:
            log.warning("CUCM accepts the password of Voice Apps' account again")
        self._refused = False


class Axl:
    def __init__(self, settings: Settings, guard: Guard, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """Raises ssl.SSLError or ValueError when CUCM's certificate, as Voice Apps gives it, cannot be used."""
        host = f"[{settings.publisher}]" if ":" in settings.publisher else settings.publisher
        self.url = f"https://{host}:8443/axl/"
        self.version = settings.axl_version
        self.guard = guard
        self._http = httpx.AsyncClient(auth=httpx.BasicAuth(settings.api_user, settings.password), verify=settings.tls_context(),
                                       timeout=httpx.Timeout(TIMEOUT, connect=CONNECT_TIMEOUT), transport=transport, trust_env=False)

    async def aclose(self) -> None:
        await self._http.aclose()

    # ----- the operations ---------------------------------------------------------------------------------------------

    async def rows(self, query: str) -> list[dict[str, str]]:
        """All the rows of a query, page by page; an empty value is "". The query has {paging} after SELECT, and is in the order
        of its column "pkid", which no two rows share.

        Each page is read by itself: a row that goes away meanwhile moves the others, and one would be missed. So a page begins with
        the last row of the one before. When it is another one, everything is read again."""
        for _try in range(TRIES):
            found: list[dict[str, str]] = []
            while True:
                again = 1 if found else 0
                page = await self._query(query.replace("{paging}", f"SKIP {len(found) - again} FIRST {PAGE}"))
                if again and (not page or page[0].get("pkid") != found[-1].get("pkid")):
                    break
                found += page[again:]
                if len(page) < PAGE:
                    return found
        raise AxlError("CUCM's services changed while PSM read them")

    async def _query(self, query: str) -> list[dict[str, str]]:
        try:
            body = await self._send("executeSQLQuery", f"<sql>{escape(query)}</sql>")
        except SessionOver:  # a question may be asked twice
            body = await self._send("executeSQLQuery", f"<sql>{escape(query)}</sql>")
        return [{_name(cell): (cell.text or "").strip() for cell in row} for row in body.iter() if _name(row) == "row"]

    async def add_service(self, *, name: str, ascii_name: str, about: str, url: str, everywhere: bool) -> None:
        """An IP Phone Service that is enabled, under the Services key. `everywhere`: its Enterprise Subscription, which CUCM lets
        choose here only. Its Secure-Service URL stays empty: the phones then use the Service URL."""
        await self._send("addIpPhoneServices", "<ipPhoneServices>" + _elements({
            "serviceName": name, "asciiServiceName": ascii_name, "serviceDescription": about, "serviceUrl": url,
            "serviceCategory": "XML Service", "serviceType": "Standard IP Phone Service", "enabled": "true",
            "enterpriseSubscription": "true" if everywhere else "false"}) + "</ipPhoneServices>")

    async def update_service(self, uuid: str, changes: Mapping[str, str]) -> None:
        """`changes`: of UPDATE_FIELDS. The others stay."""
        await self._send("updateIpPhoneServices", _elements({"uuid": f"{{{uuid}}}"} | {
            key: changes[key] for key in UPDATE_FIELDS if key in changes}))

    async def remove_service(self, uuid: str) -> None:
        """CUCM deletes its subscriptions too, and restarts at once the phones that had one."""
        await self._send("removeIpPhoneServices", _elements({"uuid": f"{{{uuid}}}"}))

    # ----- one request ------------------------------------------------------------------------------------------------

    async def _send(self, operation: str, inside: str) -> Element:
        """Sent once: a write that got no answer may be done, and a second one could do it twice."""
        self.guard.check()
        envelope = ('<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
                    f'xmlns:ns="http://www.cisco.com/AXL/API/{self.version}"><soapenv:Header/><soapenv:Body>'
                    f"<ns:{operation}>{inside}</ns:{operation}></soapenv:Body></soapenv:Envelope>")
        try:
            answer = await self._http.post(self.url, content=envelope.encode(), headers={
                "Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"CUCM:DB ver={self.version} {operation}"'})
        except (httpx.HTTPError, httpx.InvalidURL) as problem:
            raise AxlError(f"CUCM does not answer ({type(problem).__name__})") from None
        if answer.status_code == 401:
            self.guard.refused()
            raise PasswordRefused("CUCM refused the password of Voice Apps' account")
        if answer.status_code in (200, 403, 500):  # 500: a refusal of what was asked
            self.guard.accepted()
        if answer.status_code == 403:
            raise NoRole("Voice Apps' account in CUCM has not the role “Standard AXL API Access”")
        if answer.status_code == 404:
            self._http.cookies.clear()
            raise SessionOver("CUCM does not answer to AXL (HTTP 404): is “Cisco AXL Web Service” active?")
        if answer.status_code == 503:
            raise AxlError("CUCM has too many requests now (HTTP 503)")
        try:
            root = ElementTree.fromstring(answer.content)
        except (ElementTree.ParseError, ValueError, LookupError):  # ValueError: what defusedxml refuses, too
            raise AxlError(f"CUCM's answer is not understood (HTTP {answer.status_code})") from None
        fault = next((e for e in root.iter() if _name(e) == "Fault"), None)
        if fault is not None:
            said = next((e.text or "" for e in fault.iter() if _name(e) == "faultstring"), "")
            raise NotDone(f"CUCM refused: {one_line(said)[:300] or 'it does not say why'}")
        if answer.status_code != 200:
            raise AxlError(f"CUCM's answer is not understood (HTTP {answer.status_code})")
        return root


def one_line(text: str) -> str:
    """A text of CUCM for the log, where each line is somebody's."""
    return " ".join(text.split())


def _name(element: Element) -> str:
    """Without its {namespace}."""
    return element.tag.rpartition("}")[2]


def _elements(values: Mapping[str, str]) -> str:
    return "".join(f"<{key}>{escape(value)}</{key}>" for key, value in values.items())
