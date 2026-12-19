# Phone Connection Log Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep every phone's contacts with the server for 30 days, show each day's disconnections in a popup on the bank SMS page, and alert once per ended disconnection, with a phone fix only when the phone's report confirms it.

**Architecture:** A new `device_contacts` table is written by `AgentRepository.contact()` and `save_health()`. A pure function turns a phone's contacts into gaps, with cause and confirmed fixes. The popup's API and a new `phone_gap` alert both read through it.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, PostgreSQL RLS, pytest; React + TypeScript, Radix Dialog, vitest.

**Spec:** `docs/superpowers/specs/2026-12-19-phone-connection-log-design.md`

## Global Constraints

- Retention 30 days: `delete_after = at + 30 days`, removed by `purge-expired-events`.
- Gap threshold: 30 minutes for an SMS phone (its configuration has SMS on), 60 minutes otherwise.
- The cause comes from the first heartbeat report at or after the gap's end, within 20 minutes. With none, the cause is `unknown`.
- Fixes come only from `relay.domain.phone_fixes.confirmed_fixes`, and only for SMS phones:
  - battery and background fixes only when the cause is `app_killed` or `force_stopped`;
  - `sms_permission_off` and `notification_access_off` with any cause;
  - no fix for `phone_off`, `no_internet` or `unknown`.
- Alert: kind `phone_gap`, key `phone_gap:{device_id}:{gap start ISO}`. It covers gaps that ended today whose part inside 9–23 local time is at least the threshold. The alert reports the clipped span and stays listed 2 hours after the gap ended. The popup never clips.
- Don't edit the SMS delay thread's files beyond what's listed below. In `alerts.py`, put the new block right after the `silent_phone` loop, and the new `describe` branch right after the `silent_phone` branches. `bankSms.tsx` gets only the button.
- Copy `src/relay/domain/phone_fixes.py` and `tests/test_phone_fixes.py` byte for byte from commit `47b4a04` (branch `sms-delay-trace`).
- black 26.5.1, ruff and mypy must be clean. Frontend: `npm test`, `npm run lint` and `npm run build` must pass.

## Review Focus

1. A phone with no contact at all that day, or never seen: the API returns `contacts: 0` and one open gap from day start (or from the last contact before the day) to now or day end. Nothing crashes. *(Task 2 test)*
2. A gap crossing midnight appears on both days' popups. The alert is keyed by the gap's start, so it is emailed once. *(Task 2 and Task 4 tests)*
3. A report missing the flags, or no report at all (older app): cause `unknown` or the bare `gap_reason` result, and no fix. *(Task 2 test)*
4. A coalesced `request` row and a `heartbeat` row at the same second create no fake gap: sort by `at` and measure only between distinct times. *(Task 2 test)*
5. A future day, a day older than 30 days, or another company's or an unknown device: an empty result for days, and 404 for the device. Never a 500. *(Task 3 test)*

---

### Task 1: Contact rows are stored and expire

**Files:**
- Create: `migrations/versions/0039_device_contacts.py` (revision `"0039"`, down `"0038"`, `TABLES = ("device_contacts",)`, creates the table, then the RLS block copied from 0027 for Postgres only)
- Modify: `src/relay/infrastructure/agent_models.py` (new `DeviceContactRow(TenantScoped, Base)`)
- Modify: `src/relay/infrastructure/agent_repository.py` (`contact`, `save_health`, new `contacts_between`)
- Modify: `src/relay/infrastructure/row_security.py` (`"device_contacts"` added to `TENANT_TABLES`, sorted)
- Modify: the purge used by `purge-expired-events` (the repository method that deletes expired `raw_events`, or a sibling in `AgentRepository` called from the same command in `cli.py`)
- Modify: `tests/test_tenancy.py` (`"0039_device_contacts"` added to the migration names in `test_row_security_covers_every_company_table`)
- Test: `tests/test_device_contacts.py`

