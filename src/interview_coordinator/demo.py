from datetime import datetime, timezone
from importlib.resources import files
import json

from .domain import Interval, first_fit
from .integrations.calendar import FakeCalendar
from .service import Coordinator
from .store import Store
from .store import encode
from .workflow import ValidationError

DEMO_NOW = datetime(2026, 12, 14, 3, 30, tzinfo=timezone.utc)


def seed(store):
    if store.all("role"):
        raise ValidationError("Database is not empty; use a separate demo database")
    fixture = json.loads(files("interview_coordinator").joinpath("fixtures/friday.json").read_text())
    with store.transaction():
        for kind in ("role", "panel", "candidate", "application", "attempt"):
            for row in fixture[kind]:
                store.put(kind, row["id"], row)
        for letter, outcome in [("A","advance"),("B","advance"),("C","advance"),("D","hold"),("F","reject")]:
            row = {"id":"seed-"+letter, "application":letter, "attempt":letter+"-r1",
                   "outcome":outcome, "timestamp":"2026-12-11T09:00:00+05:30"}
            store.db.execute("INSERT INTO decisions VALUES(?,?)", (row["id"],encode(row)))
        store.put("meta", "mode", {"demo": True, "clock": DEMO_NOW.isoformat()})
        store.log(DEMO_NOW.isoformat(), "seed_fixture", "ai-engineer", {"fictional":True})
    return fixture


def disrupt(store):
    panel = store.get("panel", "dev")
    panel["windows"] = [w for w in panel["windows"] if "11:00" not in w[0]]
    store.put("panel", "dev", panel)


def run_demo():
    store = Store(":memory:")
    seed(store)
    calendar = FakeCalendar(store)
    coordinator = Coordinator(store, calendar, lambda: DEMO_NOW)
    coordinator.refresh("ai-engineer")
    baseline = first_fit(coordinator._input("ai-engineer")).json()
    preview = coordinator.preview("ai-engineer")
    coordinator.approve(preview["id"], preview["version"], "recruiter")
    applied = coordinator.apply(preview["id"], preview["version"])
    disrupt(store)
    recovery = coordinator.preview("ai-engineer")
    result = {"mode": "offline simulation; frozen clock", "baseline": baseline,
              "planner": preview, "apply": applied, "recovery": recovery,
              "checks": {"baseline_books_two": baseline["scheduled"] == 2,
                         "planner_books_three": preview["scheduled"] == 3,
                         "batch_succeeded": applied["complete"],
                         "recovery_blocks_only_A": set(recovery["blocked"]) == {"A"},
                         "recovery_keeps_B_C": {r["application"] for r in recovery["rows"] if r["action"] == "keep"} == {"B", "C"}}}
    store.close()
    return result
