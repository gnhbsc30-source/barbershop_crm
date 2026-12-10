# Barbershop CRM — Current Project State

> Purpose: This is the project's current-state checkpoint. It is the first file to consult when resuming work after a context switch.
> Rule: This file describes the project; it does not authorize automatic code changes.

## 1. Current Phase

**Phase:** Local-development MVP for customer, owner and staff, with separate private design prototypes.

**Latest verified main:** PRs #16–#20 added owner setup, the staff calendar, personal links, anonymous booking and optional simulated post-booking registration. PR #21 added the owner's revocable, per-staff appointment move permission and merged as `56aa3aa8490349d1fafebb62cb947c98bd4e9a11`. The mandatory post-merge GitHub gate passed; no production deployment was initiated.

**Main regression baseline:** **783 server, 13 frontend and 39 Chromium tests passed** for PR #21, plus TypeScript and the frontend build.

**Current branch scope:** Bring the customer-approved "חלון המספרה" presentation to the customer booking views only. Keep the existing API, tenant branding data, guest booking, server-authoritative terms, recovery, and optional post-booking demo registration unchanged. Do not restyle owner or staff views. Independently review the exact revision before requesting explicit merge approval; do not deploy.

**STOP RULE:** At the end of each milestone, summarize the outcome and verification, recommend the next milestone based on the product requirements, and ask the user whether to start. Do not start it until the current milestone is explicitly considered complete and the user agrees to continue.

### Standing staff appointment moves (merged through PR #21)

- An authenticated owner can enable or revoke the time-only permission per linked staff account. The staff calendar discloses a conditional move token for its own future BOOKED appointments only when allowed; no phone, prices or notes are added to the staff response.
- Both the preview and final save check the staff membership, salon, grant and appointment revision. Revocation and a later re-grant invalidate previously issued move tokens. Save checks the standing permission again within the same write transaction, uses existing policy and availability, and preserves barber, customer, status, terms and duration. Appointment and owner audit event commit together.
- The owner team screen shows recent audited moves by actor and before/after appointment time. No per-action approval queue, cancellation delegation, customer notification, or production authentication is included.

### OWNER setup and first-booking checkpoint

- Owner-only setup for an already provisioned local tenant. The draft covers business display name and phone, team, services and assignments, weekly hours, breaks, and one-time business/staff blocks. The current booking window and cancellation/reschedule policy are preserved; the existing cancellation settings control remains the place to change the cutoff. The setup view shows the effective rescheduling cutoff and previews preserved staff-specific terms alongside the draft defaults.
- A server revision protects saved drafts. Publication is explicit, validates a usable slot through the existing engine, checks for newly out-of-hours booked appointments, and applies all changes as one transaction without rewriting booked items. Keep the draft for correction if validation fails.
- Opt in a dedicated synthetic first-opening slug through `BARBERSHOP_DEV_SETUP_SLUG`; other tenants retain prior booking behavior. Prior to first opening, all new CUSTOMER booking entry points share the server restriction; history and operations on existing appointments do not lose access. The saved draft persists first-opening state across restarts. No registration, login provisioning for staff, visual redesign or deployment.

### CUSTOMER self-rescheduling checkpoint

- In “התורים שלי”, move an existing BOOKED appointment to another day/time with the same staff, ordered services, duration and price. Use the same per-business cutoff value as cancellation (default four hours, inclusive while still before start). The separate cancellation enable flag does not toggle moving a booking. Below the cutoff, direct the customer to the business.
- List slots for the saved duration and staff. Recheck original version, timing, availability and booking policy at confirmation. Update the existing row and write one owner notice with both times in the same transaction. If the destination is occupied, no change is written; if confirmation is lost, refresh history and do not automatically resend.
- The owner notice panel shows recent events. Calendar rows refresh independently from the appointment endpoint, retaining the current date/staff filters and already loaded page depth while mounted, even if older notices have left the panel. No cross-staff moves, repricing, WhatsApp, push, waitlist or production deployment.

### CUSTOMER self-cancellation checkpoint

- Confirm cancellation in “התורים שלי”. Default is four hours, inclusive at the cutoff but never at or after the appointment start. The owner can change the per-business cutoff in the calendar. For a booked future appointment below the threshold, direct the customer to the business, with a call link when a valid business phone is configured.
- Mark the appointment cancelled and persist one in-app notice atomically; keep history and reopen the slot. The owner calendar reads recent notices by tenant and refreshes them while visible. No WhatsApp, push, waitlist automation or production deployment.

### CUSTOMER ranked alternatives checkpoint

- Customers can enter a preferred time for the selected day and staff member even when no slots are listed, or use a late conflict's original requested time to look for alternatives. A still-available preferred time uses the standard direct review.
- Display the server's order unchanged: same staff/same day, other staff/same day, same staff/later day, other staff/later day. Display exact staff-specific price and duration, with more results revealed without reordering or refetching. The UI does not change search bounds or rank by price.
- Selecting an option opens the existing explicit review, and confirmation sends the session-bound search ID, option ID and exact quote to the existing selection endpoint. Changed terms or stale results require a fresh search and another confirmation. Uncertain delivery uses the existing same-document customer history guard; nothing is persisted in browser storage. No changes to the scheduling engine, tenancy, pricing, or deployment.

### OWNER cancellation and attendance checkpoint

- OWNER can cancel before start, mark arrived from start, or mark no-show from five minutes after start. Each change requires confirmation and is final in this version. Cancelled appointments remain in history and free the slot.
- The server checks the time, status and revision in the same tenant-scoped transaction. The browser previews available actions and reloads after stale or uncertain results. No customer self-cancellation, notifications, waitlist automation or deployment. See ADR-051.

### OWNER booking reliability checkpoint

