from __future__ import annotations

import hashlib
import json

from .domain.models import instant
from .store import encode


class ValidationError(ValueError):
    pass


class Workflow:
    OUTCOMES = {"advance", "hold", "reject", "withdraw", "resume"}

    def __init__(self, store, clock):
        self.store, self.clock = store, clock

    def sync(self, rows):
        if not isinstance(rows, list):
            raise ValidationError("Decision input must be a list of rows")
        result = {"accepted": [], "replayed": [], "errors": []}
        def ordering(item):
            number, row = item
            try:
                timestamp = instant(row.get("timestamp", "")).timestamp()
            except (ValueError, TypeError, AttributeError):
                timestamp = float("inf")
            return timestamp, str(row.get("id", "")), number
        valid_rows = []
        for number,row in enumerate(rows, start=2):
            if not isinstance(row, dict):
                result["errors"].append({"row":number, "decision_id":None, "error":"Decision row must be an object"})
            elif row.get("corrects") and not isinstance(row["corrects"], str):
                result["errors"].append({"row":number, "decision_id":row.get("id"), "error":"Correction ID must be a string"})
            else:
                valid_rows.append((number,row))
        pending = sorted(valid_rows, key=ordering)
        while pending:
            deferred = []
            ids = {str(row.get("id")) for _, row in pending}
            for number, row in pending:
                dependency = row.get("corrects")
                if dependency in ids and not self.store.db.execute("SELECT 1 FROM decisions WHERE id=?", (dependency,)).fetchone():
                    deferred.append((number,row))
                    continue
                try:
                    state = self.decision(row)
                    result[state].append(row["id"])
                except (ValidationError, ValueError, KeyError, TypeError) as exc:
                    result["errors"].append({"row": number, "decision_id": row.get("id"), "error": str(exc)})
            if len(deferred) == len(pending):
                result["errors"].extend({"row":number, "decision_id":row.get("id"), "error":"Unresolved correction dependency"} for number,row in deferred)
                break
            pending = deferred
        self.store.put("meta", "decision_sync", {"at": self.clock().isoformat(), **result})
        return result

    def decision(self, row):
        fields = ("id", "application", "attempt", "outcome", "timestamp")
        if not all(isinstance(row.get(k), str) and row[k].strip() for k in fields):
            raise ValidationError("Decision requires nonempty id, application, attempt, outcome and timestamp")
        payload = {k: row[k] for k in fields}
        if row.get("corrects"):
            payload["corrects"] = row["corrects"]
        if payload["outcome"] not in self.OUTCOMES:
            raise ValidationError("Unknown human outcome")
        timestamp = instant(payload["timestamp"])
        if timestamp > self.clock():
            raise ValidationError("Decision timestamp is in the future")
        with self.store.transaction():
            previous = self.store.db.execute("SELECT body FROM decisions WHERE id=?", (row["id"],)).fetchone()
            if previous:
                if json.loads(previous["body"]) != payload:
                    raise ValidationError("Decision ID reused with different content; review required")
                return "replayed"
            app = self.store.get("application", row["application"])
            attempt = self.store.get("attempt", row["attempt"])
            if not app or not attempt or attempt["application"] != app["id"]:
                raise ValidationError("Decision application and attempt do not match")
            if timestamp < instant(attempt["opened_at"]):
                raise ValidationError("Decision predates the attempt")
            outcome = row["outcome"]
            correction = payload.get("corrects")
            if correction:
                corrected = self.store.db.execute("SELECT body FROM decisions WHERE id=?", (correction,)).fetchone()
                if not corrected or attempt.get("decision_id") != correction:
                    raise ValidationError("Correction must reference the latest decision on this attempt")
                if timestamp < instant(json.loads(corrected["body"])["timestamp"]):
                    raise ValidationError("Correction predates the corrected decision")
                # Never silently rewrite a dependent interview that has already happened.
                for child in self.store.all("attempt"):
                    if child.get("parent") == attempt["id"] and child["state"] in {"awaiting_feedback", "complete"}:
                        raise ValidationError("A dependent interview already took place; manual review required")
                for child in self.store.all("attempt"):
                    if child.get("parent") == attempt["id"]:
                        child["state"] = "invalidated"
                        self.store.put("attempt", child["id"], child)
                        self._flag_booking(child["id"], "decision_reversal")
            elif outcome not in {"resume", "withdraw"} and attempt.get("decision_id"):
                last = self.store.db.execute("SELECT body FROM decisions WHERE id=?", (attempt["decision_id"],)).fetchone()
                if not last or json.loads(last["body"])["outcome"] != "resume":
                    raise ValidationError("Append a correction referencing the previous decision")
            if app["state"] in {"rejected", "withdrawn", "interviews_complete"} and not correction:
                raise ValidationError("Application is closed")
            if outcome in {"advance", "hold", "reject"} and not attempt.get("attended"):
                raise ValidationError("Record that the interview took place before entering feedback")
            if outcome == "resume" and app["state"] != "hold":
                raise ValidationError("Only a held application can be resumed")
            if not correction and app["current_attempt"] != attempt["id"]:
                raise ValidationError("Decision must target the current attempt")
            app["epoch"] = app.get("epoch", 0) + 1
            app["current_attempt"] = attempt["id"]
            attempt["decision_id"] = row["id"]
            if outcome == "advance":
                attempt["state"] = "complete"
                role = self.store.get("role", app["role"])
                order = role.get("round_order", list(role["rounds"]))
                position = order.index(attempt["round"])
                if position + 1 == len(order):
                    app["state"] = "interviews_complete"
                else:
                    app["state"] = "active"
                    # A correction opens a distinct generation, replay of the same ID cannot.
                    child_id = "attempt-" + hashlib.sha256((attempt["id"] + row["id"]).encode()).hexdigest()[:16]
                    child = {"id": child_id, "application": app["id"], "round": order[position + 1],
                             "state": "ready", "opened_at": row["timestamp"], "parent": attempt["id"], "attended": False}
                    self.store.put("attempt", child_id, child)
                    app["current_attempt"] = child_id
            elif outcome in {"reject", "withdraw"}:
                app["state"] = "rejected" if outcome == "reject" else "withdrawn"
                attempt["state"] = "closed"
                self._flag_booking(attempt["id"], "application_closed")
            elif outcome == "hold":
                app["state"] = "hold"
                attempt["state"] = "hold"
            else:
                app["state"] = "active"
                attempt["state"] = "awaiting_feedback" if attempt.get("attended") else "ready"
            self.store.put("application", app["id"], app)
            self.store.put("attempt", attempt["id"], attempt)
            self.store.db.execute("INSERT INTO decisions VALUES(?,?)", (row["id"], encode(payload)))
            self.store.log(self.clock().isoformat(), "human_decision", app["id"], {"id": row["id"], "outcome": outcome})
        return "accepted"

    def _flag_booking(self, attempt_id, reason):
        booking = self.store.get("booking", attempt_id)
        if booking and booking["status"] != "cancelled":
            booking["status"] = "review_required"
            booking["reason"] = reason
            self.store.put("booking", attempt_id, booking)

    def attendance(self, application, outcome):
        if outcome not in {"attended", "no_show", "cancelled"}:
            raise ValidationError("Attendance must be attended, no_show or cancelled")
        with self.store.transaction():
            app = self.store.get("application", application)
            if not app or app["state"] != "active":
                raise ValidationError("Application must be active")
            attempt = self.store.get("attempt", app["current_attempt"])
            booking = self.store.get("booking", attempt["id"])
            if attempt["state"] != "scheduled" or not booking or booking["status"] != "confirmed":
                raise ValidationError("Attendance requires a confirmed scheduled interview")
            if outcome in {"attended", "no_show"} and self.clock() < instant(booking["interval"][1]):
                raise ValidationError("Interview has not ended")
            attempt["attended"] = outcome == "attended"
            attempt["state"] = "awaiting_feedback" if outcome == "attended" else "reschedule_review"
            app["epoch"] = app.get("epoch", 0) + 1
            booking["status"] = "completed" if outcome == "attended" else "review_required"
            booking["reason"] = outcome
            self.store.put("attempt", attempt["id"], attempt)
            self.store.put("application", application, app)
            self.store.put("booking", attempt["id"], booking)
            if outcome == "attended":
                self.store.db.execute("DELETE FROM reservations WHERE booking_id=?", (attempt["id"],))
            # A cancellation/no-show retains the remote event and reservations until
            # an explicitly approved move; no unapproved remote deletion occurs.
            self.store.log(self.clock().isoformat(), "attendance", application, {"outcome": outcome})
