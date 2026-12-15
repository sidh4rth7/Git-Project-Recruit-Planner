# Role-based interview coordinator
## Project plan and design critique · v1

**Build decision.** Build a recruiter’s workbench for interview rounds. Give the recruiter a reliable answer to “Who can we interview by Friday, who is blocked, and what is the smallest change that fixes it?” A language model earns its place if it can turn a messy request into the right scheduling action and explain the evidence. The scheduler must also work from a structured command so we can measure what the agent adds.

**Working scope.** One employer, one recruiter, one active role (AI Engineer), two configurable serial rounds, one qualified interviewer per interview, six fictional applicants, three interviewers, and a five-working-day planning horizon. Recruitment can be campus-based, referral-based or direct. The project starts when a recruiter marks an application ready for interview. The hiring team owns all advancement, hold, rejection and final hiring decisions.

**Budget and delivery.** Run Python, SQLite, one Google ADK agent and a tool-capable local model through Ollama. Use no-cost Google Sheets and Calendar access with a dedicated demo sheet and private test calendars. Keep test data, a fake clock, simulated API responses and the complete automated test suite runnable without credentials. Live Google calls require internet and user OAuth consent. Offer scripted model responses for development on a slower laptop. Label measured local-model results separately from scripted runs.

## 1. The product and its success test

A recruiter opens the role and sees counts and names for ready to schedule, scheduled, awaiting feedback, on hold and blocked. For each blocker the system shows the round, specific reason, next action and the time of the last availability check. A missing decision belongs with the hiring team. A missing time window belongs with the coordinator. An interviewer conflict belongs with the recruiter or panel owner.

The recruiter can request a plan through Friday, inspect each proposed change, approve a particular version, and see which bookings actually succeeded. A batch may finish partially. Each item retains its own receipt and the recruiter can recover just the outstanding work. In the first release an event on an employer test calendar means “employer booked.” Candidate availability comes from explicitly supplied windows. Tracking invitation delivery, acceptance and real attendance would be separate capabilities.

**Product hypothesis.** A feasibility report plus a small-change recovery plan saves the recruiter more effort than manually comparing rows with calendars. Give a placement coordinator or hiring colleague the same synthetic disruption twice with comparable fixtures, once using a sheet and calendar and once using the workbench. Measure time to a correct plan, manual corrections and whether they can identify the remaining blocker. A single walkthrough is exploratory evidence. If the tool takes longer or users distrust the explanation, improve the workflow before adding integrations.

## 2. Data ownership and state

| Record | Owner and minimum fields | Design consequence |
|---|---|---|
| Role and round definitions | Recruiter configures ordered round IDs, duration, eligible interviewer IDs, working hours and deadline. Pin a config version per running role. | A later edit cannot silently alter a previously approved plan. |
| Application and round attempt | SQLite stores application ID, role ID, candidate ID, round ID, attempt ID, state and decision history. | The same person can apply to two roles. Progress and outcomes attach to an application. |
| Human decision | The recruiter enters a decision ID, application, attempt, outcome and timestamp in a dedicated Sheets input tab. An explicit sync validates the row and records it in SQLite. | Append corrections referencing the previous decision. Same ID and payload is a replay. Same ID with different content requires review. Sorting the sheet has no effect. |
| Availability and bookings | Candidate-supplied windows and interviewer qualifications are structured inputs. Calendar supplies observed busy intervals. SQLite records managed booking IDs, intervals, status and Calendar event versions. | A blank, inaccessible or stale calendar is unknown availability. A busy interval alone cannot prove attendance. |
| Proposal, approval and audit | SQLite stores proposal version, exact panel and interval, input versions, approval actor, booking operation ID, outcome and receipt. | Every external write can be traced to an approved item. The agent cannot supply its own approval. |