- The owner who loses a create response can reload the same tab, resolve the opaque attempt key, and open the existing appointment. If no appointment committed, the server closes that key so a delayed original request cannot create after the check.
- Same-key confirmations are protected transactionally, including guest creation and booked items. The browser does not store appointment data or credentials. Tab closure or clearing browser storage can remove the lookup key.
- Existing development fixtures adopt the additive receipt table on a keyed write; startup remains read-only and the seed fingerprint stays unchanged. No production deployment, new receipt retention policy, customer-side recovery, or cancellation/status mutations are included. See ADR-050.

### Stage 30B.4C — merged owner calendar and basic appointment management

- Add a Hebrew RTL, responsive OWNER-only agenda with day/week views, date navigation, active-staff filtering, and server-cursor pagination. Historical appointments for inactive staff remain visible in the unfiltered calendar. Phone and notes appear only on the private appointment detail, not on the agenda.
- Use the approved OWNER API for customer lookup, walk-in guest creation, ordered services, a staff-specific availability/price review, explicit appointment confirmation and conditional staff/date/time move. Successful moves reload the authoritative detail; stale edits require a fresh view before another attempt.
- Session, role, tenant, booking policy, conflict handling and exact prices remain server-owned. Writes reuse the origin and session-bound CSRF checks; edits forward the observed strong ETag. No backend, schema or runtime dependencies changed.
- If a create response is uncertain, the same session and document prompt the owner to check the affected date in the unfiltered calendar before creating another appointment. Owner links and Back/Forward preserve this prompt. A full reload reset this in-memory prompt in PR #9; ADR-050 replaces this behavior on the recovery branch. Conditional moves refresh appointment detail if their response is uncertain.
- Cancellation, attendance/status mutations, schedule overrides, production access, native zoom/screen-reader checks and deployment are outside this checkpoint. Revisit cancellation and attendance only after reviewing the relevant policy and obtaining approval.

### Stage 30B.4B — merged customer booking checkpoint

- A signed-in CUSTOMER selects ordered services, a staff member and a server-listed slot. The UI requests a fresh exact quote, displays the time, ordered items, duration and ILS amounts, and submits only after explicit confirmation. The existing server remains the authority for tenancy, quote and transaction.
- A changed quote returns the customer to review; an unavailable slot refreshes the current day's choices. If a write response is uncertain, the UI does not offer a direct retry and links to authenticated appointment history. The recovery prompt survives same-tab browser history navigation and session revalidation. While it is active, the primary booking link opens appointment history instead of a new booking form. It clears only after the customer explicitly returns from loaded history, or after ending the authenticated session. It does not persist across a full reload. History is persisted and paginated. No payment or production sign-in is enabled.
- Chromium verifies exact repricing with a new confirmation, persistence after reload, a late conflict with a refreshed list, and a committed booking with a dropped response followed by session revalidation and history recovery, at a 320px viewport. Existing server and session rules are unchanged.
- Full OWNER calendar, cross-day suggested alternatives from checkout, production accessibility, and deployment were outside this checkpoint.

### Stage 30B.4A — merged web foundation

- A–E delivered the same-origin React/TypeScript/Vite build, public identity and tenant matching, CUSTOMER daily slots, role-aware Hebrew RTL skeletons, lossless SQLite identifiers and browser verification.
- The public route uses a server-side development slug mapping and exposes only public identity. Access-code login remains development-only. See ADR-048 for the discovery, tenant-context and daily-slot API contracts, and ADR-049 for the display policy and workload limits.
- Remediation adds focus and cross-tab session revalidation, tests for two occupied computations and a third HTTP session, and Hebrew and mixed-direction heading reflow at 320px and 200% CSS zoom. Chromium coverage also includes a smoke test through the supported loopback launcher. Native browser zoom, a screen-reader session, production deployment and DST fold/gap support remain unverified.
- Remediation verification: 653 Python regression tests passed, including 91 focused cases in the availability, tenant and OWNER API suites. Five Chromium checks, five frontend transport tests, TypeScript checking and the Vite build passed.
- BFCache recovery defers session and tenant revalidation until a pending authentication action settles. Chromium tests simulate persisted events during successful and failed logout. Back/Forward through the supported launcher passed with `pageshow.persisted=false` in both directions.
- Full CUSTOMER checkout and OWNER management UI were outside the 30B.4A merge scope.

## 2. Current Verified State

The reviewed project is `barbershop_crm`.

Local project path:
- `/Users/aminadavyamin/Documents/Projects/barbershop_crm`

Physically present directories containing tracked files:
- `app/api/`
- `app/core/`
- `app/db/`
- `app/exceptions/`
- `app/services/`
- `docs/`
- `frontend/` (Stage 30B.4A feature branch)
- `tests/`

Tracked application entry point: `app/main.py` (thin FastAPI composition root, authentication lifespan, auth, customer and owner routers, middleware, and `/health`). Development tools are `app/dev_data.py` and `app/dev_server.py`.

Planned structure only; these folders are currently absent and are not tracked:
- `app/ai/`
- `knowledge/`, `scripts/`

The planned folders do not represent implemented features. `app/api/` contains development authentication and the Customer Booking API on `main`. The OWNER calendar and basic appointment-management API is implemented on `main`.

Latest verified results:
- **632 tests passed, 0 failed** in the Stage 30B.3 post-merge regression. The focused final audit passed **328 tests**.
- Historical Stage 30B.2 post-merge regression on 2026-11-15: **560 passed, 0 failed**.
- **249 focused tests passed** at the audit remediation checkpoint.
- Tests use isolated temporary databases and cover concurrent booking and selection, transactional rollback, tenant isolation, exact money, and Stage 27–30B.1 regressions.

