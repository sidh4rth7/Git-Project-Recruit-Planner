# Git Project Recruit Planner

Interview coordination with a deterministic scheduling engine, human-controlled round progression, versioned approval, and booking recovery. This repository includes the original Python prototype and the hosted React/Cloudflare adaptation.

| Implementation | Location | Status |
|---|---|---|
| Python CLI and local workbench | Repository root | 60 offline tests; optional Google Workspace, ADK/Ollama and MCP adapters |
| Hosted React workbench | [`web/`](web/) | 33 domain tests; private ChatGPT sign-in; persistent D1 storage; simulated calendar events |

The [hosted workbench](https://sid-recruit-workbench.bluishdog64.chatgpt.site) is owner-private. Publishing this source does not make the deployed site public. Its Google Calendar, Ollama and MCP integrations are not connected.

## Quick start

Python 3.11+:

```sh
python run.py demo
python run_tests.py
python run.py --db demo.db seed
python run.py --db demo.db serve
```

Open `http://127.0.0.1:8765`. For the hosted implementation, see [`web/README.md`](web/README.md). Source export excludes credentials, user database contents and the original Site's deployment identity. Configure your own deployment resources before publishing a copy.

## Worked scheduling result

The fictional fixture has six applicants and three panelists. First-fit schedules two of three eligible interviews. The planner schedules **B at 10:00, A at 11:00, C at 14:00 IST**. Removing Dev's 11:00 interval keeps B and C in place and explains A's blocker, with checked recovery alternatives.

Hiring outcomes and approvals remain human actions. A language model has no direct approval or calendar-write tool.

## Full Python documentation

A local recruiter workbench that answers: **Who can we interview by Friday, who is blocked, and which small change helps?**

The scheduling engine, workflow, approval checks and recovery run without a model or Google credentials. SQLite owns accepted human decisions and booking operations. An optional single Google ADK agent translates recruiter language into narrow tools. It cannot approve plans or write calendar events.

## Run in two minutes

Use Python 3.11 or newer. The offline application and tests require no third-party packages on Linux/macOS.

```sh
python run.py demo
python run_tests.py
python run.py --db demo.db seed
python run.py --db demo.db serve
```

Open **http://127.0.0.1:8765**. Build a plan, inspect the rows, approve the displayed version, then apply it. After booking, use **Simulate lost availability** and build another plan. The demo clock is deliberately frozen at **14 December 2026, 09:00 IST**; interviews are Friday 18 December. It remains reproducible after those dates pass.

On Windows, `python` may be `py`; install the project with `py -m pip install -e .` if your Python installation has no IANA timezone database. All commands accept `--db PATH` before the subcommand. A fresh seed requires an empty database.

## What is implemented

| Capability | Behavior |
|---|---|
| Scheduling | 15-minute grid, declared candidate windows, employer hours, qualified interviewers, uninterrupted duration, deadlines and shared-person conflicts |
| Optimization | Maximize coverage; preserve booked candidate times; minimize panel changes; prefer longer-waiting applications and stable IDs |
| Honest search limits | A bounded search returns its best feasible plan and marks optimality unknown if the node budget is exhausted |
| Recovery | Explain failed conditions and test single-constraint alternatives while holding the other bookings fixed |
| Round workflow | Attendance separate from feedback; human advance/hold/resume/reject/withdraw; append-only corrections and replay handling |
| Approval | Exact proposal ID, version, recruiter identity, pinned configuration, input fingerprint and 15-minute expiry |
| Calendar operations | Reserve both people transactionally; persist intent before the API call; use stable event IDs, conditional updates and read-back verification |
| Failure recovery | Partial batches, timeout-after-create, restart reconciliation, external edits, post-write collisions and separately approved cancellations |
| Workbench | Pipeline, counts, previews, approval, apply, receipts, decisions, attendance and the disruption exercise |
| Integrations | Optional allowlisted Google Sheets/Calendar adapters, Google ADK with Ollama, and a four-tool MCP server |

The fixture contains six applications and three panelists. A, B and C are eligible for system design; D is held, E awaits feedback, F is rejected. First-fit schedules only two. The planner schedules **B 10:00, A 11:00, C 14:00 IST**. Removing Dev’s 11:00 window preserves B/C and blocks A. It checks the alternatives of restoring Dev’s interval or confirming Maya/Raj for system design.

## CLI workflow

```sh
python run.py --db demo.db status --role ai-engineer
python run.py --db demo.db preview --role ai-engineer
```

Copy the actual proposal ID and version from the preview:

```sh
python run.py --db demo.db approve PLAN_ID --version VERSION --actor recruiter
python run.py --db demo.db apply PLAN_ID --version VERSION
python run.py --db demo.db reconcile --role ai-engineer
python run.py --db demo.db disrupt
python run.py --db demo.db preview --role ai-engineer
```

Apply again to replay successful receipts and retry definitive failures. Pending/uncertain operations must be reconciled first. If inputs changed or the proposal expired, create and approve a fresh version. A blocked row never silently cancels a previous event.

Record human decisions from JSON, matching the Sheets header schema:

```sh
python run.py --db demo.db sync src/interview_coordinator/fixtures/decisions.example.json
```

Each row requires `id`, `application`, `attempt`, `outcome`, and a timezone-aware `timestamp`; optional `corrects` references the latest decision ID. Sorting rows does not change identity. Corrections cannot silently reverse an interview that already has a completed dependent round. No-show/cancellation keeps the same round and requires rescheduling. A rejection or withdrawal of a booked application produces a **separately approved cancellation** in its next preview.

```sh
python run.py --db demo.db --now 2026-12-18T12:00:00+05:30 attendance A attended
```

Attendance after the interview sets `awaiting_feedback`. Human `advance` on the last round sets `interviews_complete`; it never makes a final hiring decision. Passing time alone changes nothing.

## Configure another scenario

Copy `src/interview_coordinator/fixtures/friday.json`, change fictional identities, dates, windows and round definitions, then import into an empty database:

```sh
python run.py --db custom.db init my-fixture.json
```

Each role has an explicit `round_order` and `config_version`. Intervals require offsets. Durations are positive multiples of 15 minutes. `windows: null` is unknown availability; `[]` means explicitly no available intervals. Employer hours cover at most five weekdays. Candidate IDs and interviewer IDs must be distinct resources.

The recruiter can authorize a deadline extension, updated windows or another panel qualification by editing the fixture and running:

```sh
python run.py --db custom.db configure my-fixture.json --expected-version 1 --actor recruiter
```

This increments the configuration version and invalidates prior previews. It updates scheduling constraints only; application and attempt rows from the file never overwrite accepted workflow history. An active role's round order is pinned. Generate and approve a new plan after every change.

## Google Workspace, ADK and MCP

See [WORKSPACE_SETUP.md](docs/WORKSPACE_SETUP.md) for dedicated test calendars, OAuth and a decision sheet. Live calls always use the real clock and must use appropriately dated custom input. No messages or invitations are sent to applicants: events have no attendees and use `sendUpdates=none`.

```sh
python -m pip install -e ".[agent]"
ollama pull qwen3:8b
ollama serve
python run.py --db demo.db agent "Who can we schedule by Friday?" --mode local --model qwen3:8b
```

Use a tool-capable model that fits your machine. `OLLAMA_API_BASE` defaults to `http://localhost:11434`. The ADK runner bounds model calls and has a 90-second timeout. The model's session is in memory; accepted workflow history persists in SQLite. Local-model dependencies and actual model behavior are **not validated in this build**.

```sh
python run.py --db demo.db agent "Why is application D on hold?" --mode scripted
python -m pip install -e ".[mcp]"
python run.py --db demo.db mcp
```

The scripted mode is a deterministic development router, not an LLM. MCP uses the pinned v1 SDK API (`mcp<2`). Configure your MCP client to invoke the last command with absolute paths. Exposed tools are `list_roles`, `get_role_status`, `propose_schedule`, and `explain_blocker`. Approval, configuration, human decisions and apply are absent from both agent tool surfaces.

## Verification and evidence

```sh
python run_tests.py
python run.py demo
python evals/run.py --output evaluation.json
python evals/run.py --mode local --model qwen3:8b --output evaluation-local.json
```

This build passed **60 offline tests** on Python 3.12.16, including the HTTP workbench flow, Google adapter contract tests with simulated responses, randomized comparison against a product enumerator, partial-batch recovery and restart-after-timeout. The MCP v1.29.0 stdio handshake, tool discovery and an actual offline scheduling tool call also passed. GitHub Actions is configured for Python 3.11/3.12/3.13; remote CI was not run.

[demo-output.json](docs/demo-output.json) records the worked fixture. [evaluation-scripted.json](docs/evaluation-scripted.json) records 20 prompts × 3 runs: all 60 expected scripted outcomes passed with zero calendar writes. These prompts are held out from tests but the rules-based router is visible to the evaluator; this is integration evidence, not independent model-quality evidence. Unsupported claims and local-model clarification/refusal quality require human grading. The evaluator leaves those fields ungraded rather than inventing a score.

Live Google OAuth and API calls, Google ADK/Ollama inference, the timed recruiter study and a demo video remain **unverified**. The HTTP interface was exercised through real requests; browser rendering was not visually tested because a usable local browser binary was unavailable. See [DESIGN.md](docs/DESIGN.md) for boundaries, remaining gates and hosting trade-offs.

## Project map

- `src/interview_coordinator/domain/`: typed intervals, feasibility, baseline, optimization and recovery counterfactuals.
- `store.py`, `workflow.py`, `service.py`: SQLite state, decisions, versioned proposals, approvals, reservations and reconciliation.
- `integrations/`: durable fake calendar and allowlisted Google REST adapters.
- `agent.py`: the ADK agent, scripted router and MCP server.
- `webapp.py`, `web/`: local HTTP API and recruiter workbench.
- `tests/`, `evals/`: offline verification and repeated recruiter prompts.
- `docs/PROJECT_PLAN.md`: the original implementation specification.

The UI is bound to loopback and protected against cross-origin mutation with a session token and host/origin checks. Recruiter identity is a trusted local CLI/UI action, not enterprise authentication. Keep the app local. SQLite and the fake calendar are for a single-machine prototype; no production reliability or hiring-validation claim is made.
