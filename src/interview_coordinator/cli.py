from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .demo import DEMO_NOW, disrupt, run_demo, seed
from .domain import instant
from .integrations.calendar import FakeCalendar
from .service import Coordinator
from .store import Store
from .workflow import ValidationError


def connect(path, config=None, now=None):
    store = Store(path)
    mode = store.get("meta", "mode", {})
    if config:
        from .integrations.google_workspace import workspace
        calendar, sync_source, recruiter = workspace(config)
        # Live mode always uses real time; never carry the synthetic clock to Google.
        service = Coordinator(store, calendar, recruiter=recruiter, sync_source=sync_source)
        service._sync()
    else:
        service = Coordinator(store, FakeCalendar(store))
        if now:
            fixed = instant(now)
            service.clock = lambda: fixed
        elif mode.get("demo"):
            service.clock = lambda: DEMO_NOW
        service.workflow.clock = service.clock
    return service


def parser():
    root = argparse.ArgumentParser(description="Interview coordinator: deterministic planning and recruiter-approved writes")
    root.add_argument("--db", default="coordinator.db")
    root.add_argument("--config", help="Explicit allowlisted Google Workspace configuration")
    root.add_argument("--now", help="Offline fake clock, ISO 8601 with offset")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Run the complete isolated fixture and recovery, without credentials")
    commands.add_parser("seed", help="Seed a fresh offline demo database")
    load = commands.add_parser("init", help="Load validated structured fixture into a new database")
    load.add_argument("file")
    configure = commands.add_parser("configure", help="Recruiter-authorized constraint update from a validated fixture")
    configure.add_argument("file")
    configure.add_argument("--expected-version", type=int, required=True)
    configure.add_argument("--actor", required=True)
    for name in ("status", "preview", "refresh", "reconcile"):
        sub = commands.add_parser(name)
        sub.add_argument("--role", default="ai-engineer")
        if name == "preview":
            sub.add_argument("--max-nodes", type=int, default=100_000)
    sub = commands.add_parser("approve")
    sub.add_argument("proposal")
    sub.add_argument("--version", type=int, required=True)
    sub.add_argument("--actor", required=True)
    sub = commands.add_parser("apply")
    sub.add_argument("proposal")
    sub.add_argument("--version", type=int, required=True)
    sub = commands.add_parser("sync")
    sub.add_argument("file", nargs="?", help="Offline JSON decision array; omit for configured Sheets")
    sub = commands.add_parser("attendance")
    sub.add_argument("application")
    sub.add_argument("outcome", choices=["attended", "no_show", "cancelled"])
    commands.add_parser("disrupt", help="Remove Dev's Friday 11:00 window in the offline fixture")
    sub = commands.add_parser("serve", help="Open a local recruiter workbench")
    sub.add_argument("--port", type=int, default=8765)
    sub = commands.add_parser("agent")
    sub.add_argument("prompt")
    sub.add_argument("--mode", choices=["scripted", "local"], default="scripted")
    sub.add_argument("--model", default="qwen3:8b")
    commands.add_parser("mcp", help="Serve only status, preview and blocker tools over stdio")
    sub = commands.add_parser("oauth", help="Obtain user OAuth consent for a dedicated Workspace demo")
    sub.add_argument("client_secrets")
    sub.add_argument("token")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    coordinator = None
    try:
        if args.command == "demo":
            result = run_demo()
        elif args.command == "oauth":
            from .integrations.google_workspace import login
            result = login(args.client_secrets, args.token)
        elif args.command == "serve":
            from .webapp import serve
            serve(args.db, args.config, args.port, args.now)
            return
        else:
            coordinator = connect(args.db, args.config, args.now)
            if args.command == "seed":
                if args.config:
                    raise ValidationError("Seed only offline; use init for live dated input")
                seed(coordinator.store)
                result = {"seeded": True, "database": args.db, "clock": DEMO_NOW.isoformat()}
            elif args.command == "init":
                from .validation import load_fixture
                result = load_fixture(coordinator.store, json.loads(Path(args.file).read_text()))
            elif args.command == "configure":
                result = coordinator.configure(json.loads(Path(args.file).read_text()), args.expected_version, args.actor)
            elif args.command == "status":
                result = coordinator.status(args.role)
            elif args.command == "preview":
                result = coordinator.preview(args.role, args.max_nodes)
            elif args.command == "refresh":
                result = {"errors": coordinator.refresh(args.role)}
            elif args.command == "approve":
                result = coordinator.approve(args.proposal, args.version, args.actor)
            elif args.command == "apply":
                result = coordinator.apply(args.proposal, args.version)
            elif args.command == "reconcile":
                result = coordinator.reconcile(args.role)
            elif args.command == "sync":
                if args.file:
                    rows = json.loads(Path(args.file).read_text())
                elif coordinator.sync_source:
                    rows = coordinator.sync_source()
                else:
                    raise ValidationError("Supply a decision JSON file or a Workspace configuration")
                result = coordinator.workflow.sync(rows)
            elif args.command == "attendance":
                coordinator.workflow.attendance(args.application, args.outcome)
                result = coordinator.status(coordinator.store.get("application", args.application)["role"])
            elif args.command == "disrupt":
                if args.config or not coordinator.store.get("meta", "mode", {}).get("demo"):
                    raise ValidationError("Disruption command is restricted to offline demo databases")
                disrupt(coordinator.store)
                result = {"disruption": "Dev is no longer available at Friday 11:00"}
            elif args.command == "agent":
                from .agent import answer
                result = answer(coordinator, args.prompt, args.mode, args.model)
            elif args.command == "mcp":
                from .agent import serve_mcp
                serve_mcp(coordinator)
                return
            else:
                raise ValidationError("Unsupported command")
        print(json.dumps(result, indent=2))
        if args.command == "demo" and not all(result["checks"].values()):
            raise SystemExit(1)
    except (ValidationError, ValueError, OSError, RuntimeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        raise SystemExit(2)
    finally:
        if coordinator:
            coordinator.store.close()