Git checkpoint:
- Historical `main` checkpoint. Stage 30B.3 merge commit: `753277c83916dc0d0fc862a48dec5ee49d7d1efc`. The regular two-parent merge preserved all seven feature commits.
- Retained Stage 30B.3 branch: `feature/stage-30b3-owner-management-api`. Reviewed PR head: `2aa5dd6ccaf585a2614cbeb94ff0bbfcfdef1fbe`.
- Stage 30B.3 implementation and remediation HEAD before the feature documentation commit: `0d528faed4b9155a0be8f39dcc25013adc088ac1`.
- Stage 30B.3 pre-merge `main`: `ffe63295d968a0ce8b9526b3640170ed3a266029`.
- Stage 30B.2 merge commit: `7119d95f50325812ea07b443997eca478d5d075b`. The regular two-parent merge preserved all seven feature commits.
- Retained feature branch: `feature/stage-30b2-customer-booking-api`. Reviewed PR head: `6de4a2d661a685c1a9e894dbf93360cb93d1759f`.
- Verified implementation/remediation HEAD before the documentation commit: `6abf95ea9918df3bf7f0a58e0eaa5235266803d1`
- Historical pre-merge `main`: `3f66b1c37127d7cec8b0db9616cde29b163cc3ae` (Stage 30B.1 post-merge documentation checkpoint).
- Historical Stage 30B.1 merge: `f714c1aea9353b7aca9bbbc052f1df429115b504`, [PR #3](https://github.com/gnhbsc30-source/barbershop_crm/pull/3), regular merge with **405 passed, 0 failed** post-merge on 2026-10-22.
- Historical implementation/remediation HEAD: `24edf454379d142d9816131a83783b4c4e93ff32`; documentation/PR head: `97dc75a1db73838576e46969371a4896e57697e8`; source branch: `feature/stage-30b1-auth-foundation` (retained). All six feature commits are ancestors of `main`; the merge tree exactly matches the reviewed PR head.
- Historical pre-merge `main`: `2936be4013aa2b5c6440442ce49afec8eb3effcb` (Stage 29 final documentation checkpoint).
- Stage 29 historical merge: `d6b4866461bab2ea13dd8a001b3101136110c26a`, PR #2: https://github.com/gnhbsc30-source/barbershop_crm/pull/2; post-merge verification was **167 passed, 0 failed**.
- Historical source branch: `feature/stage-29-alternative-discovery`, retained locally and remotely.
- Historical implementation HEAD: `6091baf8caea0aa005bba4e7271b285368da162d`; reviewed documentation/PR head: `47bdcea7f9fcf90832264ed652d35bb88d682a5f`.
- Historical pre-merge `main`: `5846451000e8dc2ef75cb9605c63613295ef353e` (Stage 28 baseline plus documentation).
- GitHub: https://github.com/gnhbsc30-source/barbershop_crm
- Local and remote `main` matched at merge verification, with a clean working tree. Git history records the subsequent documentation-only checkpoint commit.

## 3. What Has Been Completed

### Database foundation
- SQLite database.
- Canonical schema is `app/db/schema.sql`.
- Multi-tenant root entity is `businesses`.
- Foreign keys are enabled.
- Tenant isolation is represented in the schema with `business_id` and composite foreign keys where appropriate.
- Current architecture intentionally uses one canonical schema file; migrations are not introduced until they are actually justified.

### Database connection layer
- `app/db/database.py` owns SQLite connection creation and schema initialization.
- Repositories receive an existing `sqlite3.Connection`.
- Repositories do not create connections.
- Repositories do not commit or rollback.
- The caller/service owns the transaction boundary.

### Customer Domain
- Customer repository exists.
- Customer service exists.
- Customer-specific exceptions exist.
- Repository tests and service tests are green.

### Appointment Repository
- Appointment creation and appointment-item creation are performed as one repository operation.
- `create_appointment()` accepts appointment data plus a list of appointment items.
- There is intentionally no separate public appointment-item creation function.
- Repository does not commit/rollback.
- `get_staff()` provides tenant-scoped staff lookup.
- `get_active_staff_for_service()` returns active staff configured for a service.
- `get_services_by_ids()` returns active services belonging to a business.
- `get_staff_service()` returns staff-specific service configuration, including NULL overrides when no override is configured.
- Dedicated repository tests verify correct retrieval, tenant isolation, active/inactive behavior, empty service lists, staff-specific overrides, and preservation of NULL overrides.

### Scheduling Repository
- Scheduling repository provides the persistence operations required by deterministic availability evaluation.
- Current functions:
  - `get_business_working_hours()`
  - `get_staff_working_hours()`
  - `get_schedule_breaks()`
  - `get_schedule_blocks()`
  - `get_staff_appointments()`
  - `get_business_settings()`
- Repository responsibilities are limited to retrieving schedule and booking-state data.
- It does not decide final availability, calculate booking duration/price, create appointments, or own business rules.
- Scheduling Repository tests cover retrieval, isolation, missing schedule rows, ordered breaks, business-wide/staff-specific blocks, overlap behavior, cancelled appointment exclusion, and settings isolation.

### Availability Engine
- `app/services/availability.py` contains the deterministic `AvailabilityEngine`.
- The engine is the shared availability component for future UI and Chat booking flows.
- It does not create appointments.
- It calculates service duration using service defaults and staff-specific overrides.
- It supports multiple services in one appointment.
- It validates staff/service compatibility.
- It evaluates:
  - business working hours
  - staff working hours
  - breaks
  - business-wide schedule blocks
  - staff-specific schedule blocks
  - existing non-cancelled appointments
  - service duration
  - staff-service compatibility
- It uses interval-overlap semantics rather than requiring identical appointment start times.
- It supports `SPECIFIC` staff selection.
- It supports `ANY` staff selection, including deterministic `AUTO` selection and `CHOICE` availability behavior as currently implemented.
- It builds real free windows rather than treating a fixed time grid as a hard availability constraint.
- A cancelled appointment does not block availability.
- The engine rejects invalid, past, or otherwise unsupported requests according to its current contract.
- Booking-window enforcement remains outside the Availability Engine. AppointmentService enforces it before the initial availability check; AlternativeDiscoveryService enforces it before searching. Stage 29 ranking/search orchestration is separate from the engine.

### Availability Testing
Dedicated Availability Engine tests cover:
- default service duration
- staff-specific duration override
- fitting inside working hours
- closed business days
- staff not working
- breaks
- staff-specific blocks
- business-wide blocks
- overlapping appointments
- cancelled appointments not blocking
- unsupported services
- multiple-service duration
- `ANY` + `AUTO`
- `ANY` with no available staff
- `ANY` + `CHOICE`
- no eligible staff
- unknown service
- invalid datetime
- past datetime
- empty service list
- invalid staff selection
- free-window behavior after an existing appointment
- absence of a fixed hard time grid

### Appointment Service
- `app/services/appointments.py` is the business orchestration layer for booking.
- It validates customer, staff, service, tenant scope, active staff status, staff-service compatibility, and input date/time.
- It resolves staff-service duration/price overrides, falling back independently to service defaults.
- It calculates `end_datetime`, total duration and total price on the server.
- It checks deterministic availability before the critical section and once more inside it.
- It enforces tenant-scoped booking policy before the initial availability check:
  - `booking_window_months`
  - `minimum_booking_notice_minutes`
  - calendar-month booking windows with month-end clamping
  - inclusive policy boundaries
  - `PAST_DATETIME`, `MINIMUM_BOOKING_NOTICE_VIOLATION`, and `BOOKING_WINDOW_EXCEEDED` errors
- The DB-layer `transaction()` context owns SQLite locking/commit/rollback; the service contains no SQLite command and repositories still do not commit or rollback.
- `ANY + CHOICE` is discovery only and cannot create a booking. `ANY + AUTO` needs the explicit `allow_auto_assign=True` delegation flag.
- Appointment and item snapshots are created atomically; items preserve service name, duration, and price snapshots.

Historical milestones and current verification:
- **Stage 27 Appointment Service completed and reviewed.**
- Stage 27 reviewed baseline: 75 tests passed at `7bc845c1c44d4d5ef9bd10b6ebd355a84e87a735`.
- **Stage 28 — Booking Window + Minimum Booking Notice completed, reviewed, merged into `main`, and verified.**
- Stage 28 merge: `9c52973266e2d681be1d97201caf016e42de4c8b`; 85 tests passed at that milestone.
- Availability tests use a reusable future-Monday helper rather than brittle hardcoded dates.
- **Availability suite: 23 passed**
- **Stage 29 historical full suite: 167 passed, 0 failed**
- **Stage 29 implemented, reviewed, merged into `main` through PR #2, and verified** at `d6b4866461bab2ea13dd8a001b3101136110c26a`.

### Stage 29 — Alternative Discovery and Selection Execution
- `app/services/alternatives.py` owns SPECIFIC-staff discovery separately from AppointmentService. `requested_staff_id=None` is explicitly unsupported.
- Requested staff must exist in the tenant and be active. Valid but service-incompatible requested staff does not block discovery for other staff eligible for all requested services. Invalid/inactive services fail; no eligible staff yields an empty result.
- Original request validation rejects `tzinfo is not None` with `INVALID_DATETIME`, matching AppointmentService. It then applies `PAST_DATETIME`, `MINIMUM_BOOKING_NOTICE_VIOLATION`, and `BOOKING_WINDOW_EXCEEDED`, in that order, with inclusive allowed boundaries.
- Search starts on the requested date, including earlier same-day times still legal under minimum notice, and searches forward through the earlier of requested date + search window and the booking-window boundary.
- Existing AvailabilityEngine eligibility and free-window builders are reused. Candidates include the real legal window start plus later interval-aligned starts only when the entire staff-specific duration fits.
- `get_business_settings()` includes `alternative_search_window_days` (default 7) and `booking_interval_minutes` (default 30). Both have positive-value schema checks. Missing settings rows remain allowed; discovery applies fallbacks 3 months / 0 notice minutes / 7 search days / 30 interval minutes. There is no settings-write API.
- Four priority groups/reason codes: SAME_STAFF_SAME_DAY, OTHER_STAFF_SAME_DAY, SAME_STAFF_OTHER_DAY, OTHER_STAFF_OTHER_DAY. Sorting uses priority, date distance, clock-time distance, alignment, staff ID, and start time. Deduplication uses `(staff_id, start_datetime)` and rejects conflicting business truth.
- `AlternativeSearchResult` retains discovery data; `AlternativeDiscoveryResponse` adds `search_id`. IDs such as `option_001` are assigned after ranking/deduplication. All results are returned (`has_more=False`); an empty result has `search_id=None` and creates no context.
- `app/services/alternative_selection.py` defines the store Protocol and MVP in-memory implementation. Trusted context stores business/service IDs, timestamps, and options containing only option ID, staff ID, and start datetime. It does not trust cached price, duration, end time, names, display fields, or ranking.
- Contexts have opaque UUID search IDs and a 15-minute server-clock TTL. Before `expires_at` is valid; at/after it is expired. Stored data uses frozen dataclasses/tuples to avoid input-list mutation.
- `app/services/alternative_selection_execution.py` accepts search ID, option ID, trusted customer ID, and optional notes. It claims the context and calls AppointmentService.book() with trusted context values and SPECIFIC staff, returning the real booking result.
- AppointmentService recalculates current price/duration/end time, validates customer/staff/services/policies, checks availability, and rechecks inside its existing short DB-layer transaction before atomic appointment/item creation.
- An RLock protects per-search claim/check/update in one store instance. Concurrent selection from the same search fails with `ALTERNATIVE_SELECTION_IN_PROGRESS`. Success expires the entire context; any booking failure releases the claim while preserving an otherwise unexpired context.
- Store errors remain `ALTERNATIVE_SEARCH_EXPIRED` / `ALTERNATIVE_OPTION_NOT_FOUND`. Stale time/availability/staff/service booking failures map to `SELECTED_ALTERNATIVE_NO_LONGER_AVAILABLE`; `CUSTOMER_NOT_FOUND` remains unchanged. No fallback option is selected automatically.
- Discovery writes no business data; its only added side effect is ephemeral context creation. No slot reservation/hold exists. Presentation/Chat will own conversational messages; those integrations are not implemented.

### Stage 29 Final Audit
- Reviewed verdict: **READY WITH NON-BLOCKING NOTES**. Audit baseline: 163 passing tests at `ef8fdd4ebf50735c43a4e91e202c1072e9fb3d60`.
- Follow-up fix: aware discovery requests now fail deterministically with `INVALID_DATETIME`; UTC and positive/negative offsets are tested alongside naive requests. Historical feature verification: **167 passed** at `6091baf8caea0aa005bba4e7271b285368da162d`.
- Post-merge verification: **167 passed, 0 failed** on `main` at `d6b4866461bab2ea13dd8a001b3101136110c26a`. The regular Merge Commit preserves all approved feature commits; the audit's development/MVP limitations still apply.
- Remaining notes: integer-type settings hardening, lazy expired-context cleanup, duplicated but currently consistent booking-policy checks, and additional regression scenarios for unexpected failures, concurrent independent searches, expiry during booking, and configuration changes between discovery/selection.

### Stage 30B.1 — Local Authentication & Development Foundation (merged and verified)
- `app/services/authentication.py` owns immutable Principal/identity validation and credential functions, not session/rate-limit/HTTP state. OWNER maps to an active OWNER `users` record; CUSTOMER maps through active `customer_accounts` to an active same-tenant customer. Both require an active business. Subjects are namespaced (`user:<id>` / `customer_account:<id>`); CUSTOMER is not a staff role.
- Server-provisioned references, not caller role/business/customer IDs, select trusted identity. Tenant-scoped repository reads remain persistence-only. Protected requests freshly validate account, business, role/customer binding, selector and credential fingerprint; mismatches invalidate the session.
- Access codes have a random public selector and 256-bit random secret. Strict parsing, generic credential failures and unknown-selector dummy verification accompany Argon2id hashing (19 MiB, time cost 2, parallelism 1, 16-byte salt, 32-byte hash). Fingerprints are SHA-256 of the exact stored hash verified at login, preventing silent adoption of replacement credentials.
- Separate `app/core/auth_sessions.py` and `app/core/auth_rate_limit.py` own locked in-memory state. Sessions have one-hour absolute expiry (at/after expiry is invalid), digest-only token keys, independent CSRF tokens and default live capacity 1024. Successful login replaces the presented existing session; failed login preserves it. Logout invalidates only the authenticated session.
- Limits are five admitted attempts per selector/five minutes and twenty globally/minute, including successes. Malformed/unknown selectors count before expensive verification; state is bounded and rejected attempts do not extend windows. Login body buffering is capped at 4096 bytes.
- `app/dev_data.py` explicitly provisions one synthetic business, OWNER, CUSTOMER, two staff, two services, assignments, schedules and settings using the existing schema. Recognized reruns preserve data/appointments and do not regenerate credentials. Unknown/incomplete datasets fail closed without reset.
- Manual terminal-confirmed rotation targets an existing provisioned identity, generates a new secret and conditionally replaces its hash inside a short DB-layer transaction. Other business records are untouched; old sessions fail at subsequent fingerprint revalidation. Interrupted post-commit secret delivery requires another explicit rotation, never fallback credentials.
- Dedicated `data/dev/barbershop.db` and private `fixture-manifest.json` are runtime-only and ignored. Directory/file permissions are checked (0700/0600); the manifest contains references/fixture metadata, no raw codes/hashes. Database and manifest are not a single atomic resource: partial provisioning requires explicit recovery and is never automatically repaired/reset.
- `app/api/auth.py` exposes only `POST /api/v1/auth/dev-session`, `GET /api/v1/auth/me`, and `DELETE /api/v1/auth/session`. Login/me return trusted principal, expiry and CSRF token; the session token is cookie-only. Cookies are host-only, HttpOnly, SameSite=Strict, Path=/, one-hour Max-Age, with the explicit local-HTTP `Secure=False` exception.
- Login requires exact same Origin, `X-CSRF-Protection: 1` and JSON. Logout requires exact same Origin and a session-bound `X-CSRF-Token`. Host is exactly `127.0.0.1:8000`; clients must be loopback over HTTP. Duplicate security headers fail closed. No permissive CORS; responses are no-store and errors redact sensitive detail.
- `app/main.py` remains composition-only. SQLite authentication connections are created, used and closed in the same worker. Startup validates an already provisioned dataset, never seeds it. The supported `python -m app.dev_server` launcher binds 127.0.0.1:8000, one worker, no reload/proxy trust/access logs; public API docs are disabled.
- Audit remediation disables automatic slash redirects, keeps strict query rejection local to the three auth endpoints while shared auth accepts legitimate endpoint queries, and preserves framework headers such as 405 Allow without exposing exception details or relaxing no-store.

Six preserved feature commits (oldest first):
1. `75f3c9d371b2f7cd9c29757212dcfde6f04b45d3` — identity and credential foundation.
2. `507fe74a28ce356c38ca29a8ea985a526267d092` — sessions and rate limiting.
3. `d878fbf031f6c994fc30096bd3a19ca7c1037dce` — safe provisioning and credential rotation.
4. `f5c18ea3e7866eb77702279999cec9eb44ed4e6c` — local HTTP authentication integration; audit baseline 390 passed.
5. `24edf454379d142d9816131a83783b4c4e93ff32` — routing/query/header remediation; full regression 405 passed, focused HTTP/launcher 92 passed, diff check clean.
6. `97dc75a1db73838576e46969371a4896e57697e8` — reviewed three-document checkpoint and PR #3 head.

PR #3 merged at `f714c1aea9353b7aca9bbbc052f1df429115b504`. Post-merge verification on 2026-10-22 confirmed both parents, all six feature ancestors, an unchanged reviewed feature tree, and 405 passing tests. No tracked runtime database, provisioning manifest or credential files were found; the tracked-source secret-pattern scan found no obvious credential literals.

Stage 30B.1 made no schema or Stage 27–29 scheduling changes. Customer booking HTTP and search ownership arrived in Stage 30B.2.

### Stage 30B.2 — Customer Booking API (merged and verified on `main`)

All routes below are under `/api/v1/customer`.

| Endpoint | Capability |
| --- | --- |
| `GET /services` | Active services for the authenticated business |
| `GET /staff?service_id=…` | Eligible staff and ordered service quotes |
| `POST /booking-searches` | Availability preview and optional SPECIFIC-staff alternatives |
| `POST /appointments` | Direct, explicitly confirmed SPECIFIC-staff booking |
| `POST /booking-searches/{search_id}/selection` | Booking from a trusted alternative |
| `GET /appointments` | Customer history with bounded keyset pagination and optional status filter |
| `GET /appointments/{appointment_id}` | Customer-scoped appointment detail |

- Every route revalidates CUSTOMER identity. The principal supplies tenant and customer scope. Every POST requires session-bound CSRF under the existing local Host/Origin and cookie protections.
- Confirmation compares ordered services, item prices and durations, totals, and ILS exactly. Valid stored numeric prices use `Decimal(str(value))` and integer cents. HTTP uses two-decimal strings. Unsupported types and precision fail without rounding. Any quote change requires renewed confirmation.
- Direct and alternative bookings go through AppointmentService. Inside the existing write transaction, it re-resolves configuration, compares confirmation before inserts, reapplies policy, checks the exact interval for availability, and writes the appointment and items atomically. Existing callers may omit confirmation.
- Search ownership binds subject, business, customer and session before the Stage 29 atomic claim. Context TTL is 15 minutes. Limits are five live contexts or reservations per session and 128 globally, with one concurrent computation per session and two globally. Admission preserves valid claimed contexts. ANY is preview-only.
- History reads stored booked service names, prices and durations in a consistent snapshot. Catalog changes leave those booked item snapshots intact.
- Both booking paths prepare and render the HTTP 201 response and Location inside the write transaction. A preparation failure rolls back. After commit, alternative cleanup failures are logged generically and success is preserved. Failed context expiry leaves the claim closed; cleanup is lazy and has no cross-resource crash atomicity. Delivery after commit can still be interrupted.

### Stage 30B.3 — Owner Calendar & Basic Appointment Management (merged and verified on `main`)

All routes below use `/api/v1/owner`.

| Endpoint | Capability |
| --- | --- |
| `GET /appointments` | Tenant calendar with optional staff filter and keyset pagination |
| `GET /appointments/{appointment_id}` | Tenant-scoped appointment detail and ETag |
| `GET /customers` | Active customer picker with bounded name-prefix or exact-phone lookup |
| `GET /booking-options` | Active services and eligible staff with ordered quotes when filtered |
| `POST /appointment-quotes` | Non-reserving SPECIFIC-staff availability and confirmation terms |
| `POST /appointments` | Exact-confirmed booking for an existing customer or a new GUEST |
| `PATCH /appointments/{appointment_id}` | Conditional staff/date/time move for a future BOOKED appointment |

- All routes require fresh OWNER authorization. Tenant scope comes from the principal. Every POST and PATCH requires session-bound CSRF and rejects duplicate JSON members.
- The calendar uses half-open ranges up to 31 days and scope-bound keyset cursors ordered by start and appointment ID. It includes historical appointments for inactive staff and batches booked items inside one read snapshot. Calendar rows show customer names. Phone appears only in the customer picker and detail.
- Exact ILS confirmation is revalidated with booking policy and availability under the write lock. Existing customers must be active. GUEST creation, exact tenant phone duplicate checks, appointment and item writes, and rendering HTTP 201, Location and ETag share one transaction. Failure rolls back all writes. Guests have no account or credentials and persist across a development restart. Seed and account validation still fail closed.
- Moves require a strong ETag in If-Match. Actual moves advance the persisted revision monotonically, check the exact interval with only the moved appointment excluded, and preserve booked service names, durations, prices and totals. Inactive booked services block moves. A valid no-op keeps the revision. Invalid or exhausted revisions fail with a sanitized configuration error.
- The final audit verified rollback at write and response-preparation boundaries, concurrent booking and edits, conditional revisions, tenant isolation and development restart behavior. See ADR-045 through ADR-047.

### Repository Skills — PR #6 merged and statically verified

[PR #6](https://github.com/gnhbsc30-source/barbershop_crm/pull/6) merged at
`01324e212b52ebc0482212dfa427eaee6c7cf378`. The two-parent merge preserves
source commit `1d3ba314071e3b68a24c50222525012c1dff4573`.

- [barbershop-ui-design](../.agents/skills/barbershop-ui-design/SKILL.md) adapts Anthropic frontend-design for Classic Barbershop styling, Hebrew RTL and accessible booking and calendar flows. [Upstream provenance](../.agents/skills/barbershop-ui-design/PROVENANCE.md)
- [barbershop-security-review](../.agents/skills/barbershop-security-review/SKILL.md) combines the OpenAI security-best-practices and security-threat-model methods for tenant, identity and booking boundaries. [Upstream provenance](../.agents/skills/barbershop-security-review/PROVENANCE.md)
- Both preserve the upstream Apache 2.0 license text and pinned revisions. The bundled validator and local link checks passed. [AGENTS.md](../AGENTS.md) routes skill use and points to the existing STOP rule.
- Runtime discovery and explicit and implicit activation are **UNVERIFIED**. The installed app-server failed to initialize with `Operation not permitted (os error 1)` before it could list or load Skills. Synthetic checks used direct reads of the skill files.
- Post-merge application regression: **632 passed, 0 failed**. Application code, schema and runtime dependencies are unchanged. That checkpoint preceded Stage 30B.4A implementation.

### Deferred capabilities and production limitations
- SQLite remains temporary; no production DB migration or persistent migration infrastructure. Schema changes do not upgrade existing databases automatically.
- In-memory selection storage/claims are single-process and require the same store instance. Multi-worker deployment needs shared atomic storage; there is no restart durability or atomic transaction spanning booking and context consumption.
- Scheduling uses naive business-local datetimes and requires an Asia/Jerusalem scheduling clock. Timezone conversion and DST hardening remain deferred.
- Settings integer-type enforcement needs hardening: SQLite affinity plus `> 0` checks can still accept fractional/text values.
- Expired-context memory cleanup is lazy. Discovery is unpaginated. The local admission limits bound search counts and concurrent computations; production resource hardening remains deferred.
- Development authentication, customer resource authorization and session-bound search ownership are on `main`.
- Sessions/rate limits and selection contexts are single-process, non-durable state; restart loses state. Production/shared atomic storage, HTTPS/secure-cookie deployment and production identity management remain deferred. The supported local launcher, not arbitrary ASGI invocation, is the deployment contract.
- Stored Argon2 work-factor bounds, slow-body/concurrent-request resource hardening, safe unexpected-error diagnostics, and additional logout/rotation races remain non-blocking hardening notes. No retroactive cancellation of already-authorized in-flight requests is guaranteed.
- Deferred capabilities include ANY Alternative Discovery, cancellation, status changes, customer rescheduling, service replacement, repricing, account linking, frontend and AI/Chat.
- A move between calendar page requests can shift a row across the cursor. A network disconnection after commit can interrupt response delivery.

## 4. Important Architecture Decisions

### Source of truth
Database + deterministic Python business logic are the source of truth.

### AI boundary
The LLM is an interface/NLU layer only.
It may interpret natural language and return structured data.
It must not decide security, availability, pricing, duration, tenant access, or database truth.

### Transaction ownership
Repository = persistence operations.
Service = business rules + transaction boundary.
This prevents hidden commits and keeps multi-step operations atomic.

### Appointment vs Appointment Item
An appointment is the whole booking.
An appointment item is one service inside that booking.

The service layer calculates duration and price from business/staff configuration. User/LLM supplied duration or price is never trusted as authoritative.

### Availability
Availability is a deterministic domain component shared by UI and Chat.
It evaluates real scheduling constraints and does not create appointments.

### Booking interval
A configured booking interval is a preferred start-time/display rule, not a hard legality constraint.
When real appointments create boundaries at non-grid times, legal availability may begin at those actual boundaries. The engine must not create artificial unavailable gaps merely to force starts onto a fixed grid.

### Waitlist
Planned product rule; no waitlist execution/notification flow is implemented:
A cancellation should not silently auto-book another customer.
Eligible waitlist customers can receive an offer/notification and must confirm.

### Cancellation
Planned product rule; cancellation execution is not implemented:
Cancellation changes appointment status to `CANCELLED`; appointments are not deleted.
The schema includes cancellation-policy data, but cancellation execution/API, cutoffs, owner override permissions and final status-transition rules are not implemented or newly decided here.

### Price changes
`appointment_items.price` is the appointment's bound/current price.
Historical product direction (repricing/notification flow is not implemented or a finalized Stage 30 contract): appointments more than one week away may receive the new price and customer notification; appointments within one week retain the old price. Final booking/rescheduling repricing policy still requires approval.

### MVP owner editing boundary
Approved scope is staff/date/time only. Services, customer identity, manual price and notes changes are excluded from MVP rescheduling. Stage 30B.3 implements this boundary on `main`. Cancellation, broader rescheduling policies and owner overrides remain deferred.

### Tenant isolation
Every tenant-scoped operation must be authorized and scoped by `business_id`.
Client input and AI output are never sufficient authorization.

## 5. Product Direction

Product is a SaaS for barbershops, primarily for independent owners/head barbers with staff.

Core goal:
- Reduce administrative work.
- Save time.
- Make the day's schedule immediately understandable.
- Especially reduce WhatsApp appointment coordination.

Not a marketplace.

MVP direction includes:
- tenant/business
- owner/staff roles
- auth/authz
- CRM
- registered + guest customers
- customer linking/merge foundation
- appointments/calendar
- services, duration, pricing
- working hours/breaks/days off
- booking window up to 3 months
- customer booking
- barber/walk-in booking
- edit/move/cancel
- basic statuses
- waitlist foundation
- history
- dashboard/revenue foundation
- customer AI
- owner read-oriented AI
- AI security/confirmation architecture
- notification architecture

## 6. Working Method

The workflow is:

1. Understand current implementation.
2. Explain relevant technical concepts.
3. Compare implementation to product requirements.
4. Decide: KEEP / REFACTOR / REPLACE / REMOVE / BUILD.
5. Make the smallest appropriate change.
6. Run tests.
7. Verify regressions.
8. Record important architectural decisions.
9. Update the context files when a meaningful checkpoint is reached.
10. Stop and let the user decide whether to continue.

The user is the person who changes the project files unless they explicitly authorize me to create/edit a project artifact.

## 7. Context Recovery Protocol

At the start of a new session:
1. Read `PROJECT_STATE.md`.
2. Read `ARCHITECTURE_DECISIONS.md`.
3. If the current conversation is missing important history, consult `CONVERSATION_CONTEXT.txt`.
4. Compare the checkpoint against the current project/ZIP if one is provided.
5. Do not assume the checkpoint is newer than the actual code.
6. If code and checkpoint disagree, stop and reconcile the discrepancy before implementation.

## 8. Update Triggers

The context files should be reviewed/updated when:
- a milestone is completed
- a test suite changes materially
- an architecture decision changes
- a file/module responsibility changes
- an important product decision is finalized
- a bug reveals a reusable architectural lesson
- a new domain is completed
- the next step changes
- a long conversation reaches a meaningful checkpoint
- context appears at risk of becoming ambiguous

The assistant should proactively tell the user:
**"This is a good checkpoint; we should update the context files before continuing."**

The assistant must not silently modify the user's project.

## 9. Open Decisions

Still unresolved unless explicitly changed later:
- exact dashboard layout
- onboarding UX
- production customer authentication/onboarding (local development uses explicitly provisioned access codes)
- guest-to-registered linking/merge flow
- waitlist UX
- manager conflict warning UX
- duration-change behavior when conflicts arise
- "any available barber" selection behavior beyond the currently implemented deterministic availability behavior
- multi-person booking UX
- Google Calendar synchronization
- WhatsApp provider
- notification templates/consent
- payment/invoice architecture
- analytics/KPIs
- AI permission/confirmation matrix
- owner vs staff permission matrix
- first action/landing experience on app open
- presentation/truncation of ranked alternatives and ANY discovery semantics beyond the implemented SPECIFIC contract
- timezone handling strategy for all scheduling flows
- cancellation cutoffs/status transitions, rescheduling policy, owner overrides and final repricing behavior

## 10. Checkpoint and Next Milestone

Stage 30B.3 post-merge verification is complete. ADR-045 through ADR-047 record the approved OWNER authorization, guest booking and conditional-edit contracts. Stage 30B.4A was accepted and merged via PR #7. See ADR-048 and ADR-049.

### Guest booking from a personal barber link (development-only)

- With no active session, a personal barber link offers booking without registration. Select one or more services and a real free slot, review the exact price and duration, then actively confirm with a name and contact phone.
- The URL resolves the business and barber on the server. The existing booking engine validates exact terms, booking policy and conflicting writes. A new guest and its appointment are saved in the same transaction; a typed phone is not verified and cannot attach a booking to an existing account. Separate guests can share a phone until verified linking is designed.
- In the same browser tab, a lost or interrupted response can be checked even after reload. The temporary identifier does not contain contact details. Closing/clearing the tab can lose access to that check; neither the identifier nor the public link authorizes appointment history or management.
- No production sign-up, phone verification, guest-to-account linking, messaging, deployment, or real customer data is included. The post-booking screen explains the benefit of an account without pretending sign-up is available. The development-only anonymous rate limit is not a production abuse control.

### Optional guest claim and registration (opt-in synthetic development only)

- To exercise onboarding, set `BARBERSHOP_DEV_REGISTRATION_SLUG` to a slug mapped to the provisioned synthetic owner's business before starting the existing loopback launcher. Unset means no invitations, simulator, signup, or sign-in for the additional synthetic identities; ordinary guest and seeded accounts are unchanged. Do not enable it on a deployed service or on real data.
- A successful guest booking in that fixture offers optional signup, existing-account association, or a skip. The booking transaction creates a separate, initially one-use invitation for that appointment (24 hours); the public barber link, phone number, and existing receipt recovery identifier are not invitations. The key is held only in the open checkout UI and the database retains its hash. A recovered receipt after response loss still confirms the appointment but does not reissue the invitation. Contact the salon if the invitation, access to the contact, or original confirmation is missing.
- The demo verifies the contact entered at booking using the explicit synthetic code screen, not a real SMS provider. Codes expire after five minutes or an earlier invitation expiry; resend and failed verification are bounded. No real phone is marked verified. Refreshing or closing the signup screen can discard the in-memory invitation and demo credentials.
- After a customer uses a valid invitation and challenge, the server associates only that appointment with the existing or newly created customer in one database transaction. It preserves the guest, the appointment ID, status, quote and scheduling, and bumps the mutation revision. Existing account history remains the authority; no merge of other matching phones occurs. Safe repeat for the same proven account does not add another appointment or profile. Existing owner, staff, login and mutation authorization rules remain.
- Demo access codes use the existing credential verification/session path. Only synthetic new accounts with a claim provenance record are allowed alongside the pinned manifest; other unexpected fixture identity additions remain invalid. The onboarding controls do not represent production identity, delivery, credential lifecycle, or deployment readiness.
- If the demo signup commits but its automatic sign-in response is interrupted, the same open tab rechecks the current server session against the exact account issued by signup. The code and appointment history are offered only after that account is verified; otherwise the retry stays available only while signed out, and an unrelated verified identity clears the pending code.
- Optional demo sign-in checks the latest browser identity after signup, serializes app sign-ins across tabs where supported, and asks the server to leave any presented session cookie untouched. Without cross-tab locking, there is no automatic sign-in; a signed-out user can explicitly retry.
