from __future__ import annotations

from typing import Protocol
import hashlib

from ..domain.models import Interval


class CalendarError(RuntimeError):
    pass


class Unavailable(CalendarError):
    pass


class RemoteConflict(CalendarError):
    pass


class Uncertain(CalendarError):
    """The request may have committed remotely. Read by identity before retrying."""


def event_id(booking_id):
    return hashlib.sha256(booking_id.encode()).hexdigest()[:40]


def matches(event, target):
    return bool(event and event.get("status") != "cancelled" and
                all(event.get(k) == target.get(k) for k in ("id", "booking_id", "interval", "people")))


class Calendar(Protocol):
    def list_events(self, person: str, horizon: Interval) -> list[dict]: ...
    def get(self, identity: str) -> dict | None: ...
    def put(self, event: dict, etag: str | None = None) -> dict: ...
    def delete(self, identity: str, etag: str) -> None: ...


class FakeCalendar:
    """A durable remote simulator, deliberately stored separately from bookings."""
    def __init__(self, store):
        self.store = store
        self.failures = {}
        self.after_write = None
        self.writes = 0

    def fail(self, booking_id, mode):
        self.failures[booking_id] = mode

    def list_events(self, person, horizon):
        access = self.store.get("calendar_access", person, {"available": True})
        if not access["available"]:
            raise Unavailable("Calendar access unavailable: " + person)
        return [e for kind in ("remote_event", "external_event") for e in self.store.all(kind)
                if e.get("status") != "cancelled" and person in e["people"]
                and Interval.read(e["interval"]).overlaps(horizon)]

    def get(self, identity):
        return self.store.get("remote_event", identity)

    def put(self, event, etag=None):
        mode = self.failures.pop(event["booking_id"], None)
        if mode == "before_write":
            raise Unavailable("Simulated unavailable calendar")
        if mode == "timeout_before_write":
            raise Uncertain("Simulated timeout before insertion")
        old = self.get(event["id"])
        if old and etag is None:
            raise RemoteConflict("Event identity already exists")
        if old and old["etag"] != etag:
            raise RemoteConflict("Event was edited externally")
        if etag and not old:
            raise RemoteConflict("Event was deleted externally")
        result = dict(event, etag=str(int(old["etag"]) + 1) if old else "1", status="confirmed")
        self.store.put("remote_event", event["id"], result)
        self.writes += 1
        if self.after_write:
            self.after_write(result)
        if mode == "timeout_after_write":
            raise Uncertain("Simulated timeout after insertion")
        return result

    def delete(self, identity, etag):
        old = self.get(identity)
        if not old or old.get("status") == "cancelled":
            return
        if old["etag"] != etag:
            raise RemoteConflict("Event was edited before cancellation")
        mode = self.failures.pop(old["booking_id"], None)
        if mode == "before_write":
            raise Unavailable("Simulated unavailable calendar")
        self.store.put("remote_event", identity, dict(old, status="cancelled", etag=str(int(old["etag"]) + 1)))
        self.writes += 1
        if mode == "timeout_after_write":
            raise Uncertain("Simulated timeout after deletion")