**Round progression.** A recruiter’s shortlist opens round 1. An eligible attempt can be proposed and booked. After the interviewer or recruiter records that the interview took place, it awaits feedback. A human advance opens the next configured round once. Advance on the final round sets “interviews complete.” Hold pauses progression until an explicit human decision resumes it. Rejection or withdrawal closes the application and invalidates outstanding proposals. A no-show or cancellation keeps the candidate in the same round and opens a rescheduling action. If a decision reversal affects an existing booking, flag it for recruiter review and an approved calendar change.

**Integration contract.** Sheets is the human input surface. SQLite owns accepted transitions and workflow state. Calendar owns the observed external event. A separate output tab can show derived status. Hand edits there have no business effect. Run an explicit sync at startup and before apply, report invalid input rows, and display sync timestamps. In v1 the local process runs on demand. Any future polling worker uses the same sync command.

## 3. Scheduling policy

1. Enumerate candidate start times on a 15-minute grid within the role’s planning horizon. Store timezone-aware instants, display Asia/Kolkata by default, and treat intervals as start-inclusive and end-exclusive.
2. Discard choices outside candidate windows or employer hours, with the wrong qualification, with insufficient uninterrupted duration, after the deadline, or overlapping a booking for the candidate or interviewer. Include existing bookings for the same people. Keep completed interviews fixed.
3. Optimize in order: maximize eligible interviews before deadline, minimize changes to already booked candidate times, then minimize panel swaps. Break ties by longest waiting time followed by stable IDs. Show candidates left waiting and how long they have waited. The employer should review the tie-break before a real rollout.
4. For six candidates, use bounded search with a tested reference enumerator on small fixtures. Compare with a simple first-fit scheduler. Revisit solver choice only after measuring runtime on larger fixtures. If a search budget is exhausted, report the best feasible result and that optimality is unknown.
5. Report the reason for each blocked application using actual failed conditions, and propose the smallest constraint change that helps. A recruiter must explicitly authorize an extended deadline or new eligible panel member. Partial information produces a clarification or data request.

### Worked fixture for the first commit

All slots are Friday in IST and last 60 minutes. Round 2 requires a system-design interviewer. Of three employees, only Dev qualifies. Dev has slots at 10:00, 11:00 and 14:00. Candidate availability identifies allowable starts.

| Application | Round 1 outcome | Round 2 starts |
|---|---|---|
| A | Advance | 10:00 or 11:00 |
| B | Advance | 10:00 only |
| C | Advance | 14:00 only |
| D | Hold | Any |
| E | Awaiting feedback | Any |
| F | Rejected | Any |

Processing A first and choosing its earliest slot books A at 10:00 and strands B. The expected plan books B at 10:00, A at 11:00 and C at 14:00. D, E and F receive no booking. Once those three are booked, remove Dev’s 11:00 slot. The recovery plan keeps B and C in place and flags A as blocked. A second qualified interviewer free at 11:00 would resolve the conflict if the recruiter confirms that qualification. This fixture tests both throughput and the cost of changing an existing schedule.

## 4. Apply a plan safely

The planner produces a preview with a proposal ID, version, expiry and one row per change. Recruiter approval comes through a direct CLI or UI action. The write handler checks the recorded approval, role, attempt, current human decision, input version and latest availability. Any materially changed item needs a fresh preview and approval.

Reserve the candidate and interviewer slots together in a SQLite transaction and persist a pending operation before calling Google. For the fixed grid, unique per-person time cells can enforce local exclusion across overlapping intervals. Serialize competing updates to the same booking. Use a stable Calendar-compatible event ID derived from the booking identity. On a timeout after insertion, fetch that ID and verify the event details before retrying. Use the stored event version on updates. A conflicting version becomes a visible reconciliation item. Update the existing event for a move. Keep old reservations until the move is resolved, with pending and committed reservations distinguished.

A free/busy query and a Calendar write are separate operations. Someone can add a conflicting external event between them. Re-read affected calendars after writing, distinguish the managed event from unrelated events, and flag a collision for recovery. One private organizer calendar and local interviewer reservations suffice for the first write demo. For realistic external conflicts, use recruiter-owned test calendars for the interviewers with permission to read event identities. Free/busy alone cannot identify which event caused an overlap. Record unavailable access as a blocker. Define success as replay-safe operations plus detection and recovery from external conflicts.