**Interfaces:**
- Produces: `DeviceContactRow` with columns `id: UUID`, `device_id: UUID` (FK `devices.id`), `at: datetime` (tz), `kind: str` (`"request"` | `"heartbeat"`), `app_version: str | None`, `report: dict | None` (JSON), `delete_after: datetime`. Index `ix_device_contacts_device_at (device_id, at)`.
- Produces: `AgentRepository.contacts_between(device_id: UUID, start: datetime, end: datetime) -> list[tuple[datetime, dict[str, Any] | None]]`, giving `(at, report)` sorted by `at`, inclusive of `start`, exclusive of `end`.

- [ ] **Step 1: Write the failing tests** in `tests/test_device_contacts.py`, using the provisioning helpers from `tests/test_events.py` and the device heartbeat endpoint:
  - `test_a_heartbeat_is_stored_with_its_report`: one heartbeat with health `{"battery_percent": 80}` gives one `heartbeat` row whose `report["battery_percent"] == 80` and no `"gap"` key.
  - `test_requests_are_coalesced_to_one_a_minute`: two authenticated requests 5 s apart give one `request` row. With `last_seen_at` moved back 2 minutes, a third request adds a second row.
  - `test_contacts_expire_after_30_days`: a row with `at = now - 31 days` and `delete_after` in the past is gone after the purge command's call, and today's row stays.
- [ ] **Step 2: Run** `pytest tests/test_device_contacts.py tests/test_tenancy.py -q`. Expect the three new tests to FAIL (no table) and the tenancy test to FAIL until the migration lists the table.
- [ ] **Step 3: Implement** the model, migration and RLS list. In `contact()`, add a `request` row when `last_seen_at` moves. In `save_health()`, always add a `heartbeat` row with the report minus `"gap"`. Add `contacts_between` and the purge.
- [ ] **Step 4: Run** the same command. Expect PASS. Then run `pytest tests/test_migrations.py -q`. Expect PASS.
- [ ] **Step 5: Commit** "Store every phone contact with the server for 30 days".

### Task 2: Gaps, causes and confirmed fixes

**Files:**
- Create: `src/relay/domain/phone_fixes.py`, `tests/test_phone_fixes.py` (copied, see Global Constraints)
- Modify: `src/relay/infrastructure/phone_health.py`: `gap_reason(report, previous, now, threshold: timedelta = GAP)`. Existing callers are unchanged.
- Create: `src/relay/infrastructure/connection_log.py`
- Test: `tests/test_connection_log.py`

**Interfaces:**
- Consumes: `contacts_between` output shape `(at, report)` from Task 1; `confirmed_fixes(state) -> list[PhoneFix]`.
- Produces:
  - `SMS_THRESHOLD = timedelta(minutes=30)`, `PHONE_THRESHOLD = timedelta(hours=1)`, `REPORT_WINDOW = timedelta(minutes=20)`.
  - `@dataclass(frozen=True, slots=True) class Gap: start: datetime; end: datetime; open: bool; cause: str; detail: str | None; fixes: tuple[PhoneFix, ...]`
  - `connection_gaps(contacts: Sequence[tuple[datetime, dict[str, Any] | None]], start: datetime, end: datetime, threshold: timedelta, sms_phone: bool, now: datetime) -> list[Gap]`. `contacts` may begin before `start` and run up to `end + REPORT_WINDOW`. The result is the gaps overlapping `[start, end)`, unclipped. A trailing silence that reaches `min(end, now)` and is at least `threshold` long is `open=True`, with `end = min(end, now)` and cause `unknown`.
  - `working_part(gap: Gap, zone: ZoneInfo, starts: int = 9, ends: int = 23) -> tuple[datetime, datetime] | None`: the gap clipped to working hours on the local day of its end, or `None` when no part of it falls inside them. The caller compares the clipped length with the threshold.

