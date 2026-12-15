from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3
import uuid

from .domain import Applicant, Choice, Interval, PlanningInput, instant, plan
from .integrations.calendar import CalendarError, RemoteConflict, Uncertain, event_id, matches
from .store import encode
from .workflow import ValidationError, Workflow


def utc_now():
    return datetime.now(timezone.utc)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


class Coordinator:
    def __init__(self, store, calendar, clock=utc_now, recruiter="recruiter", sync_source=None):
        self.store, self.calendar, self.clock = store, calendar, clock
        self.recruiter, self.sync_source = recruiter, sync_source
        self.workflow = Workflow(store, clock)

    def role(self, role_id):
        role = self.store.get("role", role_id)
        if not role:
            raise ValidationError("Unknown role: " + role_id)
        return role

    def _sync(self):
        if self.sync_source:
            result = self.workflow.sync(self.sync_source())
            if result["errors"]:
                raise ValidationError("Decision sync has invalid rows; resolve them before planning or applying")

    def configure(self, fixture, expected_version, actor):
        """Explicit recruiter action for changed constraints; workflow rows are untouched."""
        if actor != self.recruiter:
            raise ValidationError("Only the recruiter can change scheduling constraints")
        from .validation import load_fixture
        from .store import Store
        temporary = Store(":memory:")
        try:
            load_fixture(temporary, fixture)
        finally:
            temporary.close()
        proposed = fixture["role"][0]
        with self.store.transaction():
            current = self.role(proposed["id"])
            if current["config_version"] != expected_version:
                raise ValidationError("Configuration version changed; review current constraints")
            if proposed.get("round_order") != current.get("round_order"):
                raise ValidationError("Running role round order is pinned; create a new role for a different round sequence")
            proposed = {**proposed, "config_version": expected_version + 1}
            self.store.put("role", proposed["id"], proposed)
            for kind in ("candidate", "panel"):
                for person in fixture[kind]:
                    self.store.put(kind, person["id"], person)
            self.store.log(self.clock().isoformat(), "recruiter_configuration", proposed["id"], {"actor": actor, "version": expected_version + 1})
        return {"role": proposed["id"], "config_version": expected_version + 1,
                "next_action": "Generate and approve a fresh schedule preview."}

    def refresh(self, role_id):
        role = self.role(role_id)
        horizon = Interval.read(role["horizon"])
        panels = sorted({p for r in role["rounds"].values() for p in r["interviewers"]})
        errors = []
        for person in ["organizer", *panels]:
            try:
                events = self.calendar.list_events(person, horizon)
                body = {"id": person, "available": True, "events": events,
                        "checked_at": self.clock().isoformat()}
            except CalendarError as exc:
                body = {"id": person, "available": False, "events": [],
                        "checked_at": self.clock().isoformat(), "error": str(exc)}
                errors.append({"person": person, "error": str(exc)})
            self.store.put("snapshot", role_id + ":" + person, body)
        # Detect manual organizer changes before a preview can label them "keep".
        organizer = self.store.get("snapshot", role_id + ":organizer", {})
        observed = {e["id"]: e for e in organizer.get("events", [])}
        if organizer.get("available"):
            for booking in self.store.all("booking"):
                if booking["role"] != role_id or booking["status"] in {"cancelled", "completed"}:
                    continue
                event = observed.get(event_id(booking["id"]))
                target = {"id": event_id(booking["id"]), "booking_id": booking["id"],
                          "interval": booking["interval"], "people": booking["people"]}
                if not matches(event, target) or event["etag"] != booking["etag"]:
                    booking.update(status="review_required", reason="remote_event_changed", observed_remote=event)
                    self.store.put("booking", booking["id"], booking)
        return errors

    def _managed_ids(self):
        return {event_id(b["id"]) for b in self.store.all("booking")} | {
            json.loads(o["body"])["target"]["id"] for o in self.store.db.execute("SELECT body FROM operations")}

    def _input(self, role_id):
        role = self.role(role_id)
        apps = [a for a in self.store.all("application") if a["role"] == role_id]
        eligible = []
        for app in apps:
            attempt = self.store.get("attempt", app["current_attempt"])
            if app["state"] == "active" and attempt["state"] in {"ready", "scheduled", "reschedule_review"}:
                person = self.store.get("candidate", app["candidate"])
                windows = person.get("windows") if person else None
                booking = self.store.get("booking", attempt["id"])
                existing = Choice.read(booking) if booking and booking["status"] != "cancelled" else None
                eligible.append(Applicant(app["id"], app["candidate"], attempt["id"], attempt["round"],
                                          instant(attempt["opened_at"]),
                                          [Interval.read(w) for w in windows] if windows is not None else None, existing))
        movable = {a.attempt for a in eligible}
        busy = {}
        managed = self._managed_ids()
        panels = {}
        checked = {}
        organizer = self.store.get("snapshot", role_id + ":organizer")
        organizer_ok = organizer and organizer["available"] and self._fresh(organizer)
        panel_ids = {p for r in role["rounds"].values() for p in r["interviewers"]}
        for person in ["organizer", *sorted(panel_ids)]:
            snap = self.store.get("snapshot", role_id + ":" + person)
            checked[person] = snap["checked_at"] if snap else None
            known = organizer_ok and snap and snap["available"] and self._fresh(snap)
            panel = self.store.get("panel", person)
            windows = panel.get("windows") if panel else None
            if person != "organizer":
                panels[person] = [Interval.read(w) for w in windows] if known and windows is not None else None
            if known:
                for event in snap["events"]:
                    if event["id"] not in managed:
                        for who in event["people"]:
                            busy.setdefault(who, []).append(Interval.read(event["interval"]))
        for booking in self.store.all("booking"):
            if booking["status"] != "cancelled" and booking["id"] not in movable:
                for who in booking["people"]:
                    busy.setdefault(who, []).append(Interval.read(booking["interval"]))
        return PlanningInput(role_id, eligible, role["rounds"], [Interval.read(h) for h in role["hours"]],
                             Interval.read(role["horizon"]), self.clock(), panels, busy, checked)

    def _fresh(self, snapshot):
        age = self.clock() - instant(snapshot["checked_at"])
        return timedelta(0) <= age <= timedelta(minutes=5)

    def fingerprint(self, role_id):
        """Bind authorization to business inputs, not to our own write receipts."""
        role = self.role(role_id)
        apps = [a for a in self.store.all("application") if a["role"] == role_id]
        panels = sorted({p for r in role["rounds"].values() for p in r["interviewers"]})
        managed = self._managed_ids()
        snapshots = []
        for person in ["organizer", *panels]:
            snap = self.store.get("snapshot", role_id + ":" + person, {})
            snapshots.append({"person": person, "available": snap.get("available", False),
                              "events": sorted([e for e in snap.get("events", []) if e["id"] not in managed], key=lambda e: e["id"])})
        return digest({"role": role, "applications": apps,
                       "candidates": [self.store.get("candidate", c) for c in sorted({a["candidate"] for a in apps})],
                       "panels": [self.store.get("panel", p) for p in panels], "snapshots": snapshots})

    def preview(self, role_id, max_nodes=100_000):
        self._sync()
        self.refresh(role_id)
        with self.store.transaction():
            data = self._input(role_id)
            result = plan(data, max_nodes)
            rows = []
            for app in data.applicants:
                if app.id not in result.assignments:
                    continue
                chosen = result.assignments[app.id]
                before = self.store.get("booking", app.attempt)
                action = "book" if not app.existing else "keep" if chosen == app.existing else "move"
                if before and before["status"] == "review_required":
                    action = "move"
                rows.append({"application": app.id, "candidate": app.candidate, "attempt": app.attempt,
                             "round": app.round_id, "action": action, **chosen.json(),
                             "before": before, "waiting_since": app.waiting_since.isoformat()})
            for booking in self.store.all("booking"):
                if booking["role"] != role_id or booking["status"] in {"cancelled", "completed"}:
                    continue
                app = self.store.get("application", booking["application"])
                attempt = self.store.get("attempt", booking["id"])
                if app["state"] in {"rejected", "withdrawn"} or attempt["state"] == "invalidated":
                    rows.append({"application":app["id"], "candidate":app["candidate"], "attempt":attempt["id"],
                                 "round":attempt["round"], "action":"cancel", "interviewer":booking["interviewer"],
                                 "interval":booking["interval"], "before":booking, "waiting_since":attempt["opened_at"]})
            role = self.role(role_id)
            version = self.store.db.execute("SELECT COALESCE(MAX(version),0)+1 FROM proposals").fetchone()[0]
            proposal = {"id": "plan-" + uuid.uuid4().hex[:12], "version": version, "role": role_id,
                        "config_version": role["config_version"], "created_at": self.clock().isoformat(),
                        "expires_at": (self.clock() + timedelta(minutes=15)).isoformat(),
                        "fingerprint": self.fingerprint(role_id), "rows": sorted(rows, key=lambda r: r["application"]),
                        **{k: v for k, v in result.json().items() if k != "assignments"}}
            self.store.db.execute("INSERT INTO proposals(id,version,body) VALUES(?,?,?)", (proposal["id"], version, encode(proposal)))
            self.store.log(self.clock().isoformat(), "preview", proposal["id"], {"version": version})
        return proposal

    def proposal(self, identity):
        row = self.store.db.execute("SELECT * FROM proposals WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValidationError("Unknown proposal")
        return row, json.loads(row["body"])

    def approve(self, identity, version, actor):
        if actor != self.recruiter:
            raise ValidationError("Approval requires the configured recruiter identity")
        with self.store.transaction():
            row, proposal = self.proposal(identity)
            self._validate_proposal(proposal, version)
            if row["approved_by"] and row["approved_by"] != actor:
                raise ValidationError("Proposal already approved by another actor")
            self.store.db.execute("UPDATE proposals SET approved_by=?,approved_at=? WHERE id=?", (actor, self.clock().isoformat(), identity))
            self.store.log(self.clock().isoformat(), "recruiter_approval", identity, {"actor": actor, "version": version})
        return {"proposal": identity, "version": version, "approved_by": actor}

    def _validate_proposal(self, proposal, version):
        if proposal["version"] != version:
            raise ValidationError("Approval version does not match the preview")
        if self.clock() >= instant(proposal["expires_at"]):
            raise ValidationError("Proposal expired; generate a fresh preview")
        if proposal["fingerprint"] != self.fingerprint(proposal["role"]):
            raise ValidationError("Inputs changed; generate and approve a fresh preview")

    def apply(self, identity, version):
        self._sync()
        row, proposal = self.proposal(identity)
        if not row["approved_by"]:
            raise ValidationError("Direct recruiter approval is required")
        self.refresh(proposal["role"])
        with self.store.transaction():
            self._validate_proposal(proposal, version)
            feasible = {a.id: a for a in self._input(proposal["role"]).applicants}
            from .domain.planner import options
            for item in proposal["rows"]:
                op_id = self._op_id(identity, item)
                op = self.store.db.execute("SELECT state FROM operations WHERE id=?", (op_id,)).fetchone()
                if op:
                    continue
                if item["action"] == "cancel":
                    if self.store.get("booking", item["attempt"]) != item["before"]:
                        raise ValidationError("Cancellation target changed; approve a fresh version")
                    continue
                app = feasible.get(item["application"])
                if not app or Choice.read(item) not in options(self._input(proposal["role"]), app)[0]:
                    raise ValidationError("An approved interval is no longer feasible")
                if self.store.get("booking", item["attempt"]) != item["before"]:
                    raise ValidationError("Booking changed since preview; approve a fresh version")
        receipts = []
        for item in proposal["rows"]:
            if item["action"] == "keep":
                receipts.append({"application": item["application"], "state": "kept"})
            else:
                receipts.append(self._cancel_item(proposal, item) if item["action"] == "cancel" else self._apply_item(proposal, item))
        return {"proposal": identity, "receipts": receipts,
                "complete": all(r["state"] in {"succeeded", "kept"} for r in receipts), "blocked": proposal["blocked"]}

    @staticmethod
    def _op_id(proposal_id, item):
        return digest([proposal_id, item["attempt"], item["interval"], item["interviewer"]])

    def _reserve(self, booking_id, people, interval):
        for person in people:
            for cell in Interval.read(interval).cells():
                old = self.store.db.execute("SELECT booking_id FROM reservations WHERE person=? AND cell=?", (person, cell)).fetchone()
                if old and old["booking_id"] != booking_id:
                    raise ValidationError("Local reservation conflict for " + person)
                self.store.db.execute("INSERT OR IGNORE INTO reservations VALUES(?,?,?,?)", (person, cell, booking_id, "pending"))

    def _apply_item(self, proposal, item):
        op_id = self._op_id(proposal["id"], item)
        try:
            with self.store.transaction():
                row = self.store.db.execute("SELECT * FROM operations WHERE id=?", (op_id,)).fetchone()
                if row:
                    body = json.loads(row["body"])
                    if row["state"] == "succeeded":
                        booking = self.store.get("booking", item["attempt"])
                        state = "succeeded" if booking and booking["status"] == "confirmed" and booking["interval"] == item["interval"] else "review_required"
                        return {"application": item["application"], "state": state, "receipt": body["receipt"], "replayed": True}
                    if row["state"] in {"pending", "uncertain", "conflict"}:
                        return {"application": item["application"], "state": row["state"], "operation": op_id, "next_action": "Reconcile this operation before retrying."}
                if proposal["fingerprint"] != self.fingerprint(proposal["role"]):
                    raise ValidationError("Inputs changed during batch; preview again")
                app = self.store.get("application", item["application"])
                attempt = self.store.get("attempt", item["attempt"])
                if app["state"] != "active" or app["current_attempt"] != item["attempt"] or attempt["state"] not in {"ready", "scheduled", "reschedule_review"}:
                    raise ValidationError("Attempt is no longer eligible")
                if not row and self.store.get("booking", item["attempt"]) != item["before"]:
                    raise ValidationError("Booking changed since preview")
                people = sorted([item["candidate"], item["interviewer"], "organizer"])
                # Organizer is a container, not a constrained panel resource.
                self._reserve(item["attempt"], [p for p in people if p != "organizer"], item["interval"])
                target = {"id": event_id(item["attempt"]), "booking_id": item["attempt"],
                          "interval": item["interval"], "people": people,
                          "application": item["application"], "round": item["round"]}
                before = item["before"] or {}
                observed = before.get("observed_remote")
                expected_etag = observed["etag"] if observed and observed.get("booking_id") == item["attempt"] else before.get("etag")
                body = {"target": target, "item": item, "expected_etag": expected_etag,
                        "role": proposal["role"], "fingerprint": proposal["fingerprint"]}
                self.store.db.execute("INSERT INTO operations VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,body=excluded.body",
                                      (op_id, proposal["id"], item["attempt"], "pending", encode(body)))
                self.store.log(self.clock().isoformat(), "operation_reserved", op_id, {"booking": item["attempt"]})
        except (ValidationError, sqlite3.IntegrityError) as exc:
            return {"application": item["application"], "state": "blocked", "error": str(exc)}
        try:
            current = self.calendar.get(target["id"])
            if matches(current, target):
                if body["expected_etag"] and current["etag"] != body["expected_etag"]:
                    raise RemoteConflict("Calendar event version changed")
                remote = current
            elif current and not body["expected_etag"]:
                raise RemoteConflict("Event identity is already occupied")
            else:
                remote = self.calendar.put(target, body["expected_etag"])
            return self._finish(op_id, body, remote)
        except CalendarError as exc:
            # Keep reservations for every unknown write outcome. Definitive failures
            # release only newly reserved cells, preserving the original booking.
            state = "uncertain" if isinstance(exc, Uncertain) else "conflict" if isinstance(exc, RemoteConflict) else "failed"
            body["error"] = str(exc)
            with self.store.transaction():
                self.store.db.execute("UPDATE operations SET state=?,body=? WHERE id=?", (state, encode(body), op_id))
                if state == "failed":
                    self._restore_old_reservations(body)
                self.store.log(self.clock().isoformat(), "operation_" + state, op_id)
            return {"application": item["application"], "operation": op_id, "state": state, "error": str(exc)}

    def _restore_old_reservations(self, body):
        booking_id = body["target"]["booking_id"]
        self.store.db.execute("DELETE FROM reservations WHERE booking_id=? AND phase='pending'", (booking_id,))

    def _cancel_item(self, proposal, item):
        op_id = self._op_id(proposal["id"], item)
        try:
            with self.store.transaction():
                row = self.store.db.execute("SELECT * FROM operations WHERE id=?", (op_id,)).fetchone()
                if row and row["state"] in {"succeeded", "pending", "uncertain", "conflict"}:
                    return {"application":item["application"], "state":row["state"], "operation":op_id, "replayed":True}
                if proposal["fingerprint"] != self.fingerprint(proposal["role"]):
                    raise ValidationError("Inputs changed; approve cancellation again")
                before = self.store.get("booking", item["attempt"])
                if before != item["before"]:
                    raise ValidationError("Cancellation target changed")
                observed = before.get("observed_remote")
                expected_etag = observed["etag"] if observed and observed.get("booking_id") == item["attempt"] else before["etag"]
                body = {"target": {"id": event_id(item["attempt"]), "booking_id":item["attempt"], "status":"cancelled"},
                        "item":item, "expected_etag":expected_etag, "role":proposal["role"], "fingerprint":proposal["fingerprint"]}
                self.store.db.execute("INSERT INTO operations VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,body=excluded.body",
                                      (op_id,proposal["id"],item["attempt"],"pending",encode(body)))
        except (ValidationError, sqlite3.IntegrityError) as exc:
            return {"application":item["application"], "state":"blocked", "error":str(exc)}
        try:
            self.calendar.delete(body["target"]["id"], body["expected_etag"])
            return self._finish_cancel(op_id, body)
        except CalendarError as exc:
            state = "uncertain" if isinstance(exc, Uncertain) else "conflict" if isinstance(exc, RemoteConflict) else "failed"
            body["error"] = str(exc)
            self.store.db.execute("UPDATE operations SET state=?,body=? WHERE id=?", (state,encode(body),op_id))
            return {"application":item["application"], "operation":op_id, "state":state, "error":str(exc)}

    def _finish_cancel(self, op_id, body):
        remote = self.calendar.get(body["target"]["id"])
        if remote and remote.get("status") != "cancelled":
            raise RemoteConflict("Cancelled event is still present; reconcile before retry")
        with self.store.transaction():
            booking = self.store.get("booking", body["target"]["booking_id"])
            booking["status"] = "cancelled"
            self.store.put("booking", booking["id"], booking)
            self.store.db.execute("DELETE FROM reservations WHERE booking_id=?", (booking["id"],))
            body["receipt"] = {"event_id":body["target"]["id"], "status":"cancelled", "verified_at":self.clock().isoformat()}
            self.store.db.execute("UPDATE operations SET state='succeeded',body=? WHERE id=?", (encode(body),op_id))
            self.store.log(self.clock().isoformat(), "approved_cancellation", op_id, body["receipt"])
        return {"application":body["item"]["application"], "state":"succeeded", "operation":op_id, "receipt":body["receipt"]}

    def _finish(self, op_id, body, remote):
        if not matches(remote, body["target"]):
            raise RemoteConflict("Calendar receipt does not match the approved target")
        collisions = []
        verification_unknown = False
        try:
            span = Interval.read(remote["interval"])
            for person in remote["people"]:
                if person == body["item"]["candidate"]:
                    continue  # Candidate availability is declared, never calendar OAuth.
                for event in self.calendar.list_events(person, span):
                    if event["id"] != remote["id"] and Interval.read(event["interval"]).overlaps(span):
                        # The organizer contains unrelated concurrent interviews;
                        # only shared candidate/panel identities are conflicts there.
                        if person != "organizer" or (set(event["people"]) & set(remote["people"])) - {"organizer"}:
                            collisions.append(event["id"])
        except CalendarError:
            verification_unknown = True
        changed = body["fingerprint"] != self.fingerprint(body["role"])
        app = self.store.get("application", body["item"]["application"])
        invalid = changed or app["state"] != "active" or app["current_attempt"] != remote["booking_id"]
        with self.store.transaction():
            booking = {**remote, "id": remote["booking_id"], "interviewer": body["item"]["interviewer"],
                       "role": body["role"], "status": "review_required" if collisions or verification_unknown or invalid else "confirmed",
                       "reason": "external_collision" if collisions else "verification_unavailable" if verification_unknown else "inputs_changed_after_write" if invalid else None,
                       "collisions": sorted(set(collisions)), "changes": (body["item"]["before"] or {}).get("changes", 0) + int(body["item"]["action"] == "move")}
            self.store.put("booking", booking["id"], booking)
            if not invalid:
                attempt = self.store.get("attempt", booking["id"])
                attempt["state"] = "scheduled"
                self.store.put("attempt", attempt["id"], attempt)
            if not invalid:
                self.store.db.execute("DELETE FROM reservations WHERE booking_id=?", (booking["id"],))
                self._reserve(booking["id"], [p for p in booking["people"] if p != "organizer"], booking["interval"])
            self.store.db.execute("UPDATE reservations SET phase='committed' WHERE booking_id=?", (booking["id"],))
            state = "succeeded" if booking["status"] == "confirmed" else "conflict"
            body["receipt"] = {"event_id": remote["id"], "etag": remote["etag"], "status": booking["status"], "verified_at": self.clock().isoformat()}
            # A verified remote receipt with a business conflict is a completed
            # write requiring review, not an unknown inflight mutation. Release
            # its operation lock so a newly approved move/cancellation can repair it.
            persisted_state = "succeeded" if state == "succeeded" else "review_required"
            self.store.db.execute("UPDATE operations SET state=?,body=? WHERE id=?", (persisted_state, encode(body), op_id))
            self.store.log(self.clock().isoformat(), "operation_" + state, op_id, body["receipt"])
        return {"application": body["item"]["application"], "operation": op_id, "state": state, "receipt": body["receipt"]}

    def reconcile(self, role_id):
        self._sync()
        self.refresh(role_id)
        receipts = []
        for row in list(self.store.db.execute("SELECT * FROM operations WHERE state IN ('pending','uncertain','conflict') ORDER BY id")):
            body = json.loads(row["body"])
            if body["role"] != role_id:
                continue
            try:
                event = self.calendar.get(body["target"]["id"])
                if body["item"]["action"] == "cancel":
                    if not event or event.get("status") == "cancelled":
                        receipts.append(self._finish_cancel(row["id"], body))
                    else:
                        self.store.db.execute("UPDATE operations SET state='failed' WHERE id=?", (row["id"],))
                        receipts.append({"operation":row["id"], "state":"failed", "reason":"cancellation_not_applied"})
                elif matches(event, body["target"]):
                    receipts.append(self._finish(row["id"], body, event))
                elif event:
                    with self.store.transaction():
                        self.store.db.execute("UPDATE operations SET state='review_required' WHERE id=?", (row["id"],))
                        booking = self.store.get("booking", body["target"]["booking_id"])
                        if booking:
                            booking.update(status="review_required", reason="remote_event_changed", observed_remote=event)
                            self.store.put("booking", booking["id"], booking)
                    receipts.append({"operation": row["id"], "state": "review_required", "reason": "remote_event_changed", "next_action": "Restore the approved event or explicitly approve a fresh move."})
                else:
                    # No event exists. The reservation can be released; only the
                    # original approved proposal may retry while still valid.
                    with self.store.transaction():
                        self._restore_old_reservations(body)
                        self.store.db.execute("UPDATE operations SET state='failed' WHERE id=?", (row["id"],))
                    receipts.append({"operation": row["id"], "state": "failed", "reason": "remote_event_absent"})
            except CalendarError as exc:
                receipts.append({"operation": row["id"], "state": "uncertain", "error": str(exc)})
        # Audit confirmed events too: manual moves must never appear clean.
        for booking in self.store.all("booking"):
            if booking["role"] != role_id or booking["status"] in {"cancelled", "completed"}:
                continue
            try:
                remote = self.calendar.get(event_id(booking["id"]))
                target = {"id": event_id(booking["id"]), "booking_id": booking["id"],
                          "interval": booking["interval"], "people": booking["people"]}
                if not matches(remote, target) or remote["etag"] != booking["etag"]:
                    booking["status"], booking["reason"] = "review_required", "remote_event_changed"
                    self.store.put("booking", booking["id"], booking)
                    receipts.append({"booking": booking["id"], "state": "review_required", "reason": booking["reason"]})
            except CalendarError as exc:
                booking["status"], booking["reason"] = "review_required", "calendar_access_unavailable"
                self.store.put("booking", booking["id"], booking)
                receipts.append({"booking": booking["id"], "state": "uncertain", "error": str(exc)})
        return {"role": role_id, "receipts": receipts}

    def status(self, role_id):
        self.role(role_id)
        snapshot = self.store.get("snapshot", role_id + ":organizer")
        feasibility = plan(self._input(role_id)).blocked if snapshot else {}
        groups = {k: [] for k in ("ready_to_schedule", "scheduled", "awaiting_feedback", "on_hold", "blocked", "closed", "interviews_complete")}
        for app in self.store.all("application"):
            if app["role"] != role_id:
                continue
            attempt = self.store.get("attempt", app["current_attempt"])
            booking = self.store.get("booking", attempt["id"])
            if app["state"] == "hold":
                group = "on_hold"
            elif app["state"] == "interviews_complete":
                group = "interviews_complete"
            elif app["state"] in {"rejected", "withdrawn"}:
                group = "closed"
            elif app["id"] in feasibility or booking and booking["status"] == "review_required":
                group = "blocked"
            elif attempt["state"] == "awaiting_feedback":
                group = "awaiting_feedback"
            elif attempt["state"] == "scheduled":
                group = "scheduled"
            else:
                group = "ready_to_schedule"
            groups[group].append({"application": app["id"], "candidate": app["candidate"], "round": attempt["round"],
                                  "candidate_name": (self.store.get("candidate", app["candidate"]) or {}).get("name", app["candidate"]),
                                  "state": attempt["state"], "booking": booking, "blocker": feasibility.get(app["id"]),
                                  "next_action": "Hiring team must enter feedback." if group == "awaiting_feedback" else
                                  "Hiring team must explicitly resume or close." if group == "on_hold" else
                                  feasibility[app["id"]]["next_action"] if app["id"] in feasibility else
                                  "Recruiter must review the booking." if group == "blocked" else None})
        return {"role": role_id, "counts": {k: len(v) for k, v in groups.items()}, "applications": groups,
                "last_decision_sync": self.store.get("meta", "decision_sync"),
                "availability_checks": {s["id"]: s["checked_at"] for s in self.store.all("snapshot")},
                "planning_horizon": self.role(role_id)["horizon"]}