## 5. Build sequence and exit criteria

Estimated effort is **30–45 focused hours** for a learning prototype. This is a planning estimate. OAuth setup and local-model tool calling are the largest uncertainties.

| Stage | Estimate | Build and learn | Exit criterion |
|---|---:|---|---|
| 1. Offline scheduling kernel | 5–7 h | Define typed records, prepare the six-case fixture, implement the first-fit baseline and a deterministic planner. | Run one command to get 3/3 eligible bookings, then the expected recovery after the 11:00 disruption. |
| 2. Round progression | 4–6 h | Persist attempts and human decisions in SQLite. Add replay handling, hold, withdrawal and final-round completion. | Replay an advance twice and restart the app. Exactly one next-round attempt exists. A completed interview without feedback stays pending. |
| 3. Read real Workspace data | 4–6 h | Configure a desktop OAuth client, read decision rows in Sheets and busy intervals in test Calendars. Use minimum applicable scopes and explicit target IDs. | Sorting rows leaves identity intact. A revoked permission produces an unavailable-data message. No personal calendar or candidate data is required. |
| 4. Approved Calendar writes | 6–9 h | Add versioned previews, direct recruiter approval, persisted operations, retry and reconciliation. | Duplicate approval, stale approval and crash-after-create tests pass. One real test event is created, read back, rescheduled and reconciled. |
| 5. ADK agent and MCP | 6–9 h | Expose narrow tools such as get_role_status, propose_schedule and explain_blocker. Use ADK with a local model for recruiter language. Keep approval in the recruiter interface. | The agent answers a Friday-capacity question from tool results, asks which role when ambiguous, and reports the same outcome as the CLI. |
| 6. Evaluation and repo delivery | 5–8 h | Add synthetic evaluator cases, local-model measurements, automated tests on pull requests and a short demo recording. | A fresh checkout runs the offline demo and tests. Publish baseline versus planner results, agent errors, timing, run configuration and one recovered API failure. |

**Suggested repo layout.** Start with `src/interview_coordinator/domain/`, `tests/` and `fixtures/`. Add `integrations/` for Sheets and Calendar at stage 3, then `agent/` and `evals/` at stage 5. Keep the entry points simple: seed demo data, sync decisions, preview, approve, reconcile. One local process plus SQLite is adequate for the stated load.

## 6. Critical review and release gates

| Weak assumption in the original idea | Failure you can reproduce | Design change and release gate |
|---|---|---|
| A calendar assistant is automatically valuable to a recruiter. | A recruiter already uses a scheduling link and still manually chases missing feedback. | Demonstrate role-wide blockers, stage readiness and recovery. Run the timed recruiter walkthrough before extending the feature set. |
| A completed interview implies progression. | An expired calendar event advances a candidate even though the interviewer recorded a no-show. | Separate attendance, human outcome and next-round eligibility. Require human input for each decision. |
| Earliest available slot is good enough. | Candidate A takes candidate B’s only slot. | Compare feasible coverage with the baseline and the worked fixture. Assert the planner finds all three. |
| Candidate calendars are visible to the employer. | A candidate has provided no windows or only the phrase “Friday afternoon.” | Use declared windows. Ask for the missing interval or timezone. Mark availability as unknown until supplied. |
| One live Google API demo establishes reliability. | Calendar writes successfully, the request times out, and a retry creates another event. | Inject this failure and restart. Require one validated remote event and one active booking after reconciliation. |
| A human approved yesterday, so the write is authorized today. | The applicant withdrew or a panel member became unavailable. | Bind approval to exact changes. Refresh eligibility and availability. Verify stale approval produces zero new writes. |
| The coordinator can guarantee conflict-free external calendars. | A manual event lands between the availability check and the write. | Enforce local reservations, detect the external race and surface a recovery action. Never report a known conflicted booking as clean. |
| Flexible applicants can always be moved. | Repeated changes inconvenience the same person or leave an older application waiting. | Count changes per applicant, show waiting age and preserve existing times where equally feasible. Review the trade-off in the disruption demo. |
| More agents or more cloud services improve JD alignment. | An LLM makes a plausible panel assignment that violates eligibility, or a complex toolchain never gets finished. | Keep constraints deterministic and one language agent initially. A structured CLI is the baseline. Add another agent only for a distinct task with its own evaluation. |

