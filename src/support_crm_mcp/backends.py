"""The two interfaces the tools are written against, and the mock versions that read fixtures/*.json."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

FIXTURES = Path(__file__).parent / "fixtures"
# "now" for the mock data, so age-based answers don't change from day to day
FIXTURE_NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)

SLA_HOURS = {"enterprise": 4, "pro": 24, "free": 72}


class BackendError(Exception):
    """An API problem, worded so it can be shown to the model as it is."""


class Ticket(BaseModel):
    id: int
    subject: str
    description: str = ""
    priority: str | None = None
    status: str
    requester_email: str | None = None
    requester_name: str | None = None
    created_at: datetime
    internal_notes: list[str] = []


class Account(BaseModel):
    id: str
    name: str
    domain: str | None = None
    plan: str = "free"
    sla_hours: int = 72
    seats: int | None = None
    owner: str | None = None
    renewal_date: str | None = None


class Contact(BaseModel):
    id: str
    account_id: str | None = None
    name: str
    email: str | None = None
    title: str | None = None
    is_primary: bool = False


class SupportBackend(Protocol):
    name: str

    def now(self) -> datetime: ...
    def search_tickets(self, query: str = "", status: str | None = None, priority: str | None = None,
                       limit: int = 20) -> list[Ticket]: ...
    def get_ticket(self, ticket_id: int) -> Ticket | None: ...
    def add_internal_note(self, ticket_id: int, text: str) -> None: ...


class CRMBackend(Protocol):
    name: str

    def find_account(self, name_or_domain: str) -> list[Account]: ...
    def get_account(self, account_id: str) -> Account | None: ...
    def list_contacts(self, account_id: str) -> list[Contact]: ...


def _load(name: str) -> list[dict]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class MockSupport:
    name = "mock"

    def __init__(self):
        self.tickets = [Ticket(**t) for t in _load("tickets")]

    def now(self) -> datetime:
        return FIXTURE_NOW

    def search_tickets(self, query="", status=None, priority=None, limit=20):
        words = query.lower().split()
        found = []
        for t in self.tickets:
            text = f"{t.subject} {t.description} {t.requester_email}".lower()
            if status and t.status != status:
                continue
            if priority and t.priority != priority:
                continue
            if all(w in text for w in words):
                found.append(t)
        found.sort(key=lambda t: t.created_at, reverse=True)
        return found[:limit]

    def get_ticket(self, ticket_id):
        return next((t for t in self.tickets if t.id == ticket_id), None)

    def add_internal_note(self, ticket_id, text):
        ticket = self.get_ticket(ticket_id)
        if ticket is None:
            raise BackendError(f"Ticket {ticket_id} not found")
        ticket.internal_notes.append(text)


class MockCRM:
    name = "mock"

    def __init__(self):
        self.accounts = [Account(**a) for a in _load("accounts")]
        self.contacts = [Contact(**c) for c in _load("contacts")]

    def find_account(self, name_or_domain):
        needle = name_or_domain.strip().lower()
        if not needle:
            return []
        return [a for a in self.accounts if needle in a.name.lower() or needle == (a.domain or "").lower()]

    def get_account(self, account_id):
        return next((a for a in self.accounts if a.id == account_id), None)

    def list_contacts(self, account_id):
        return [c for c in self.contacts if c.account_id == account_id]
