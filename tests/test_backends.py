import json

import httpx
import pytest
import respx

from support_crm_mcp.backends import BackendError
from support_crm_mcp.hubspot import BASE, HubSpotBackend
from support_crm_mcp.server import backends_from_env
from support_crm_mcp.zendesk import ZendeskBackend

ZD = "https://acme.zendesk.com/api/v2"
RAW_TICKET = {"id": 7, "subject": "Help", "description": "It broke", "priority": "high", "status": "open",
              "requester_id": 55, "created_at": "2026-11-29T10:00:00Z"}
USER = {"id": 55, "email": "ana@northwind.example", "name": "Ana"}


@pytest.fixture
def zendesk():
    return ZendeskBackend("acme", "bot@acme.example", "token")


@respx.mock
def test_zendesk_search_builds_query_and_looks_up_requesters(zendesk):
    search = respx.get(f"{ZD}/search.json").mock(return_value=httpx.Response(200, json={"results": [RAW_TICKET]}))
    respx.get(f"{ZD}/users/show_many.json").mock(return_value=httpx.Response(200, json={"users": [USER]}))

    (ticket,) = zendesk.search_tickets("checkout", status="open", priority="high")
    assert search.calls[0].request.url.params["query"] == "type:ticket status:open priority:high checkout"
    assert ticket.requester_email == "ana@northwind.example"
    assert ticket.priority == "high"


@respx.mock
def test_zendesk_get_ticket_collects_internal_notes(zendesk):
    respx.get(f"{ZD}/tickets/7.json").mock(
        return_value=httpx.Response(200, json={"ticket": RAW_TICKET, "users": [USER]}))
    respx.get(f"{ZD}/tickets/7/comments.json").mock(return_value=httpx.Response(200, json={"comments": [
        {"body": "It broke", "public": True}, {"body": "[AI draft] check logs", "public": False}]}))
    ticket = zendesk.get_ticket(7)
    assert ticket.internal_notes == ["[AI draft] check logs"]
    assert ticket.requester_name == "Ana"


@respx.mock
def test_zendesk_missing_ticket_is_none(zendesk):
    respx.get(f"{ZD}/tickets/9.json").mock(return_value=httpx.Response(404, json={"error": "RecordNotFound"}))
    assert zendesk.get_ticket(9) is None


@respx.mock
def test_zendesk_note_is_private(zendesk):
    route = respx.put(f"{ZD}/tickets/7.json").mock(return_value=httpx.Response(200, json={"ticket": RAW_TICKET}))
    zendesk.add_internal_note(7, "[AI draft] hello")
    assert json.loads(route.calls[0].request.content) == {
        "ticket": {"comment": {"body": "[AI draft] hello", "public": False}}}


@respx.mock
def test_zendesk_errors_say_what_to_check(zendesk):
    respx.get(f"{ZD}/search.json").mock(return_value=httpx.Response(401, text="<html>secret internals</html>"))
    with pytest.raises(BackendError) as exc:
        zendesk.search_tickets("x")
    assert str(exc.value) == "Zendesk returned 401: check ZENDESK_EMAIL and ZENDESK_API_TOKEN"

    respx.get(f"{ZD}/search.json").mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(BackendError, match="Could not reach Zendesk"):
        zendesk.search_tickets("x")


COMPANY = {"id": "900", "properties": {"name": "Northwind Traders", "domain": "northwind.example",
                                       "numberofemployees": "120", "plan": "Enterprise"}}


@pytest.fixture
def hubspot():
    return HubSpotBackend("pat-test")


@respx.mock
def test_hubspot_find_account_searches_name_or_domain(hubspot):
    route = respx.post(f"{BASE}/crm/v3/objects/companies/search").mock(
        return_value=httpx.Response(200, json={"results": [COMPANY]}))
    (account,) = hubspot.find_account("Northwind.example")
    assert (account.plan, account.sla_hours, account.seats) == ("enterprise", 4, 120)
    groups = json.loads(route.calls[0].request.content)["filterGroups"]
    assert groups[0]["filters"][0] == {"propertyName": "domain", "operator": "EQ", "value": "northwind.example"}
    assert route.calls[0].request.headers["Authorization"] == "Bearer pat-test"


@respx.mock
def test_hubspot_unknown_plan_counts_as_free(hubspot):
    company = {"id": "1", "properties": {"name": "X", "plan": "platinum"}}
    respx.get(f"{BASE}/crm/v3/objects/companies/1").mock(return_value=httpx.Response(200, json=company))
    assert hubspot.get_account("1").plan == "free"
    respx.get(f"{BASE}/crm/v3/objects/companies/2").mock(return_value=httpx.Response(404, json={}))
    assert hubspot.get_account("2") is None


@respx.mock
def test_hubspot_contacts_come_from_associations(hubspot):
    respx.get(f"{BASE}/crm/v4/objects/companies/900/associations/contacts").mock(
        return_value=httpx.Response(200, json={"results": [{"toObjectId": 11}, {"toObjectId": 12}]}))
    read = respx.post(f"{BASE}/crm/v3/objects/contacts/batch/read").mock(return_value=httpx.Response(200, json={
        "results": [{"id": "11", "properties": {"firstname": "Ana", "lastname": "Chen", "email": "ana@n.example",
                                                "jobtitle": "CTO"}},
                    {"id": "12", "properties": {"email": "ops@n.example"}}]}))
    contacts = hubspot.list_contacts("900")
    assert [(c.name, c.title) for c in contacts] == [("Ana Chen", "CTO"), ("ops@n.example", None)]
    assert json.loads(read.calls[0].request.content)["inputs"] == [{"id": "11"}, {"id": "12"}]


@respx.mock
def test_hubspot_error_message(hubspot):
    respx.post(f"{BASE}/crm/v3/objects/companies/search").mock(return_value=httpx.Response(401, json={}))
    with pytest.raises(BackendError, match="HubSpot returned 401: check HUBSPOT_TOKEN"):
        hubspot.find_account("x")


def test_env_picks_mock_or_real(monkeypatch):
    for key in ("ZENDESK_SUBDOMAIN", "ZENDESK_EMAIL", "ZENDESK_API_TOKEN", "HUBSPOT_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    support, crm = backends_from_env()
    assert (support.name, crm.name) == ("mock", "mock")

    monkeypatch.setenv("ZENDESK_SUBDOMAIN", "acme")
    monkeypatch.setenv("ZENDESK_EMAIL", "bot@acme.example")
    monkeypatch.setenv("ZENDESK_API_TOKEN", "t")
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat")
    support, crm = backends_from_env()
    assert (support.name, crm.name) == ("zendesk", "hubspot")
