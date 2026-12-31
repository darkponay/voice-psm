"""CUCM's phone services: what PSM reads there, which phones may then open a service, and what PSM writes on an administrator's
click."""

import asyncio
import re
import time
from dataclasses import replace

import httpx
import pytest
from conftest import (
    COLOR_TOUCH,
    CORDLESS,
    GRAY,
    LARGE,
    ORIGIN,
    PARIS,
    SITE,
    TEXT_ONLY,
    FakeCucm,
    service_url,
    weather_service,
)
from starlette.testclient import TestClient
from voiceapps_client import Settings, forms
from voiceapps_client.reading import read
from voiceapps_client.testing import PUBLISHER

from voicepsm.cucm import axl, services
from voicepsm.cucm.axl import AxlError, Guard, PasswordRefused
from voicepsm.cucm.services import Changed, Cucm, Unsure, ascii_name
from voicepsm.phone.texts import TEXTS
from voicepsm.server import State, create_app
from voicepsm.store import Entry, Menu, Service
from voicepsm.web import common
from voicepsm.web.views import Views

BASE = "http://testserver/ui/phone"
ACCOUNT = Settings(publisher=PUBLISHER, api_user="voice-apps-api", password="Axl-Pa55word!")
PROFILE = "Alice's Profile"
HELLO = "Hello"


@pytest.fixture
def service(state):
    """The number of a service that no phone may open yet."""
    return state.store.save_service(Service(name="Météo", template="text", fields={"text": HELLO}), "bjones")


@pytest.fixture
def page(browser):
    """The page of a service, now."""
    return lambda id: read(browser.get(f"/ui/services/{id}"))


@pytest.fixture
def refresh(browser, state):
    """CUCM is read now."""
    def now():
        assert browser.portal.call(state.cucm.read) is None
    return now


@pytest.fixture
def at_once(monkeypatch):
    """Two phones that ask one after the other have a reading each."""
    monkeypatch.setattr(services, "AGAIN", 0.0)


def words(answer):
    assert answer.status_code == 200
    return answer.text


def denied(answer):
    return any(language["denied"] in words(answer) for language in TEXTS.values())


def fact(page, label):
    """What a row of the page says, without its button."""
    return re.sub(r" (Publish to CUCM|Update in CUCM|Delete from CUCM|Refresh)$", "", page.values[label])


def phones_of(page):
    """The rows of the table "Phones"."""
    return [[cell.text for cell in row.all("td")] for row in page.groups["Phones"].all("tr") if len(row.all("td")) > 1]


def run(steps, cucm, settings=ACCOUNT):
    """`steps(client)`, in a loop of its own, with CUCM read once."""
    async def go():
        client = Cucm(BASE, httpx.MockTransport(cucm))
        await client.take(settings)
        try:
            return await steps(client)
        finally:
            await client.aclose()

    return asyncio.run(go())


def reading(cucm):
    async def steps(client):
        await client.read()
        return client.reading

    return run(steps, cucm)


# ----- from the page to the phone -------------------------------------------------------------------------------------


def test_a_service_from_its_page_to_a_phone(browser, phone, cucm, service, page, refresh, at_once):
    before = page(service)
    assert list(before.groups)[-2:] == ["CUCM Service", "Phones"] and fact(before, "Service") == "not in CUCM yet"
    assert before.values["Service URL"] == service_url(service) and "Refresh" in before.values["Read from CUCM"]
    question = before.press(browser, "Publish to CUCM")
    assert question.status == [("warning", "You are about to create this service in CUCM. Continue?")]
    assert {key: question.values[key] for key in ("Service Name", "Service URL", "Service Category", "Service Type", "Enable")} == {
        "Service Name": "Météo", "Service URL": service_url(service), "Service Category": "XML Service",
        "Service Type": "Standard IP Phone Service", "Enable": "Yes"}
    assert question.values["ASCII Service Name"] == "Meteo"  # said when it is another one
    assert question.toolbar == ["Publish to CUCM", "Cancel"] and not cucm.sent
    assert question.press(browser, "Publish to CUCM", headers=ORIGIN).status_code == 303
    assert cucm.sent == [("addIpPhoneServices", {
        "serviceName": "Météo", "asciiServiceName": "Meteo", "serviceDescription": f"PSM: service {service}",
        "serviceUrl": service_url(service), "serviceCategory": "XML Service", "serviceType": "Standard IP Phone Service",
        "enabled": "true", "enterpriseSubscription": "false"})]
    after = page(service)
    assert after.status == [("info", "Add successful"), (
        "info", "Service “Météo” created in CUCM. Now subscribe the phones to it in CUCM, then Apply Config.")]
    assert fact(after, "Service") == "“Météo”, enabled" and after.values["Read from CUCM"]
    assert "Publish to CUCM" not in after.html and "No phone may open it yet" in after.html
    # Nobody is subscribed: no phone opens it. Then one is, and it opens it at the first press.
    assert denied(phone(CORDLESS).open(f"service/{service}"))
    cucm.subscribe(CORDLESS, next(iter(cucm.services)))
    assert HELLO in words(phone(CORDLESS).open(f"service/{service}"))
    assert denied(phone(LARGE).open(f"service/{service}"))
    # Its subscription is taken away: until the next reading, it opens it still.
    cucm.unsubscribe(CORDLESS)
    assert HELLO in words(phone(CORDLESS).open(f"service/{service}"))
    refresh()
    assert denied(phone(CORDLESS).open(f"service/{service}"))


