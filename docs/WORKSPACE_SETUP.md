# Dedicated Google Workspace demo

This adapter is implemented and contract-tested with simulated responses. OAuth and real Google API execution require your own access and have not been verified here.

1. Create a Google Cloud project and enable Google Calendar API and Google Sheets API. Configure a user consent screen and a Desktop OAuth client. Download its JSON outside the repository.
2. Create private secondary test calendars for organizer, Dev, Maya and Raj. Their IDs must end in `@group.calendar.google.com`. The application rejects `primary`, personal email IDs and duplicate resource calendars. The authenticated user must be able to read event identities in each calendar and write the organizer's calendar.
3. Create a dedicated spreadsheet with a `Decisions` tab. Row 1 must contain `id, application, attempt, outcome, timestamp, corrects`. Rows below are human inputs. Leave unused `corrects` cells blank. Derived output tabs are not read. The adapter requests Sheets read access only; it does not publish a derived output tab.
4. Install dependencies and obtain user consent:

```sh
python -m pip install -e ".[google]"
python run.py oauth /absolute/path/credentials.json /absolute/private/path/token.json
```

The OAuth flow uses an ephemeral loopback callback and writes a new owner-readable token file. It will not overwrite an existing file. Scopes are `calendar.events` and `spreadsheets.readonly`. Tokens and client secrets are excluded by `.gitignore`; never include them in a fixture, screenshot or commit. The authorized session refreshes credentials in memory; repeat OAuth if your token is revoked or expires without usable refresh access.

5. Copy `workspace-config.example.json` to an ignored local path and replace every resource ID and token path. `dedicated_test_resources: true` explicitly designates those resources for the demo.
6. Copy the Friday fixture, change the horizon, hours and all candidate/interviewer windows to future dates, and import it into a separate database. Live mode always uses real time and ignores the offline fake clock.

```sh
python run.py --db live-demo.db init future-fixture.json
python run.py --db live-demo.db --config workspace-config.json sync
python run.py --db live-demo.db --config workspace-config.json preview --role ai-engineer
python run.py --db live-demo.db --config workspace-config.json approve PLAN_ID --version VERSION --actor recruiter
python run.py --db live-demo.db --config workspace-config.json apply PLAN_ID --version VERSION
python run.py --db live-demo.db --config workspace-config.json reconcile --role ai-engineer
```

The configuration is the only resource allowlist. Startup, preview and apply explicitly sync accepted decision rows. Invalid rows are reported and block planning/apply. Calendar reads enumerate event identities, expand recurrence, follow pagination, honor all-day intervals and ignore transparent/cancelled events. Inaccessible calendars produce unknown availability.

The organizer owns managed events. Interviewer test calendars contribute independent busy events; local SQLite reservations enforce conflicts between managed interviews. Events contain fictional application/round IDs and private booking/resource metadata. They have no candidate attendees or invitation tracking.

For a conditional reschedule, change constraints with the recruiter-only `configure` command, preview again, and approve the exact new version. The adapter updates the same event using `If-Match`. For an external-edit experiment, manually move a test event, reconcile, inspect `observed_remote`, then explicitly approve the proposed repair. Withdrawal/rejection keeps the event until a separate preview's `cancel` row is approved and applied.

To reproduce the external race, add a busy event to the interviewer's test calendar between the preflight read and insertion. Post-write verification marks a collision for review; it cannot make Google's read/write pair atomic. For a timeout experiment without making network faults, use the deterministic test suite and durable fake calendar.

Primary references used for implementation:

- [Calendar events insert](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert)
- [Calendar conditional resource updates](https://developers.google.com/workspace/calendar/api/guides/version-resources)
- [Sheets values get](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/get)
- [Google ADK Ollama integration](https://github.com/google/adk-docs/blob/main/docs/agents/models/ollama.md)
- [MCP Python SDK v1 maintenance API](https://py.sdk.modelcontextprotocol.io/v1/)
