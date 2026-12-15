# Recruit hosted workbench

Private Sites application adapting the original Python/SQLite prototype to a Cloudflare Worker, React UI and persistent D1 storage. The original Python project remains unchanged.

Each signed-in user owns one workspace. Every mutation checks request identity, origin, CSRF token and the database revision. An atomic compare-and-swap prevents concurrent tabs from overwriting each other. The scheduling domain, proposals, decisions, simulated events, operations and audit are committed together.

Implemented: six fictional applicants, deterministic bounded scheduling, first-fit comparison, constraint recovery, versioned recruiter approval, per-item apply receipts, simulated API failures, idempotent replay, reconciliation, attendance, human decisions, corrections, separately approved cancellation, activity export and explicit demo reset.

This deployment is a **hosted simulation**. It does not call Google Calendar, Google Sheets, Ollama, ADK or MCP. All event IDs and receipts refer to managed fictional demo events. No invitations or messages are sent. The demo clock is frozen in December 2026 for reproducibility; proposal expiry uses actual wall-clock time.

Verification:

```sh
node --test tests/coordinator.test.mjs
npx tsc --noEmit
```

Use the Sites build and publication helpers for deployment. D1 schema and generated migrations are under `db/` and `drizzle/`; migrations are applied during publication. Production authorization uses ChatGPT identity supplied by the private Sites access boundary. The original Site's `project_id` has been removed from this public export; register your own Site before publishing. This export contains source and schema only, without runtime workspace data or credentials.