def test_the_phones_of_a_service_say_who_allowed_them(browser, state, cucm, service, page, refresh):
    known = cucm.add("Météo", service)
    for name in (LARGE, CORDLESS):
        cucm.subscribe(name, known)
    state.store.allow(f"service:{service}", [COLOR_TOUCH, LARGE])
    refresh()
    shown = page(service)
    rows = {row[0]: row[4:] for row in phones_of(shown)}
    assert list(rows) == [CORDLESS, LARGE, COLOR_TOUCH]  # those of CUCM first
    assert [rows[name][0] for name in rows] == ["CUCM subscription", "CUCM subscription, PSM", "PSM"]
    ticks = re.findall(r'name="remove-phone" value="([^"]+)"', shown.html)
    assert ticks == [LARGE, COLOR_TOUCH]  # a subscription is taken away in CUCM only
    assert "Subscribe the phones in CUCM." in shown.html
    assert shown.press(browser, "Save", headers=ORIGIN, remove_phone=LARGE).status_code == 303
    assert state.store.catalog().phones_of(f"service:{service}") == [COLOR_TOUCH]
    assert next(row[4] for row in phones_of(page(service)) if row[0] == LARGE) == "CUCM subscription"
    # The other pages count them too.
    assert read(browser.get("/ui/services")).rows[0][-1] == "3"
    listed = {row[0]: row[-1] for row in read(browser.get("/ui/phones")).rows}
    assert listed[CORDLESS] == "Météo" and not listed[GRAY]
    assert read(browser.get(f"/ui/phones/{CORDLESS}")).values["Subscribed in CUCM"] == "Météo"
    assert "Subscribed in CUCM" not in read(browser.get(f"/ui/phones/{COLOR_TOUCH}")).values
    assert "3 with a menu or a service" in browser.get("/ui/about").text


def test_a_menu_is_never_in_cucm(browser, state, cucm, phone, service, at_once):
    menu = state.store.save_menu(Menu(name="House", kind="list", entries=(Entry("", f"service:{service}"),)), "bjones")
    shown = read(browser.get(f"/ui/menus/{menu}"))
    assert "Address" in shown.groups and "CUCM Service" not in shown.groups and "Allowed By" not in shown.html
    asked = len(cucm.asked)
    assert denied(phone(CORDLESS).open(f"menu/{menu}")) and len(cucm.asked) == asked
    cucm.status, state.cucm.reading = 503, services.Reading(PUBLISHER, BASE)
    assert denied(phone(CORDLESS).open(f"menu/{menu}"))  # what CUCM would say changes nothing


def test_a_service_on_every_phone(browser, state, phone, cucm, service, page):
    question = page(service).press(browser, "Publish to CUCM")
    question.press(browser, "Publish to CUCM", headers=ORIGIN, everywhere="1")
    assert cucm.sent[0][1]["enterpriseSubscription"] == "true"
    after = page(service)
    assert after.status[1][1] == "Service “Météo” created in CUCM. The phones show it after Apply Config or a restart."
    assert after.values["Phones"] == "all (Enterprise Subscription)" and "Every phone may open it" in after.html
    asked = len(cucm.asked)
    assert all(HELLO in words(phone(name).open(f"service/{service}")) for name in (COLOR_TOUCH, CORDLESS, LARGE, TEXT_ONLY, GRAY))
    assert len(cucm.asked) == asked  # nothing is asked for a phone that is known
    assert read(browser.get("/ui/services")).rows[0][-1] == "All"
    question = after.press(browser, "Delete from CUCM")
    assert question.values["Phones"] == "all (Enterprise Subscription)" and len(question.status) == 1
    question.press(browser, "Delete from CUCM", headers=ORIGIN)
    assert page(service).status == [("info", "Delete successful"), (
        "info", "The phones no longer list it after Apply Config or a restart.")]


def test_a_service_for_every_phone_that_is_not_enabled(browser, state, cucm, service, page, refresh):
    cucm.add("Météo", service, enabled=False, everywhere=True)
    refresh()
    shown = page(service)
    assert "no phone shows it" in fact(shown, "Service") and "Phones" not in shown.values and "No phone may open it yet" in shown.html
    question = shown.press(browser, "Delete from CUCM")
    assert question.values["Phones"] == "None"
    question.press(browser, "Delete from CUCM", headers=ORIGIN)
    assert page(service).status == [("info", "Delete successful")]