**Additional acceptance cases.** Test a 60-minute round with only 30 minutes available, adjacent intervals, duplicate names across roles, a human decision correction, two approvals racing for the same panel, one failed write within an approved batch, a manually moved event, quota throttling with bounded retry, revoked credentials, and an instruction embedded in a sheet cell. The model reads sheet cells as data. The write handler validates every target and approval independently. Keep OAuth credentials outside Git, use fictional identities in the demo, and log identifiers and decision codes rather than personal notes.

**Evaluation contract.** For deterministic fixtures, require zero premature progressions, zero unauthorized writes, zero overlapping local reservations and zero duplicate active bookings. Compare small-case coverage and churn against exhaustive expected results. For the model, hold out 20 recruiter prompts spanning status, planning, blockers and ambiguity. Record correct intent and entities, correct tool outcome, unsupported claims, inappropriate writes and median response time. Run each prompt three times, show per-category counts and publish misses. A provisional target is 90% correct tool outcomes on the held-out runs and zero unauthorized writes. Report evidence from this small suite without treating it as production validation.

## 7. JD coverage and limits of the portfolio claim

| JD theme | Hands-on evidence in this repo | Follow-on learning |
|---|---|---|
| Code-first Google ADK, events and MCP | One ADK agent, typed tool inputs, a human-decision event that triggers planning, real Workspace API calls. | A2A becomes a meaningful exercise if a separately owned panel-capacity service has to negotiate alternatives. |
| Grounding, sessions and evaluation | Ground answers in actual role and booking records. Retain workflow history in SQLite. Evaluate simulated recruiter turns and tool outcomes. | Add retrieval over a short interview-policy handbook if a question actually requires policy lookup. Vertex AI Search, Memory Bank and managed evaluation remain cloud study topics. |
| Security and governance | User OAuth, resource allowlists, role-scoped tools, approval validation and auditable writes. | Document how managed Agent Identity, IAM, Agent Gateway and Model Armor would change deployment. Local OAuth exercises a different security boundary. |
| Model hosting and operations | Local Ollama inference, repeatable tests and optional local measurements of latency and throughput. | Include a one-page hosting decision comparing managed endpoints, Cloud Run, GKE and Compute Engine for the measured workload. Gemini on GCP, BigQuery, Cloud SQL and managed runtime deployment require separate hands-on evidence. |

**First issue to open:** “Given six applications, three panelists and three available design slots, produce the expected Friday schedule and explain the blocker after Dev loses 11:00.” Include the fixture, a failing test for the first-fit trap and a passing deterministic solution. The first code review should be possible without Google credentials or a model download.

### Reference material

- [Original GCP AI Engineer job description](https://aviato.jobs.growhire.com/jobs/cmhse141y04iy5ht6v51m3b4y)
- [Google Sheets API quotas and pricing](https://developers.google.com/workspace/sheets/api/limits) and [Calendar API usage tiers](https://developers.google.com/workspace/calendar/api/guides/quotas)
- [Calendar free/busy query](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query), [creating events with caller-supplied IDs](https://developers.google.com/workspace/calendar/api/guides/create-events) and [conditional updates with etags](https://developers.google.com/workspace/calendar/api/guides/version-resources)
- [Google ADK integration with local Ollama models](https://github.com/google/adk-docs/blob/main/docs/agents/models/ollama.md)
