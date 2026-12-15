from .domain import Interval
from .workflow import ValidationError
from zoneinfo import ZoneInfo


def load_fixture(store, fixture):
    """Validate references and temporal inputs before importing one role atomically."""
    kinds = ("role", "panel", "candidate", "application", "attempt")
    if any(store.all(k) for k in kinds):
        raise ValidationError("Initial import requires an empty database")
    indexed = {}
    for kind in kinds:
        values = fixture.get(kind)
        if not isinstance(values, list):
            raise ValidationError("Fixture requires a list for " + kind)
        indexed[kind] = {v["id"]: v for v in values}
        if len(indexed[kind]) != len(values):
            raise ValidationError("Duplicate " + kind + " IDs")
    if len(indexed["role"]) != 1:
        raise ValidationError("v1 imports one active role")
    for role in indexed["role"].values():
        horizon = Interval.read(role["horizon"])
        if (horizon.end - horizon.start).days > 7:
            raise ValidationError("v1 planning horizon is at most five working days")
        hours = [Interval.read(w) for w in role["hours"]]
        zone = ZoneInfo(role.get("timezone", "Asia/Kolkata"))
        dates = {h.start.astimezone(zone).date() for h in hours}
        if len(dates) > 5 or any(h.start.astimezone(zone).weekday() > 4 or not horizon.contains(h) for h in hours):
            raise ValidationError("Employer hours must be within five weekdays in the horizon")
        order = role.get("round_order", list(role["rounds"]))
        if len(order) != len(set(order)) or set(order) != set(role["rounds"]) or not order:
            raise ValidationError("round_order must list every round exactly once")
        role["round_order"] = order
        if not isinstance(role["config_version"], int) or role["config_version"] < 1:
            raise ValidationError("Role needs a positive config_version")
        for definition in role["rounds"].values():
            duration = definition["duration_minutes"]
            if not isinstance(duration, int) or duration <= 0 or duration % 15:
                raise ValidationError("Round duration must be a positive multiple of 15 minutes")
            if any(p not in indexed["panel"] for p in definition["interviewers"]):
                raise ValidationError("Unknown eligible interviewer")
    for kind in ("candidate", "panel"):
        for person in indexed[kind].values():
            if person.get("windows") is not None:
                for window in person["windows"]:
                    Interval.read(window)
    if set(indexed["candidate"]) & (set(indexed["panel"]) | {"organizer"}):
        raise ValidationError("Candidate and interviewer resource IDs must be distinct")
    for app in indexed["application"].values():
        if app["role"] not in indexed["role"] or app["candidate"] not in indexed["candidate"]:
            raise ValidationError("Unknown application role or candidate")
        attempt = indexed["attempt"].get(app["current_attempt"])
        if not attempt or attempt["application"] != app["id"]:
            raise ValidationError("Current attempt does not belong to the application")
        if app["state"] not in {"active", "hold", "rejected", "withdrawn", "interviews_complete"}:
            raise ValidationError("Unknown application state")
    for attempt in indexed["attempt"].values():
        app = indexed["application"].get(attempt["application"])
        if not app or attempt["round"] not in indexed["role"][app["role"]]["rounds"]:
            raise ValidationError("Unknown attempt application or round")
        from .domain import instant
        instant(attempt["opened_at"])
    with store.transaction():
        for kind in kinds:
            for row in indexed[kind].values():
                store.put(kind, row["id"], row)
        store.put("meta", "mode", {"demo": False})
    return {"imported": {k: len(v) for k, v in indexed.items()}}
