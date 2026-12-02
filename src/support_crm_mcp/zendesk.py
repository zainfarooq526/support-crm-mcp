"""Zendesk Support backend (API token auth).

Written from the Zendesk API reference and tested with mocked HTTP. Not yet run against a live account.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from support_crm_mcp.backends import BackendError, Ticket

HINTS = {
    401: "check ZENDESK_EMAIL and ZENDESK_API_TOKEN",
    403: "the API user is not allowed to do this",
    404: "not found",
    429: "rate limited, try again in a minute",
}


class ZendeskBackend:
    name = "zendesk"

    def __init__(self, subdomain: str, email: str, api_token: str, client: httpx.Client | None = None):
        self.client = client or httpx.Client(timeout=15)
        self.base = f"https://{subdomain}.zendesk.com/api/v2"
        self.auth = (f"{email}/token", api_token)

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            resp = self.client.request(method, self.base + path, auth=self.auth, **kwargs)
        except httpx.HTTPError as exc:
            raise BackendError(f"Could not reach Zendesk: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            hint = HINTS.get(resp.status_code, "see the Zendesk status page")
            raise BackendError(f"Zendesk returned {resp.status_code}: {hint}")
        return resp.json()

    def _emails(self, user_ids: set[int]) -> dict[int, dict]:
        if not user_ids:
            return {}
        data = self._request("GET", "/users/show_many.json", params={"ids": ",".join(map(str, sorted(user_ids)))})
        return {u["id"]: u for u in data.get("users", [])}

    @staticmethod
    def _ticket(raw: dict, users: dict[int, dict]) -> Ticket:
        requester = users.get(raw.get("requester_id"), {})
        return Ticket(
            id=raw["id"], subject=raw.get("subject") or "", description=raw.get("description") or "",
            priority=raw.get("priority"), status=raw["status"], requester_email=requester.get("email"),
            requester_name=requester.get("name"), created_at=raw["created_at"],
        )

    def search_tickets(self, query="", status=None, priority=None, limit=20):
        parts = ["type:ticket"]
        if status:
            parts.append(f"status:{status}")
        if priority:
            parts.append(f"priority:{priority}")
        if query:
            parts.append(query)
        data = self._request("GET", "/search.json", params={
            "query": " ".join(parts), "sort_by": "created_at", "sort_order": "desc", "per_page": min(limit, 100)})
        results = data.get("results", [])[:limit]
        users = self._emails({r["requester_id"] for r in results if r.get("requester_id")})
        return [self._ticket(r, users) for r in results]

    def get_ticket(self, ticket_id):
        try:
            data = self._request("GET", f"/tickets/{ticket_id}.json", params={"include": "users"})
        except BackendError as exc:
            if "404" in str(exc):
                return None
            raise
        users = {u["id"]: u for u in data.get("users", [])}
        ticket = self._ticket(data["ticket"], users)
        comments = self._request("GET", f"/tickets/{ticket_id}/comments.json").get("comments", [])
        ticket.internal_notes = [c.get("body", "") for c in comments if not c.get("public", True)]
        return ticket

    def add_internal_note(self, ticket_id, text):
        self._request("PUT", f"/tickets/{ticket_id}.json",
                      json={"ticket": {"comment": {"body": text, "public": False}}})