def test_the_phones_that_a_deletion_restarts(browser, cucm, service, page, refresh, caplog):
    known = cucm.add("Weather by hand", service)
    cucm.add_profile(PROFILE, "Alice")
    cucm.subscribe(PROFILE, known)
    refresh()
    question = page(service).press(browser, "Delete from CUCM")
    alone = "1 device profile of Extension Mobility is subscribed to it: CUCM deletes its subscription too."
    assert [text for _kind, text in question.status[1:]] == [alone] and question.values["Phones"] == "Alice (device profile)"
    assert read(browser.get(f"/ui/services/{service}/delete")).values["Phones"] == "Alice (device profile)"
    cucm.subscribe(CORDLESS, known)
    question = page(service).press(browser, "Delete from CUCM")
    assert [text for _kind, text in question.status[1:]] == [
        "1 phone is subscribed to it: CUCM deletes its subscription too, and restarts it at once.", alone]
    with caplog.at_level("INFO"):
        question.press(browser, "Delete from CUCM", headers=ORIGIN)
    assert page(service).status[1][1] == "CUCM restarts the phones that were subscribed to it."
    said = [r.getMessage() for r in caplog.records if r.name.startswith("voicepsm")]
    assert said == [f"deleting CUCM's phone service “Weather by hand” ({known}), subscriptions: 2",
                    f"bjones: the service {service} (Météo) is deleted from CUCM"]
    # A device profile alone: nothing restarts.
    cucm.subscribe(PROFILE, cucm.add("Weather by hand", service))
    refresh()
    page(service).press(browser, "Delete from CUCM").press(browser, "Delete from CUCM", headers=ORIGIN)
    assert page(service).status == [("info", "Delete successful")]


def test_two_services_that_one_phone_opens(browser, state, cucm, service, refresh):
    other = state.store.save_service(Service(name="Other", template="text", fields={"text": "x"}), "bjones")
    for id in (service, other):
        cucm.subscribe(LARGE, cucm.add(f"Service {id}", id))
    refresh()
    question = read(browser.get("/ui/services")).press(browser, "Delete Selected", headers=ORIGIN, selected=[str(service), str(other)])
    assert "1 phone opens it" in question.html


def test_a_service_that_is_deleted_from_psm(browser, state, cucm, service, page, refresh):
    """The question counts the phones that open it, whoever allowed them."""
    def question():
        return read(browser.get(f"/ui/services/{service}/delete"))

    known = cucm.add("Météo", service)
    for name in (CORDLESS, LARGE, TEXT_ONLY):
        cucm.subscribe(name, known)
    state.store.allow(f"service:{service}", [COLOR_TOUCH, LARGE])
    refresh()
    said = " ".join(text for _kind, text in question().status)
    assert "4 phones open it" in said and "stays in CUCM" in said
    assert question().values["Phones"].count(",") == 3 and "Office" in question().values["Phones"]
    # Only their own copies of the address open it now.
    cucm.services[known]["url"] = service_url(service + 1)
    refresh()
    said = " ".join(text for _kind, text in question().status)
    assert "4 phones open it" in said and "stays in CUCM" not in said
    cucm.add("For all", service, everywhere=True)
    refresh()
    assert "Every phone opens it" in question().html and question().values["Phones"] == "all (Enterprise Subscription)"


def test_the_phones_that_are_chosen_stay_on_the_page(browser, state, cucm, service, page, refresh, monkeypatch):
    monkeypatch.setattr(common, "MOST_PHONES", 2)
    known = cucm.add("Météo", service)
    for name in (CORDLESS, LARGE, TEXT_ONLY):
        cucm.subscribe(name, known)
    state.store.allow(f"service:{service}", [COLOR_TOUCH])
    refresh()
    shown = page(service)
    assert [row[4] for row in phones_of(shown)] == ["CUCM subscription", "PSM"] and "And 2 more: see Device &gt; Phones." in shown.html
    assert shown.press(browser, "Delete from CUCM").values["Phones"].endswith(", and 1 more")
    cucm.add_profile(PROFILE, "Alice")
    cucm.subscribe(PROFILE, known)
    state.store.allow(f"service:{service}", [COLOR_TOUCH, CORDLESS])
    refresh()
    assert "And 3 more: see Device &gt; Phones, and CUCM for the device profiles." in page(service).html


@pytest.mark.parametrize("button", ["Publish to CUCM", "Update in CUCM"])
@pytest.mark.parametrize("what", ["deleted", "renamed"])
def test_a_service_that_changes_while_cucm_answers(browser, state, cucm, service, page, refresh, monkeypatch, button, what):
    if button == "Update in CUCM":
        cucm.add("Old", service)
        refresh()
    question, rows = page(service).press(browser, button), cucm._rows

    def slow(query):  # another administrator is quicker than CUCM
        now = state.store.catalog().services.get(service)
        if now and now.name != "Rain":
            if what == "deleted":
                state.store.delete([f"service:{service}"], "asmith")
            else:
                state.store.save_service(replace(now, name="Rain"), "asmith")
        return rows(query)

    monkeypatch.setattr(cucm, "_rows", slow)
    question.press(browser, button, headers=ORIGIN)
    assert not cucm.sent
    assert ("error", "This service was changed or deleted in PSM since the question. Nothing was written in CUCM.") in page(service).status