- [ ] **Step 1: Write the failing tests** (table-driven, literal datetimes on 2026-12-18, Cairo, UTC+2):
  - Contacts every 15 min from 09:00 to 11:30, then nothing until 15:34, then every 15 min. SMS phone, threshold 30 min. Result: one gap 11:30→15:34, not open.
  - The same contacts with a `heartbeat` report at 15:34 holding `exits: [{"at": "<13:00>", "reason": "battery_saving"}]` and `battery_unrestricted: False` → cause `app_killed`, detail `battery_saving`, fixes == (`battery_optimized`,).
  - The same, but the report has no `exits`, no boot change and `battery_unrestricted: False` → cause `no_internet` and `fixes == ()`.
  - The same report with `sms_allowed: False` → cause `no_internet` and fixes == (`sms_permission_off`,).
  - The same as the battery case but `sms_phone=False` → cause `app_killed` and `fixes == ()`.
  - No report within 20 min of the gap's end → cause `unknown`.
  - A `request` and a `heartbeat` at the same second 10 min apart from neighbours → no gap.
  - No contacts at all, window 00:00–24:00, now 12:00 → one gap 00:00→12:00, `open=True`.
  - Last contact on 17 Dec at 23:00 and the next on 18 Dec at 01:00 (cashier phone, 60 min): the window 18 Dec contains the gap 23:00→01:00, and so does the window 17 Dec.
  - `working_part`: a gap from 23:30 (17 Dec) to 09:40 gives (09:00, 09:40). A gap from 23:30 to 09:10 gives (09:00, 09:10). A gap from 02:00 to 05:00 gives `None`.
  - `gap_reason(..., threshold=timedelta(minutes=30))` returns a reason for a 40-min silence. With the default it returns `None` (one hour, as today).
- [ ] **Step 2: Run** `pytest tests/test_connection_log.py tests/test_phone_fixes.py tests/test_phone_health.py -q`. Expect the new ones to FAIL on import.
- [ ] **Step 3: Implement** `connection_gaps` and `working_part`, and add the `threshold` parameter. Fix filtering follows Global Constraints, in `confirmed_fixes` order.
- [ ] **Step 4: Run** the same command. Expect PASS.
- [ ] **Step 5: Commit** "Work out a phone's disconnections, their cause and confirmed fixes".

### Task 3: Connection API for the bank SMS page

**Files:**
- Modify: `src/relay/presentation/routes/sms_verification.py` (new route), plus a small service method where that router's service lives (`SmsVerificationService`, or a function in `connection_log.py` reached through the route's session).
- Test: `tests/test_connection_api.py`

