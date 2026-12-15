"""Small bounded search. All constraints are enforced outside the language model."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import timedelta
from math import ceil

from .models import Applicant, Choice, GRID, Interval, Plan, PlanningInput


def options(data: PlanningInput, applicant: Applicant):
    reasons = Counter()
    if applicant.windows is None:
        return [], {"candidate_availability_unknown": 1}
    definition = data.rounds[applicant.round_id]
    duration = timedelta(minutes=definition["duration_minutes"])
    qualified = definition["interviewers"]
    if not qualified:
        return [], {"no_qualified_interviewer": 1}
    available = []
    # UTC-based grid remains unambiguous across DST changes.
    start = data.horizon.start.fromtimestamp(
        ceil(max(data.horizon.start, data.now).timestamp() / 900) * 900,
        tz=data.horizon.start.tzinfo)
    while start + duration <= data.horizon.end:
        span = Interval(start, start + duration)
        if not any(w.contains(span) for w in applicant.windows):
            reasons["candidate_window_too_short_or_outside_horizon"] += 1
        elif not any(h.contains(span) for h in data.hours):
            reasons["outside_employer_hours"] += 1
        elif any(span.overlaps(b) for b in data.busy.get(applicant.candidate, [])):
            reasons["candidate_conflict"] += 1
        else:
            for panel in sorted(qualified):
                windows = data.panels.get(panel)
                if windows is None:
                    reasons["interviewer_availability_unknown"] += 1
                elif not any(w.contains(span) for w in windows):
                    reasons["interviewer_unavailable"] += 1
                elif any(span.overlaps(b) for b in data.busy.get(panel, [])):
                    reasons["interviewer_conflict"] += 1
                else:
                    available.append(Choice(panel, span))
        start += GRID
    return available, dict(reasons)


def conflict(a: Applicant, x: Choice, b: Applicant, y: Choice):
    return (a.candidate == b.candidate or x.interviewer == y.interviewer) and x.interval.overlaps(y.interval)


def first_fit(data: PlanningInput) -> Plan:
    assigned = {}
    chosen = []
    blocked = {}
    for app in sorted(data.applicants, key=lambda a: (a.waiting_since, a.id)):
        choices, reasons = options(data, app)
        fit = next((c for c in choices if not any(conflict(app, c, a, x) for a, x in chosen)), None)
        if fit:
            assigned[app.id] = fit
            chosen.append((app, fit))
        else:
            blocked[app.id] = {"reason": "capacity_conflict" if choices else "no_feasible_interval", "failed_conditions": reasons}
    return Plan(assigned, blocked, False, 0, len(data.applicants))


def objective(data: PlanningInput, assignment: dict[str, Choice]):
    ordered = sorted(data.applicants, key=lambda a: (a.waiting_since, a.id))
    moved = sum(a.existing is not None and (a.id not in assignment or assignment[a.id].interval != a.existing.interval) for a in ordered)
    swapped = sum(a.existing is not None and a.id in assignment and assignment[a.id].interviewer != a.existing.interviewer for a in ordered)
    priority = tuple(0 if a.id in assignment else 1 for a in ordered)
    stable = tuple((assignment[a.id].interval.start.isoformat(), assignment[a.id].interviewer) if a.id in assignment else ("~", "~") for a in ordered)
    return (-len(assignment), moved, swapped, priority, stable)


def recovery_options(data, app, incumbent):
    """Validate single-constraint counterfactuals while holding other times fixed.

    These are requests for human authorization, never hidden policy relaxations.
    Zero changes cannot help an unassigned applicant after an optimal search;
    one validated change therefore establishes a small recovery for that fixture.
    """
    by_id = {a.id: a for a in data.applicants}
    definition = data.rounds[app.round_id]
    alternatives = []
    for person, windows in sorted(data.panels.items()):
        if windows is None:
            continue
        if person in definition["interviewers"]:
            # Ask for one extra available interval; do not assume busy events vanish.
            modified = replace(data, panels={**data.panels, person: data.hours})
            kind = "restore_interviewer_interval"
        else:
            rounds = {**data.rounds, app.round_id: {**definition, "interviewers": [person]}}
            modified = replace(data, rounds=rounds)
            kind = "confirm_interviewer_qualification"
        candidates = options(modified, app)[0]
        for choice in candidates:
            if choice.interviewer != person:
                continue
            if kind == "restore_interviewer_interval" and any(w.contains(choice.interval) for w in windows):
                continue
            if any(conflict(app, choice, by_id[other], current) for other, current in incumbent.items()):
                continue
            alternatives.append({"change": kind, "interviewer": person, "interval": choice.interval.json(),
                                 "requires_recruiter_authorization": True, "changes_required": 1,
                                 "validated_additional_interviews": 1, "other_bookings_unchanged": True,
                                 "preserves_candidate_time": bool(app.existing and choice.interval == app.existing.interval)})
    alternatives.sort(key=lambda r: (not r["preserves_candidate_time"],
                                     r["change"] != "restore_interviewer_interval", r["interval"][0], r["interviewer"]))
    return alternatives[:3]


def plan(data: PlanningInput, max_nodes: int = 100_000) -> Plan:
    if max_nodes < 1:
        raise ValueError("Search budget must be positive")
    candidates = {a.id: options(data, a) for a in data.applicants}
    order = sorted(data.applicants, key=lambda a: (len(candidates[a.id][0]), a.waiting_since, a.id))
    incumbent = first_fit(data).assignments
    best = objective(data, incumbent)
    nodes = 0
    exhausted = False
    selected = []
    current = {}

    def visit(index):
        nonlocal nodes, exhausted, incumbent, best
        if nodes >= max_nodes:
            exhausted = True
            return
        nodes += 1
        if len(current) + len(order) - index < len(incumbent):
            return
        if index == len(order):
            score = objective(data, current)
            if score < best:
                incumbent, best = current.copy(), score
            return
        app = order[index]
        choices = sorted(candidates[app.id][0], key=lambda c: (
            app.existing is not None and c.interval != app.existing.interval,
            app.existing is not None and c.interviewer != app.existing.interviewer,
            c.interval.start, c.interviewer))
        for choice in choices:
            if not any(conflict(app, choice, a, c) for a, c in selected):
                current[app.id] = choice
                selected.append((app, choice))
                visit(index + 1)
                selected.pop()
                del current[app.id]
        visit(index + 1)

    visit(0)
    blocked = {}
    by_id = {a.id: a for a in data.applicants}
    for app in data.applicants:
        if app.id in incumbent:
            continue
        choices, failed = candidates[app.id]
        collisions = sorted({other for c in choices for other, x in incumbent.items() if conflict(app, c, by_id[other], x)})
        if "candidate_availability_unknown" in failed:
            reason, action = "candidate_availability_unknown", "Request explicit candidate windows and timezone."
        elif "no_qualified_interviewer" in failed:
            reason, action = "no_qualified_interviewer", "Ask the recruiter to confirm a qualified interviewer."
        elif "interviewer_availability_unknown" in failed:
            reason, action = "interviewer_availability_unknown", "Restore calendar access and refresh availability."
        elif choices:
            reason, action = "capacity_conflict", "Request one additional qualified interviewer interval or a new candidate window; preview again."
        else:
            reason, action = "no_feasible_interval", "Request an overlapping candidate and qualified interviewer window before the deadline."
        blocked[app.id] = {"round": app.round_id, "reason": reason, "failed_conditions": failed,
                           "competing_applications": collisions, "next_action": action,
                           "waiting_since": app.waiting_since.isoformat(),
                           "waiting_days": max(0, (data.now - app.waiting_since).days),
                           "last_availability_check": data.calendar_checked_at,
                           "recovery_options": recovery_options(data, app, incumbent)}
    return Plan(incumbent, blocked, not exhausted, nodes, len(data.applicants))