def test_another_name_in_psm(browser, state, cucm, service, page, refresh, caplog):
    """A subscription keeps its own name, and its own address until "Update Subscriptions", which restarts the phones."""
    old_name, old_address = "keep the old name: change Service Name in the subscription", "Update Subscriptions” on the page of this service"
    caplog.set_level("INFO")
    known = cucm.add("Météo", service)
    cucm.subscribe(CORDLESS, known)
    refresh()
    assert "Not as in PSM" not in page(service).values
    page(service).press(browser, "Save", headers=ORIGIN, name="Weather")
    shown = page(service)
    assert fact(shown, "Not as in PSM") == "Service Name"
    question = shown.press(browser, "Update in CUCM")
    assert question.values["Service Name"] == "Météo → Weather" and len(question.status) == 2 and old_name in question.status[1][1]
    question.press(browser, "Update in CUCM", headers=ORIGIN)
    assert cucm.sent == [("updateIpPhoneServices", {"uuid": f"{{{known}}}", "newServiceName": "Weather", "asciiServiceName": "Weather"})]
    shown = page(service)
    assert shown.status[0] == ("info", "Update successful") and len(shown.status) == 2 and old_name in shown.status[1][1]
    assert f"changing CUCM's phone service “Météo” ({known}): Service Name 'Weather', ASCII Service Name 'Weather'" in caplog.text
    assert fact(shown, "Service") == "“Weather”, enabled" and "Not as in PSM" not in shown.values
    # An address that somebody typed another way; the one of HTTPS too.
    cucm.services[known] |= {"url": f"{BASE}/service/{service}", "secureurl": "https://testserver/x"}
    refresh()
    assert fact(page(service), "Not as in PSM") == "Service URL and Secure-Service URL"
    question = page(service).press(browser, "Update in CUCM")
    assert len(question.status) == 2 and old_address in question.status[1][1] and "restarts the phones" in question.status[1][1]
    question.press(browser, "Update in CUCM", headers=ORIGIN)
    shown = page(service)
    assert len(shown.status) == 2 and old_address in shown.status[1][1]
    assert cucm.services[known]["url"] == cucm.services[known]["secureurl"] == service_url(service)
    assert cucm.services[known]["name"] == "Weather"


def test_a_service_that_is_deleted_from_cucm(browser, state, cucm, service, page, refresh):
    known = cucm.add("Météo", service)
    for name in (LARGE, CORDLESS):
        cucm.subscribe(name, known)
    refresh()
    # To delete it from PSM first is not stopped, and the question says what stays.
    assert any("The service “Météo” stays in CUCM" in text for _icon, text in read(browser.get(f"/ui/services/{service}/delete")).status)
    question = page(service).press(browser, "Delete from CUCM")
    assert question.status == [
        ("warning", "You are about to permanently delete the service “Météo” from CUCM. It stays in PSM. Continue?"),
        ("warning", "2 phones are subscribed to it: CUCM deletes their subscriptions too, and restarts them at once.")]
    assert question.values["Phones"] == "Cordless, Office" and not cucm.sent
    question.press(browser, "Delete from CUCM", headers=ORIGIN)
    assert cucm.sent == [("removeIpPhoneServices", {"uuid": f"{{{known}}}"})] and sorted(cucm.restarted) == [CORDLESS, LARGE]
    after = page(service)
    assert after.status == [("info", "Delete successful"), ("info", "CUCM restarts the phones that were subscribed to it.")]
    assert fact(after, "Service") == "not in CUCM yet" and service in state.store.catalog().services


def test_refresh_reads_cucm_now(browser, cucm, service, page, refresh):
    known = cucm.add("Météo", service)
    refresh()
    cucm.services[known]["enabled"] = "f"
    assert fact(page(service), "Service") == "“Météo”, enabled"
    assert page(service).press(browser, "Refresh", headers=ORIGIN).status_code == 303
    assert fact(page(service), "Service") == "“Météo”, not enabled: no phone shows it"
    cucm.status = 503
    page(service).press(browser, "Refresh", headers=ORIGIN)
    shown = page(service)
    assert shown.status == [("error", "CUCM has too many requests now (HTTP 503).")]
    assert fact(shown, "Last Answer") == "CUCM has too many requests now (HTTP 503)." and "not enabled" in fact(shown, "Service")


# ----- a question that is no longer true ------------------------------------------------------------------------------


def test_what_changed_since_the_question_stops_the_write(browser, state, cucm, service, page, refresh):
    question = page(service).press(browser, "Publish to CUCM")
    known = cucm.add("Weather", service)  # by hand, in CUCM Administration
    question.press(browser, "Publish to CUCM", headers=ORIGIN)
    assert page(service).status == [("error", "This service is already in CUCM, as “Weather”. Nothing was written in CUCM.")]
    # Changed in CUCM.
    question = page(service).press(browser, "Update in CUCM")
    cucm.services[known]["enabled"] = "f"
    question.press(browser, "Update in CUCM", headers=ORIGIN)
    assert "was changed in CUCM since the page was shown" in page(service).status[0][1]
    # One more phone; then another one in its place.
    for phone in (LARGE, CORDLESS):
        question = page(service).press(browser, "Delete from CUCM")
        cucm.subscriptions.clear()
        cucm.subscribe(phone, known)
        question.press(browser, "Delete from CUCM", headers=ORIGIN)
        assert "The phones that are subscribed to it are no longer those of the question" in page(service).status[0][1]
    # Renamed in PSM.
    question = page(service).press(browser, "Update in CUCM")
    page(service).press(browser, "Save", headers=ORIGIN, name="Rain")
    question.press(browser, "Update in CUCM", headers=ORIGIN)
    assert "was changed by bjones" in page(service).status[0][1]
    # Deleted in CUCM.
    question = page(service).press(browser, "Delete from CUCM")
    del cucm.services[known]
    cucm.subscriptions.clear()
    question.press(browser, "Delete from CUCM", headers=ORIGIN)
    assert "CUCM no longer has this service" in page(service).status[0][1]
    assert not cucm.sent
    # Deleted in PSM.
    question = page(service).press(browser, "Publish to CUCM")
    state.store.delete([f"service:{service}"], "bjones")
    assert question.press(browser, "Publish to CUCM", headers=ORIGIN).status_code == 404 and not cucm.sent


