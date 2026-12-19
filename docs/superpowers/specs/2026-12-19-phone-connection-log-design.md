# Phone connection log — design

Date: 2026-12-19 · Requested by Ahmed

## Why

On 18 Dec the bank phone's QNB SMS from 11:33 to 15:31 reached Relay together
at 15:34, and nobody could say whether the phone had been cut off from the
server in that window. The server only keeps `devices.last_seen_at` (moved at
most once a minute) and the last silence over an hour (`health.gap`, replaced
by the next one). The 18 Dec silence, if any, was already overwritten.

Ahmed wants every phone's contacts with the server kept with their time, so
that "the phone was disconnected" can be told apart from "connected, but no
SMS came". Each disconnection should also send a notification. A fix may be
included only when the data confirms the cause: never a list of things to try.

## Goals

- Store every phone's contacts with the server, with their times, for 30 days.
- Show them in the portal on the **bank SMS page**, behind a button that opens
  a popup (Ahmed's choice). Nothing goes on the devices page.
- Find each disconnection (gap) in a day, with its cause when the phone's report
  shows it.
- Send a notification for each gap that ended, through the existing alerts
  (dashboard plus one email). Include a phone fix only when the cause is
  confirmed.

## Non-goals

- No change to the Android apps. The phone already checks in every 15 minutes
  and on every upload.
- Per-SMS delivery timing and the "late SMS" alert belong to the SMS delay
  thread (branch `sms-delay-trace`). This work doesn't touch those files.
- No daily-report section.

## Anti-goals

- A fix that isn't proven by the phone's own flags.
- Night-time noise: a phone switched off after closing must not send a gap
  notification at night.

## Approaches

1. **Contact log table, gaps worked out on read (chosen).** Insert a row per
   contact (coalesced to one a minute, as `last_seen_at` already is), plus each
   heartbeat's health report. Gaps and causes are computed when the popup or
   alert asks. This keeps the raw history, so a past day can always be
   re-read, and it answers questions like "was it connected at 13:24?".
2. **Store only gaps, when a silence ends.** Small, but it isn't "every
   contact". It also can't answer a question that a gap rule didn't foresee,
   and a wrong threshold loses history for good.
3. **Read it from server request logs.** The request log has no device id and
   isn't kept, and the portal can't read it.

## Design

### Data
New table `device_contacts` (TenantScoped, BranchFiltered like `devices` if
`devices` is): `id`, `device_id` (FK devices), `at` (timestamptz), `kind`
(`request` | `heartbeat`), `app_version` (nullable), `report` (JSON, nullable:
the heartbeat's health report as received, minus `gap`), `delete_after`.
Index `(device_id, at)`. Alembic migration `0039_device_contacts.py`.

- `AgentRepository.contact()`: when it moves `last_seen_at`, also insert a
  `request` row at `now`.
- `AgentRepository.save_health()`: always insert a `heartbeat` row with the
  report. Heartbeats arrive every 15 minutes, so they aren't coalesced.
- Retention: 30 days (`delete_after = at + 30 days`), deleted by the existing
  `purge-expired-events` command.

### Gaps (domain, pure function)
`connection_gaps(contacts, day, threshold, zone)`. A gap is two consecutive
contacts further apart than `threshold`: 30 minutes for an SMS phone (two
missed check-ins, as `alerts.SMS_PHONE_QUIET` and the bank SMS page's badge
already use) and 60 minutes for a cashier phone (`alerts.QUIET`). A gap still
open at the time of reading runs to now and is marked open.

Cause: take the first heartbeat report at or after the gap's end (within 20
minutes) and run `phone_health.gap_reason(report, start, end, threshold=...)`.
`gap_reason` gets an optional threshold, defaulting to today's one hour, so the
current behaviour is unchanged. The result is `phone_off`, `force_stopped`,
`app_killed` (with Android's detail) or `no_internet`. With no report, the
cause is `unknown`.

Fixes (`relay.domain.phone_fixes.confirmed_fixes(report)`, from the SMS
delay thread, taken as-is: this branch carries that commit's two files
unchanged, `src/relay/domain/phone_fixes.py` and `tests/test_phone_fixes.py`,
so whichever PR merges second merges cleanly):
- `app_killed` or `force_stopped`: battery and background fixes
  (`battery_optimized`, `background_restricted`, `battery_saver_on`,
  `standby_restricted`) when the report's flags confirm them.
- Any cause: `sms_permission_off` and `notification_access_off` when flagged,
  since they stop collection on their own.
- `phone_off`, `no_internet` and `unknown`: the cause only, no fix. Nothing in
  the report proves a setting to change.
- Fixes only for SMS phones. The wording names Relay Bank SMS, so cashier
  phones get the cause only.

### API
`GET /api/v1/bank-sms/connection?device_id=<id>&day=YYYY-MM-DD` (default: today
in the receipt timezone). Under `/api/v1/bank-sms`, so the bank SMS page's
permission covers it. Returns:
`{device_id, device_name, day, threshold_minutes, contacts, first_at, last_at,
gaps: [{from, to, minutes, open, cause, detail, fixes: [{cause, en, ar}]}]}`.

### Portal
On the bank SMS page, a "Connection log" button next to the phone status badges
opens a Radix dialog (the same pattern as `shiftBar.tsx`). It shows:
- a phone picker (all phones, the bank phone first) and a day picker (default:
  today);
- the number of contacts, the first and last contact, and a 24-hour strip with
  the gaps in red;
- a list of the gaps, each with from–to, duration, the cause in Arabic or
  English, and the confirmed fix when there is one.

The dialog lives in its own file (`frontend/src/connectionLog.tsx`). The page
gets only the button, to keep merges with the SMS delay thread's
`bankSms.tsx` edits small.

### Notification
New alert kind `phone_gap` in `alerts.current_alerts`, added next to the
`silent_phone` block (the SMS delay thread adds its block at the end, so the
two don't clash). It fires for each gap that ended today whose part inside
working hours (`WORK_STARTS`–`WORK_ENDS`, today 9–23) is at least the threshold.
Gaps are clipped to working hours for the alert only: a phone switched off at
23:30 and back at 09:10 sends nothing, and one back at 09:40 is reported from
09:00 to 09:40. The popup shows every gap unclipped, night ones included. The
alert stays listed for 2 hours after the gap ended. Key:
`phone_gap:{device}:{gap_start}`, so it is emailed once. A long silence
therefore gives two emails: `silent_phone` while it lasts, then `phone_gap`
once the phone is back, carrying the cause and fix that only the phone's next
report can give. `describe()` says: "<phone> was not connected from X to Y
(<cause>)", followed by the confirmed fix when there is one. A silence that is
still going stays the existing `silent_phone` alert.

## Calls made without Ahmed (check these)
- Night gaps are clipped to working hours for the alert, not for the popup.
- An ended gap stays on the dashboard for 2 hours, and a long silence sends two
  emails (silent, then back with cause).
- No fix for `no_internet` or `phone_off`, and none for cashier phones.

## Left to the builder
- Exact names, i18n keys and Arabic and English wording, following existing
  files.
- Whether to show the strip as CSS blocks or SVG.
- Test layout, following `tests/test_alerts*.py` and the frontend's vitest
  files.