**Interfaces:**
- Consumes: `contacts_between`, `connection_gaps`, the SMS-phone flag (the device's configuration SMS enabled, the same source as `operations_repository` `sms_enabled`).
- Produces: `GET /api/v1/bank-sms/connection?device_id=<uuid>&day=YYYY-MM-DD` (`day` defaults to today in `receipt_timezone`). The path sits under `/api/v1/bank-sms`, so the existing `page.bank_sms` read rule covers it. JSON:
  `{"device_id": str, "device_name": str, "day": "YYYY-MM-DD", "sms_phone": bool, "threshold_minutes": int, "contacts": int, "first_at": str|null, "last_at": str|null, "gaps": [{"from": str, "to": str, "minutes": int, "open": bool, "cause": str, "detail": str|null, "fixes": [{"cause": str, "en": str, "ar": str}]}]}`. Times are ISO with offset. `contacts` counts the rows inside the day.

- [ ] **Step 1: Write the failing tests:**
  - `test_connection_log_lists_the_days_gaps`: a provisioned SMS phone with rows inserted at 09:00, 09:15 and 12:00 on a fixed past day → `contacts == 3`, `threshold_minutes == 30`, one gap `minutes == 165`.
  - `test_connection_log_needs_the_bank_sms_page`: a reader without `page.bank_sms` gets 403.
  - `test_unknown_device_is_404` and `test_a_day_with_no_rows_is_empty_not_an_error` (40 days ago → `contacts == 0`, status 200).
- [ ] **Step 2: Run** `pytest tests/test_connection_api.py -q`. Expect FAIL (404 route).
- [ ] **Step 3: Implement** the route and service. Fetch rows from `day start - 1 day` to `day end + REPORT_WINDOW`.
- [ ] **Step 4: Run** the same command. Expect PASS.
- [ ] **Step 5: Commit** "Bank SMS page reads a phone's connection log".

### Task 4: `phone_gap` alert

**Files:**
- Modify: `src/relay/infrastructure/alerts.py` (`current_alerts` block after the `silent_phone` loop, a `describe` branch, a `render_email` section)
- Test: `tests/test_alerts_phone_gap.py`

**Interfaces:**
- Consumes: `connection_gaps`, `working_part`, the thresholds, `contacts_between`, or a direct `select` on `DeviceContactRow` inside the alert's session.
- Produces: an alert dict `{"key": "phone_gap:{device_id}:{start iso}", "kind": "phone_gap", "device": name, "since": <clipped start iso>, "until": <clipped end iso>, "cause": str, "detail": str|None, "fixes": [{"cause","en","ar"}]}`.

- [ ] **Step 1: Write the failing tests:**
  - An SMS phone back at 15:34 after silence from 11:30, today, now 16:00 → one `phone_gap` with since 11:30 and until 15:34.
  - At 17:35, more than 2 hours after the end → no `phone_gap`.
  - A phone off from 23:30 to 09:10 → none. From 23:30 to 09:40 → since 09:00.
  - `describe()` for the battery case contains the phone name, both times and the fix's `en` text. For `no_internet`, it contains no "On the phone" fix text.
  - `render_email([...phone_gap...])` contains the device name.
- [ ] **Step 2: Run** `pytest tests/test_alerts_phone_gap.py -q`. Expect FAIL.
- [ ] **Step 3: Implement**, following the existing alert dict and email section style.
- [ ] **Step 4: Run** `pytest tests/test_alerts_phone_gap.py tests/test_alerts_sms_waiting.py tests/test_alerts_old_app.py -q`. Expect PASS.
- [ ] **Step 5: Commit** "Alert once per phone disconnection, with a fix only when confirmed".

### Task 5: Popup on the bank SMS page

**Files:**
- Create: `frontend/src/connectionLog.tsx` (`export function ConnectionLog({ token, phones }: { token: string; phones: { id: string; name: string; sms: boolean }[] })`: a trigger button plus a Radix dialog in the `shiftBar.tsx` pattern)
- Modify: `frontend/src/bankSms.tsx` (render `<ConnectionLog …/>` inside the `PageHeading` actions next to the badges, and nothing else)
- Modify: `frontend/src/i18n/en.ts` and `ar.ts` (new `connectionLog` block), and `frontend/src/types.ts` (the API response type)
- Test: `frontend/src/connectionLog.test.tsx`

**Interfaces:**
- Consumes: the Task 3 endpoint.
- Produces: the button label "Connection log" / "سجل الاتصال". In the dialog:
  - a phone `<select>` (SMS phones first) and a date input (default today, Cairo);
  - contacts, first and last contact;
  - a 24-hour strip with gaps in red;
  - a gap list with from–to, minutes, the cause label and each fix's `ar` or `en` text by locale.

  Cause labels: `phone_off`, `force_stopped`, `app_killed`, `no_internet`, `unknown`.

- [ ] **Step 1: Write the failing test:** mock the fetch to return one gap with a fix, open the dialog with a click, and expect the cause label, "11:30" and the fix text. A day with `contacts: 0` shows the empty message.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/connectionLog.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test && npm run lint && npm run build`. Expect PASS.
- [ ] **Step 5: Commit** "Connection log popup on the bank SMS page".

### Final verification
- [ ] `black --check src tests && ruff check src tests && mypy src`, and the full `pytest -q` (the frontend-shell test needs `npm run build` first).
