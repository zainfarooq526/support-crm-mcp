"""HubSpot CRM backend: companies are accounts, their associated contacts are the contacts.

HubSpot has no built-in "plan" on a company, so the plan is read from a custom company property
(HUBSPOT_PLAN_PROPERTY, default "plan") holding free, pro or enterprise.

Written from the HubSpot API reference and tested with mocked HTTP. Not yet run against a live portal.
"""

from __future__ import annotations

import httpx

from support_crm_mcp.backends import SLA_HOURS, Account, BackendError, Contact

BASE = "https://api.hubapi.com"
HINTS = {401: "check HUBSPOT_TOKEN", 403: "the private app is missing a scope", 429: "rate limited, try again shortly"}


class HubSpotBackend:
    name = "hubspot"

    def __init__(self, token: str, plan_property: str = "plan", client: httpx.Client | None = None):
        self.client = client or httpx.Client(timeout=15)
        self.headers = {"Authorization": f"Bearer {token}"}
        self.plan_property = plan_property
        self.company_properties = ["name", "domain", "numberofemployees", plan_property]

    def _request(self, method: str, path: str, **kwargs) -> dict | None:
        try:
            resp = self.client.request(method, BASE + path, headers=self.headers, **kwargs)
        except httpx.HTTPError as exc:
            raise BackendError(f"Could not reach HubSpot: {type(exc).__name__}") from exc
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise BackendError(f"HubSpot returned {resp.status_code}: {HINTS.get(resp.status_code, 'request failed')}")
        return resp.json()

    def _account(self, company: dict) -> Account:
        props = company.get("properties") or {}
        plan = (props.get(self.plan_property) or "free").lower()
        if plan not in SLA_HOURS:
            plan = "free"
        seats = props.get("numberofemployees")
        return Account(id=company["id"], name=props.get("name") or "(no name)", domain=props.get("domain"),
                       plan=plan, sla_hours=SLA_HOURS[plan], seats=int(seats) if seats else None)

    def find_account(self, name_or_domain):
        needle = name_or_domain.strip()
        if not needle:
            return []
        # two filter groups are OR-ed: exact domain, or a word in the name
        body = {
            "filterGroups": [
                {"filters": [{"propertyName": "domain", "operator": "EQ", "value": needle.lower()}]},
                {"filters": [{"propertyName": "name", "operator": "CONTAINS_TOKEN", "value": needle}]},
            ],
            "properties": self.company_properties,
            "limit": 20,
        }
        data = self._request("POST", "/crm/v3/objects/companies/search", json=body) or {}
        return [self._account(c) for c in data.get("results", [])]

    def get_account(self, account_id):
        company = self._request("GET", f"/crm/v3/objects/companies/{account_id}",
                                params={"properties": ",".join(self.company_properties)})
        return self._account(company) if company else None

    def list_contacts(self, account_id):
        links = self._request("GET", f"/crm/v4/objects/companies/{account_id}/associations/contacts",
                              params={"limit": 100}) or {}
        ids = [str(r["toObjectId"]) for r in links.get("results", [])]
        if not ids:
            return []
        data = self._request("POST", "/crm/v3/objects/contacts/batch/read", json={
            "inputs": [{"id": i} for i in ids], "properties": ["firstname", "lastname", "email", "jobtitle"]}) or {}
        contacts = []
        for c in data.get("results", []):
            p = c.get("properties") or {}
            name = " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x) or p.get("email") or "(no name)"
            contacts.append(Contact(id=c["id"], account_id=account_id, name=name, email=p.get("email"),
                                    title=p.get("jobtitle")))
        return contacts