def test_a_service_of_another_number_is_never_touched(browser, state, cucm, service, page, refresh):
    """An address made by hand that names CUCM's service of another service of PSM."""
    other = state.store.save_service(Service(name="Other", template="text", fields={"text": "x"}), "bjones")
    known = cucm.add("Other", other)
    refresh()
    for action in ("update", "delete"):
        assert browser.get(f"/ui/services/{service}/cucm/{action}?uuid={known}").status_code == 303
        assert "CUCM no longer has this service" in page(service).status[0][1]
    # A form made by hand.
    page(other).press(browser, "Save", headers=ORIGIN, name="Another")
    for button, action in (("Update in CUCM", "update"), ("Delete from CUCM", "delete")):
        fields = {**dict(page(other).press(browser, button).form()[2]), "seen": forms.digest("Météo")}
        assert browser.post(f"/ui/services/{service}/cucm/{action}", data=fields, headers=ORIGIN).status_code == 303
        assert "CUCM no longer has this service" in page(service).status[0][1]
    assert not cucm.sent


# ----- when CUCM does not answer as it should -------------------------------------------------------------------------


def test_a_refused_password_is_never_sent_twice():
    cucm, clock = FakeCucm(), [0.0]
    cucm.status = 401
    settings = ACCOUNT

    async def steps(client):
        client._axl.guard._clock = lambda: clock[0]
        for _ in range(3):
            with pytest.raises(PasswordRefused):
                await client.read()
        assert len(cucm.asked) == 1 and "PSM tries it again in 35 min" in client.problem
        # Another certificate does not make it good.
        await client.take(Settings(**{**vars(settings), "axl_version": "14.0"}))
        with pytest.raises(PasswordRefused):
            await client.read()
        with pytest.raises(PasswordRefused):
            await client.publish(1, "Weather", False)
        assert len(cucm.asked) == 1
        # After the time that CUCM locks an account: once.
        await client.take(settings)
        clock[0] = axl.PAUSE - 1
        with pytest.raises(PasswordRefused):
            await client.read()
        assert len(cucm.asked) == 1
        clock[0] = axl.PAUSE + 1
        for _ in range(2):
            with pytest.raises(PasswordRefused):
                await client.read()
        assert len(cucm.asked) == 2
        # Another password is tried at once.
        cucm.status = 200
        await client.take(Settings(**{**vars(settings), "password": "another"}))
        await client.read()
        assert not client.problem

    run(steps, cucm, settings)


def test_a_write_without_an_answer():
    cucm = FakeCucm()

    async def steps(client):
        cucm.silent = {"addIpPhoneServices", "removeIpPhoneServices"}
        await client.publish(1, "Weather", False)  # CUCM did it: the reading after says so
        (made,) = client.reading.of(1)
        assert (await client.remove(1, made.uuid, made.digest, client.reading.who(made.uuid))).phones == 0
        assert len(cucm.sent) == 2 and not cucm.services
        # It did not do it, and does not say so.
        cucm._write, write = (lambda operation, body: cucm.sent.append(operation) or ""), cucm._write
        with pytest.raises(Unsure, match="CUCM does not answer"):
            await client.publish(1, "Weather", False)
        assert len(cucm.sent) == 3  # sent once
        # It says no.
        cucm._write, cucm.silent, cucm.fault = write, set(), "Role not found"
        with pytest.raises(AxlError, match="CUCM refused: Role not found"):
            await client.publish(1, "Weather", False)
        # It cannot be read before: nothing is sent.
        cucm.fault, cucm.status = "", 403
        with pytest.raises(AxlError, match="Standard AXL API Access"):
            await client.publish(1, "Weather", False)
        assert len(cucm.sent) == 3 and not cucm.services

    run(steps, cucm)


def test_what_the_page_says_when_a_write_fails(browser, cucm, service, page, caplog):
    caplog.set_level("INFO")
    question = page(service).press(browser, "Publish to CUCM")
    cucm.fault = "The name\nis  taken"  # one line, in the log too
    question.press(browser, "Publish to CUCM", headers=ORIGIN)
    said = [r.getMessage() for r in caplog.records if r.name.startswith("voicepsm.")]
    assert said[-2:] == ["creating CUCM's phone service “Météo”",
                         f"bjones: the service {service} (Météo) is not created in CUCM: CUCM refused: The name is taken"]
    assert page(service).status == [("error", "CUCM refused: The name is taken. Nothing was written in CUCM.")]
    cucm.fault, cucm.silent, cucm._write = "", {"addIpPhoneServices"}, lambda *_: ""
    page(service).press(browser, "Publish to CUCM").press(browser, "Publish to CUCM", headers=ORIGIN)
    assert "PSM does not know whether it is done" in page(service).status[0][1]
    cucm.add("Météo", service)  # CUCM finishes it later
    page(service).press(browser, "Refresh", headers=ORIGIN)
    assert fact(page(service), "Service") == "“Météo”, enabled"


