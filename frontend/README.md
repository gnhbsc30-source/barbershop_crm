# Local Barbershop Web app

From the repository root, run `npm ci --prefix frontend` and
`npm --prefix frontend run build`. Use the existing synthetic development data
and start `python -m app.dev_server` with `TZ=Asia/Jerusalem` and a server-side
`BARBERSHOP_DEV_SLUGS` JSON mapping. For a synthetic business with ID 1, set
`BARBERSHOP_DEV_SLUGS='{"demo":1}'` and open
[the local demo](http://127.0.0.1:8000/b/demo). An unset mapping leaves the
existing API usable without public business URLs. Access-code login is for the
local development fixture only.

## Full regression gate

From the repository root, with Python 3.12, Node 24 and a free loopback port
`127.0.0.1:8000`:

```sh
python -m pip install -r requirements-test.txt
npm ci --prefix frontend
python -m playwright install --only-shell chromium
python scripts/quality_gate.py
```

On a Linux runner without browser system libraries, add `--with-deps` to
the browser installation. The full gate runs Python, TypeScript, frontend
unit tests, the build and every `tests/browser_*.py` file. It uses the
business timezone, requires the web foundation, owner calendar and owner setup browser
suites, and requires passing cases from every discovered browser file.
It rejects skipped/empty pytest reports, including an unavailable real
launcher. Plain `python -m pytest -q` remains a quick
server-only run. Browser tests use isolated synthetic data, some with real
FastAPI through Playwright interception and the launcher smoke on port 8000.

GitHub Actions: workflow **Quality gate**, job **Full regression suite**
(pull requests and pushes to `main`, no deploy and no secrets). Once the job
has run successfully on GitHub, making it mandatory is a separate repository
ruleset/branch-protection step: require **Full regression suite** for `main`
with GitHub Actions as the source. The workflow alone does not block merges.

The OWNER calendar is at `/b/demo/owner/calendar`. Use the synthetic OWNER
access code for the demo, not real customer or staff information.


### OWNER setup and first opening

The owner editor is at `/b/demo/owner/setup`. To exercise a closed
first-booking demo, add `BARBERSHOP_DEV_SETUP_SLUG=demo` to the normal
development launcher command with the pre-provisioned `demo` tenant.
Operators should not set this on an existing active salon. Without the
opt-in, existing salons stay open. Once a first-opening draft is saved,
the state survives a restart. Save and reload the draft, explicitly open
bookings, and use the separate synthetic customer account to place a
booking. After another restart, sign in again (sessions are in memory)
and verify the booking in customer history and the owner calendar.

### Optional synthetic staff account

For a **new, isolated development dataset only**, use the same guarded setup
as the owner/customer demo and append `--with-staff`:

```sh
ENVIRONMENT=development DATABASE_PATH=/path/to/isolated/dev/barbershop.db \
  python -m app.dev_data --database /path/to/isolated/dev/barbershop.db provision --with-staff
```

Keep the issued access codes private. With that same database configured and
`BARBERSHOP_DEV_SLUGS='{"demo":1}'`, start the supported local launcher and open
`http://127.0.0.1:8000/b/demo/staff/calendar`. The staff view is read only.
Existing datasets are never upgraded or reset by this flag.

### Personal barber booking links

The owner calendar lists copyable personal links for team members. A link is
tenant scoped, e.g. `/b/demo/book/barber/2`; its non-secret staff-record ID is
stable when a display name changes. A link for a missing, inactive or
non-bookable barber is unavailable, and never silently selects someone else.
Only the selected barber's public display name and booking ID are available
before sign-in. Signed-in customers see only that barber's eligible services
and slots, with alternatives for that barber provided by the existing ranking
engine. They may explicitly return to general booking to use another barber.
Availability, quotes, CSRF, account checks and booking writes remain under the
existing contracts. This stage does not enable guest booking or publishing.
