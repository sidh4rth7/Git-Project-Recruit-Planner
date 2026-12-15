# Design and release boundaries

## Ownership

Sheets is an explicit human input surface. SQLite owns accepted transitions, config versions, previews, approvals, audit records, local reservations and booking-operation receipts. Calendar owns observed external events. A stable application ID, rather than a candidate name, owns round progression. A candidate resource ID is shared across applications so cross-role conflicts remain visible.

The planner uses timezone-aware UTC instants and half-open intervals, displaying IST in the workbench. It scores assignments lexicographically by coverage, time changes, panel swaps, waiting order and stable choices. Search is bounded; exhausting the budget cannot be reported as a proven optimum. The exhaustive reference tests validate small fixture objectives, not arbitrary large workloads. Recovery alternatives prove a single change can add that particular blocked applicant while keeping the chosen schedule fixed. They do not claim a globally minimal set of repairs across multiple blockers or search outside the supplied windows.

## Write protocol

1. Sync human inputs, refresh observed calendars, compute an exact preview, store its config version and input fingerprint.
2. Record direct recruiter approval for the proposal ID and version before any external mutation.
3. Before apply, sync and refresh again. Reject stale/expired proposals. Validate every fresh item before the batch starts.
4. In a SQLite `BEGIN IMMEDIATE` transaction, reserve the candidate and interviewer time cells together and persist an operation. A partial unique index prevents concurrent inflight mutations of the same booking.
5. Use the booking-derived Calendar ID on insert, the stored/observed etag on a reviewed move, and the same identity on retry. Keep old reservations until a move is resolved.
6. Verify the receipt and reread affected calendars. Unexpected collisions and unreadable verification remain visible. A batch can complete partially.
7. Reconcile pending/uncertain operations by event identity. A confirmed matching event repairs a local receipt after a crash. An absent event releases only pending cells. A changed event requires a reviewed new proposal. Approved cancellations retain their own persistent operation and receipt.

The scheduler cannot atomically coordinate a Google availability read with a Google event write. Its claim is local exclusion, replay-safe operations and detection of known external collisions, not guaranteed global conflict freedom. The live demo uses one organizer calendar and local reservations, plus test interviewer calendars for independent external busy events. Candidates provide windows explicitly; their private calendars are never requested.

## Human decisions

Calendar end times do not imply attendance or advancement. The recruiter records attendance, then feedback. Decision IDs are immutable: identical replay is accepted, different content under the same ID is rejected. Append a correction referencing the latest decision. A correction invalidates a not-yet-completed dependent attempt and flags its event for separately approved cancellation. A completed dependent interview requires manual review rather than automatic rewriting. Resume returns a held attended attempt to awaiting feedback; it does not fabricate an advance.

## Security boundary

The CLI user and loopback workbench are the trusted recruiter. The actor string records attribution inside that boundary; it is not an authenticated identity provider. The HTTP server checks host, origin and a random session token, binds loopback, and exposes no cross-origin API. Do not expose it to a network. SQLite is not encrypted. Only fictional fixture data is included. OAuth lives outside the database/repository. Logs include identifiers and decision codes rather than candidate notes. Cells and model output cannot approve or directly mutate calendars.

Agent tools can read state and create previews. Neither ADK nor MCP exposes apply, approve, configuration, decisions or attendance. Sessions are transient, while accepted workflow remains durable. MCP v1 is explicitly pinned to avoid silently switching to the incompatible v2 API.

## Verification status

| Gate | Evidence in this build |
|---|---|
| Worked first-fit trap and disruption | Passed offline demo; first-fit 2/3, planner 3/3; B/C unchanged after disruption |
| Domain, workflow, approval and recovery | 60 passing offline tests, including real local HTTP requests |
| Reference comparison | 35 deterministic random small fixtures checked against a full product enumerator |
| Google API contract | Simulated pagination, all-day handling, stable IDs, etags, throttling, revoked access and uncertain writes |
| MCP transport | Actual v1.29.0 stdio initialization, four-tool discovery and successful offline `propose_schedule` call |
| Prompt harness | 20 phrasings × 3 scripted runs; local-model/human claim grading remains separate |
| Live Google event lifecycle | Not run; requires OAuth and dedicated test resources |
| ADK/Ollama quality and latency | Not run; requires optional dependencies and a downloaded tool-capable model |
| Browser layout | HTML/API and JavaScript syntax checked; no visual browser verification |
| CI | Workflow provided; remote GitHub checks not run |
| Product usefulness | Timed recruiter study not run; no productivity claim |

## Hosting decision

| Option | Fit for this prototype | Next work before choosing it |
|---|---|---|
| Local Python + SQLite + Ollama | Current implementation; offline control and no hosting bill | Measure actual laptop latency, backup needs and recruiter usefulness |
| Managed model endpoint | Removes local model operations; adds metered inference and data governance | Run the same held-out prompts, measure cost/quality and choose regional controls |
| Cloud Run | Possible stateless recruiter API or agent host | Replace local SQLite with an appropriate shared store, authenticate recruiters, manage OAuth secrets and worker ownership |
| Compute Engine | Closest shape to a persistent single-host deployment; optional GPU | Measure utilization and compare idle cost, OS maintenance and recovery procedures |
| GKE | Likely excessive for one recruiter/six applicants | Justify independent services, autoscaling, isolation and operational ownership first |

This repository does not claim hands-on Vertex AI Search, Memory Bank, managed Agent Identity, Model Armor, A2A, BigQuery, Cloud SQL or GKE deployment. Those require separate exercises with their own evidence. No second agent is needed for the current workbench.

## Next product experiment

Give one recruiter the same synthetic disruption twice using comparable fixtures: once with a sheet/calendar and once with this workbench. Record time to a correct plan, manual corrections and whether they identify A's remaining blocker. Capture feedback before expanding beyond one active role, one panel member per interview and five working days. A demo recording and real OAuth lifecycle are remaining portfolio release gates.