def test_a_page_when_cucm_was_never_read(browser, state, cucm, service, page):
    state.cucm.reading = services.Reading(PUBLISHER, BASE)
    assert fact(page(service), "Service") == "CUCM was not read yet" and "Refresh" in page(service).values["Read from CUCM"]
    cucm.status = 503
    page(service).press(browser, "Refresh", headers=ORIGIN)
    shown = page(service)
    assert "Read from CUCM" not in shown.values and "Refresh" in shown.values["Last Answer"]
    cucm.status = 200
    shown.press(browser, "Refresh", headers=ORIGIN)
    assert fact(page(service), "Service") == "not in CUCM yet" and "Last Answer" not in page(service).values


def test_a_session_that_cucm_forgot():
    cucm, seen = FakeCucm(), []

    def answer(request):
        seen.append(request.headers.get("cookie", ""))
        if len(seen) == 2:
            return httpx.Response(404)
        given = cucm(request)
        given.headers["set-cookie"] = "JSESSIONIDSSO=abc; Path=/; Secure"
        return given

    async def steps(client):
        await client.read()

    run(steps, answer)
    assert seen[:3] == ["", "JSESSIONIDSSO=abc", ""]


def test_a_list_that_comes_in_several_pages(monkeypatch):
    cucm = FakeCucm()
    for i in range(1, 8):
        cucm.add(f"Service {i}", i)
    monkeypatch.setattr(axl, "PAGE", 3)
    assert {s.opens for s in reading(cucm).services} == set(range(1, 8))
    # A service goes away between two pages: everything is read again.
    rows, queries = cucm._rows, []

    def changing(query):
        found = rows(query)
        queries.append(query)
        if len(queries) == 1:
            del cucm.services[min(cucm.services)]
        return found

    cucm._rows = changing
    assert {s.uuid for s in reading(cucm).services} == set(cucm.services) and len(cucm.services) == 6


def test_an_answer_that_no_cucm_gives():
    for text in ("<html>", "", "<!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>", "<x><row><a>1</a></row></x>"):
        async def steps(client):
            with pytest.raises(AxlError, match="not understood"):
                await client.read()
            assert "not understood" in client.problem

        run(steps, lambda request, text=text: httpx.Response(200, text=text))


def test_a_problem_is_written_once(caplog):
    cucm = FakeCucm()

    async def steps(client):
        for status in (503, 503, 200, 200):
            cucm.status = status
            try:
                await client.read()
            except AxlError:
                pass

    with caplog.at_level("INFO"):
        run(steps, cucm)
    assert [r.getMessage() for r in caplog.records if r.name == "voicepsm.cucm.services"] == [
        "CUCM's phone services could not be read: CUCM has too many requests now (HTTP 503)", "CUCM's phone services are read again"]


# ----- what counts ----------------------------------------------------------------------------------------------------


def test_which_addresses_open_a_service_of_psm():
    cucm = FakeCucm()
    for name, url in {
            "Ours": f"{BASE}/service/3?name=#DEVICENAME#", "Port": "http://TESTSERVER:80/ui/phone/service/3?x=1&name=#DEVICENAME#",
            "Another server": "http://192.0.2.9/ui/phone/service/3?name=#DEVICENAME#",
            "HTTPS": "https://testserver/ui/phone/service/3?name=#DEVICENAME#",
            "A menu": f"{BASE}/menu/3?name=#DEVICENAME#", "Another application": "http://testserver/pdm/phone/service/3",
            "Not a number": f"{BASE}/service/x", "Too long": f"{BASE}/service/{'9' * 30}", "Bad": "http://[/ui/phone/service/3",
            "Bad port": "http://testserver:x/ui/phone/service/3", "Empty": "", "Directory": "Application:Cisco/CorporateDirectory"}.items():
        cucm.add(name, url)
    found = reading(cucm)
    assert [s.name for s in found.of(3)] == ["Ours", "Port"] and [s.name for s in found.elsewhere(3)] == ["Another server", "HTTPS"]
    assert not found.of(9)


def test_a_service_of_another_server(browser, state, cucm, phone, service, page, refresh, at_once):
    known = cucm.add("Météo", f"http://192.0.2.9/ui/phone/service/{service}?name=#DEVICENAME#")
    cucm.subscribe(LARGE, known)
    refresh()
    shown = page(service)
    assert fact(shown, "Service") == "not in CUCM yet" and "“Météo” of CUCM opens a service with this number on another server" in shown.html
    assert denied(phone(LARGE).open(f"service/{service}"))


