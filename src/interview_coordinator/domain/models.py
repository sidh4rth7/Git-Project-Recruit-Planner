from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
DISPLAY_ZONE = ZoneInfo("Asia/Kolkata")
GRID = timedelta(minutes=15)


def instant(value: str | datetime) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("An explicit timezone offset is required")
    return dt.astimezone(UTC)


@dataclass(frozen=True, order=True)
class Interval:
    start: datetime
    end: datetime

    def __post_init__(self):
        object.__setattr__(self, "start", instant(self.start))
        object.__setattr__(self, "end", instant(self.end))
        if self.end <= self.start:
            raise ValueError("Interval end must be after its start")

    @classmethod
    def read(cls, value):
        return cls(instant(value[0]), instant(value[1]))

    def contains(self, other: Interval) -> bool:
        return self.start <= other.start and other.end <= self.end

    def overlaps(self, other: Interval) -> bool:
        return self.start < other.end and other.start < self.end

    def cells(self):
        cell = int(self.start.timestamp()) // 900
        while cell * 900 < self.end.timestamp():
            yield cell
            cell += 1

    def json(self):
        return [self.start.isoformat(), self.end.isoformat()]


@dataclass(frozen=True)
class Choice:
    interviewer: str
    interval: Interval

    def json(self):
        return {"interviewer": self.interviewer, "interval": self.interval.json()}

    @classmethod
    def read(cls, value):
        return cls(value["interviewer"], Interval.read(value["interval"]))


@dataclass
class Applicant:
    id: str
    candidate: str
    attempt: str
    round_id: str
    waiting_since: datetime
    windows: list[Interval] | None
    existing: Choice | None = None


@dataclass
class PlanningInput:
    role: str
    applicants: list[Applicant]
    rounds: dict
    hours: list[Interval]
    horizon: Interval
    now: datetime
    panels: dict[str, list[Interval] | None]
    busy: dict[str, list[Interval]] = field(default_factory=dict)
    calendar_checked_at: dict[str, str | None] = field(default_factory=dict)


@dataclass
class Plan:
    assignments: dict[str, Choice]
    blocked: dict[str, dict]
    optimal: bool
    nodes: int
    eligible: int

    def json(self):
        return {"assignments": {k: v.json() for k, v in sorted(self.assignments.items())},
                "blocked": self.blocked, "optimal": self.optimal, "nodes": self.nodes,
                "eligible": self.eligible, "scheduled": len(self.assignments)}