def test_a_subscription_counts_by_its_own_copy_of_the_address(state, cucm, browser, phone, service, page, refresh, at_once):
    other = state.store.save_service(Service(name="Other", template="text", fields={"text": "Second"}), "bjones")
    known = cucm.add("Météo", service)
    cucm.subscribe(LARGE, known, service_url(other))  # made before the address of the service was changed
    cucm.subscribe(CORDLESS, known)
    refresh()
    assert denied(phone(LARGE).open(f"service/{service}")) and "Second" in words(phone(LARGE).open(f"service/{other}"))
    assert fact(page(service), "Old Address").startswith("in the subscription of Office: click “Update Subscriptions”")
    assert [row[0] for row in phones_of(page(service))] == [CORDLESS]
    cucm.add_profile(PROFILE, "Alice")
    cucm.subscribe(PROFILE, known, service_url(other))
    refresh()
    assert fact(page(service), "Old Address").startswith("in the subscription of Alice (device profile), Office: click")
    # A service that no longer opens anything of PSM, whose copies do.
    cucm.services[known]["url"] = "http://192.0.2.1/other"
    refresh()
    assert HELLO in words(phone(CORDLESS).open(f"service/{service}"))
    # A service that is not enabled is on no phone.
    cucm.services[known]["enabled"] = "f"
    refresh()
    assert denied(phone(CORDLESS).open(f"service/{service}"))


def test_a_user_who_is_logged_in_on_a_phone(browser, cucm, phone, service, page, refresh, at_once):
    known = cucm.add("Météo", service)
    cucm.add_profile(PROFILE, "Alice")
    cucm.subscribe(PROFILE, known)
    refresh()
    row = phones_of(page(service))[0]
    assert row[:3] == [PROFILE, "Alice", "Cisco 7975 (device profile)"] and row[4] == "CUCM subscription"
    assert denied(phone(LARGE).open(f"service/{service}"))
    cucm.logins[LARGE] = PROFILE.upper()
    assert HELLO in words(phone(LARGE).open(f"service/{service}")) and denied(phone(GRAY).open(f"service/{service}"))


def test_a_softphone_opens_nothing(state, cucm, service, page, refresh):
    known = cucm.add("Météo", service)
    cucm.devices["CIPCBOB"] = ("Bob's computer", "Cisco IP Communicator", "1")
    cucm.subscribe("CIPCBOB", known)
    refresh()
    assert not state.served(state.store.catalog()) and not state.cucm.reading.opened_by("CIPCBOB")
    assert not phones_of(page(service))
    assert [s.device for s in state.cucm.reading.to(known)] == ["CIPCBOB"]  # CUCM restarts it with the others
    cucm.add_profile(PROFILE, "Alice")
    cucm.subscribe(PROFILE, known)
    cucm.logins["CIPCBOB"] = PROFILE
    refresh()
    assert not state.served(state.store.catalog())


def test_the_names_that_cucm_accepts():
    assert ascii_name('Météo à "Besançon" – œuf', 3) == "Meteo a 'Besancon' - oeuf" and ascii_name("Погода", 3) == "Service 3"
    cucm = FakeCucm()

    async def steps(client):
        await client.publish(3, 'The "House" & <Garden>', False)
        assert not client.differences(client.reading.of(3)[0], 'The "House" & <Garden>')

    run(steps, cucm)
    assert cucm.sent[0][1]["serviceName"] == "The 'House' & <Garden>"


# ----- the service ----------------------------------------------------------------------------------------------------


def test_what_does_not_exist_is_not_asked_for(phone, cucm, at_once):
    asked = len(cucm.asked)
    assert "no longer exists" in words(phone(CORDLESS).open("service/99")) and len(cucm.asked) == asked


def test_a_phone_does_not_make_psm_ask_cucm_all_the_time(phone, cucm, service, caplog):
    asked = len(cucm.asked)
    for name in (CORDLESS, CORDLESS, LARGE):
        assert denied(phone(name).open(f"service/{service}"))
    assert len(cucm.asked) == asked  # it was read a moment ago
    assert f"refused service:{service} to {LARGE}: it was not chosen for this phone, and the phone is not subscribed to it in CUCM" in caplog.text


def test_a_cucm_that_does_not_answer_a_phone(phone, cucm, state, service, refresh, at_once, caplog, monkeypatch):
    cucm.subscribe(LARGE, cucm.add("Météo", service))
    refresh()
    cucm.status = 503
    assert HELLO in words(phone(LARGE).open(f"service/{service}"))
    assert denied(phone(CORDLESS).open(f"service/{service}"))
    assert "PSM does not know whether the phone is subscribed to it in CUCM: CUCM has too many requests now" in caplog.text
    assert HELLO in words(phone(LARGE).open(f"service/{service}"))  # what was read before stays
    # It is slow: the phone does not wait for the end.
    cucm.status = 200
    monkeypatch.setattr(services, "PATIENCE", 0.05)

    async def slow():
        await asyncio.sleep(0.5)

    monkeypatch.setattr(state.cucm, "_quietly", slow)
    assert denied(phone(CORDLESS).open(f"service/{service}")) and "CUCM has not answered yet" in caplog.text


def test_a_phone_when_cucm_was_never_read(phone, cucm, state, service, at_once):
    """PSM does not know whether it may open the service: the phone asks again by itself."""
    cucm.subscribe(CORDLESS, cucm.add("Météo", service))
    cucm.status, state.cucm.reading = 503, services.Reading(PUBLISHER, BASE)
    answer = phone(CORDLESS).open(f"service/{service}")
    assert TEXTS["en"]["wait_title"] in words(answer) and f"/service/{service}?name={CORDLESS}" in answer.headers["refresh"]
    cucm.status = 200
    assert HELLO in words(phone(CORDLESS).open(f"service/{service}"))


def test_another_password_counts_at_once():
    cucm = FakeCucm()
    cucm.subscribe(CORDLESS, cucm.add("Météo", 1))

    async def steps(client):
        cucm.status = 401
        assert "refused the password" in await client.ask_again()
        cucm.status = 200
        await client.take(Settings(**{**vars(ACCOUNT), "password": "another"}))
        assert await client.ask_again() == "" and client.reading.opened_by(CORDLESS) == {1}  # without the 10 seconds between two

    run(steps, cucm)


def test_the_service_starts_again(state, cucm, fake, service):
    def runs(state, until):
        with TestClient(create_app(state, Views(state)), base_url=SITE) as client:
            end = time.monotonic() + 5
            while not until() and time.monotonic() < end:
                client.get("/health")
            assert until()

    def again():
        return State(state.config, state.store, fake.client(), state.weather, state.satellite,
                     Cucm(state.config.phone_base_url, httpx.MockTransport(cucm)))

    cucm.subscribe(LARGE, cucm.add("Météo", service))
    runs(state, lambda: state.cucm.reading.at)
    second, asked = again(), len(cucm.asked)
    assert second.cucm.reading.opened_by(LARGE) == {service}  # before CUCM is asked
    runs(second, lambda: len(cucm.asked) > asked and not second.cucm.problem)


def test_the_time_of_the_last_reading_is_kept(state, cucm):
    with TestClient(create_app(state, Views(state)), base_url=SITE) as client:
        while not state.store.kept("phone services"):
            client.get("/health")
        state.cucm.reading = services.replace(state.cucm.reading, at="2026-12-31T10:00:00+00:00")  # read again, with nothing new
    assert '"at": "2026-12-31T10:00:00+00:00"' in state.store.kept("phone services")


def test_what_was_read_lasts_after_a_restart(state, server, cucm, phone, service, refresh, fake):
    cucm.subscribe(LARGE, cucm.add("Météo", service))
    refresh()
    while not state.store.kept("phone services").count(LARGE):
        server.get("/health")
    cucm.status = 503
    again = Cucm(BASE, httpx.MockTransport(cucm))
    again.load(state.store.kept("phone services"))
    assert again.reading == state.cucm.reading and again.reading.opened_by(LARGE) == {service}

    async def steps():
        await again.take(ACCOUNT)
        kept = again.reading.opened_by(LARGE)
        await again.take(Settings(**{**vars(ACCOUNT), "publisher": "another.example.net"}))
        return kept, again.reading.opened_by(LARGE)

    assert asyncio.run(steps()) == ({service}, set())  # another CUCM: nothing of the first one counts
    moved = Cucm("http://other.example.net/psm/phone")
    moved.load(state.store.kept("phone services"))
    assert not moved.reading.services


def test_without_an_account(state, fake, service, page, server, cucm):
    fake.cucm |= {"api_user": "", "password": ""}
    fake.version += 1
    while state.cucm.ready:
        server.get("/health")
        state.apps._changed.set()
    assert state.cucm.problem == "Voice Apps has not given PSM its account in CUCM yet"
    assert server.get("/health").json()["CUCM's phone services"] == state.cucm.problem


def test_a_certificate_that_cannot_be_used():
    async def steps(client):
        assert not client.ready and "cannot be used" in client.problem
        assert "cannot be used" in await client.ask_again()

    run(steps, FakeCucm(), Settings(**{**vars(ACCOUNT), "ca_pem": "not a certificate"}))


def test_what_is_asked_ahead_for_the_phones_that_are_subscribed(state, cucm, fake):
    lyon = state.store.save_service(weather_service("Lyon", "days", "satellite"), "bjones")
    paris = state.store.save_service(weather_service("Paris", "days", city=PARIS), "bjones")
    known = cucm.add("Lyon", lyon)
    with TestClient(create_app(state, Views(state)), base_url=SITE) as client:
        while not (state.phones.ready and state.cucm.reading.at):
            client.get("/health")
        assert state.ahead.wanted() == ([], [])
        cucm.subscribe(TEXT_ONLY, known)
        client.portal.call(state.cucm.read)
        places, maps = state.ahead.wanted()
        assert [place.name for place in places] == ["Lyon"] and not maps
        cucm.add("Paris", paris, everywhere=True)
        client.portal.call(state.cucm.read)
        assert {place.name for place in state.ahead.wanted()[0]} == {"Lyon", "Paris"}
        assert state.served(state.store.catalog()) == {COLOR_TOUCH, CORDLESS, LARGE, TEXT_ONLY, GRAY}


def test_the_guard():
    clock = [0.0]
    guard = Guard(lambda: clock[0])
    guard.check()
    guard.refused()
    with pytest.raises(PasswordRefused):
        guard.check()
    guard.accepted()
    guard.check()
    assert issubclass(Changed, Exception) and not issubclass(Changed, AxlError)
