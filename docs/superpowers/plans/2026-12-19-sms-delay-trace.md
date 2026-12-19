# Bank SMS delay trace Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every bank SMS carries when each stage happened and why a slow stage was slow, stored on the server and shown on the Bank SMS page.

**Architecture:** The Android app builds a `CaptureTrace` at capture, stores failed attempts per event in the outbox, and sends a `delivery` object beside each event. The server sanitises it into `metadata.delivery` (outside the content hash) and explains the delay at read time in `/bank-sms`.

**Tech Stack:** Kotlin (Android, kotlinx.serialization, SQLite, WorkManager), Python 3.12 (FastAPI, SQLAlchemy, pytest), React + TypeScript (Vite, vitest).

**Spec:** `docs/superpowers/specs/2026-12-19-sms-delay-trace-design.md`

## Global Constraints

- No message content in the trace: times, flags, Android names only.
- A bad trace never costs an SMS: server drops the trace, not the event.
- `delivery` is excluded from the event's content hash and its 8192-byte size check; trace ≤ 3072 bytes.
- Slow stage threshold: 120 seconds.
- App fallback: on `invalid_envelope` for an event sent with a trace, keep it queued and send without traces for 6 hours.
- Batch request stays ≤ 14 KB (app) / 16 KB (server).
- Stages are named `to_phone`, `to_app`, `to_send`, `to_server`.

## Review Focus

- Same event re-sent with a different trace (attempt count grew) → `duplicate`, never `event_id_conflict`. Test in Task 1.
- Garbage `delivery` (string, huge, unknown keys, bad times) → event accepted, trace dropped or trimmed. Test in Task 1.
- Old outbox rows (no `delivery` key in ciphertext) still decode after the app update. Test in Task 4.
- Old server refusing the new key → event stays queued and goes again without trace. Test in Task 5.
- Events stored before this change (no `metadata.delivery`) still get a two-stage split in `/bank-sms`. Test in Task 2.

---

### Task 1: Server accepts and stores the trace

**Files:**
- Create: `src/relay/domain/delivery.py` (`parse_delivery`)
- Modify: `src/relay/domain/events.py`, `src/relay/application/events.py`
- Test: `tests/test_delivery_trace.py`

**Interfaces:**
- Produces: `parse_delivery(raw: JsonValue) -> dict[str, JsonValue] | None`; `EventSubmission.delivery: dict[str, JsonValue] | None = None`; stored as `RawEvent.metadata["delivery"]`.

- [ ] Write failing tests: `test_delivery_stored_in_metadata`, `test_delivery_not_part_of_hash` (same event, two different traces → second is `duplicate`), `test_bad_delivery_dropped_event_kept` (string / 5 KB / bad time → accepted, no `delivery` in metadata), `test_unknown_keys_trimmed`.
- [ ] Run `pytest tests/test_delivery_trace.py` → FAIL.
- [ ] `parse_submission` accepts optional `delivery`; hash and size are computed on the envelope without it; `parse_delivery` sanitises.
- [ ] Ingestion puts the sanitised trace into metadata.
- [ ] Tests pass; existing `tests/test_events*` still pass. Commit.

### Task 2: Server explains the delay in `/bank-sms`

**Files:**
- Modify: `src/relay/domain/delivery.py` (`explain`), `src/relay/application/sms_verification_ports.py`, `src/relay/infrastructure/sms_verification_repository.py`, `src/relay/application/sms_verification.py`
- Test: `tests/test_delivery_trace.py`

**Interfaces:**
- Produces: `explain(occurred_at, captured_at, received_at, delivery) -> {"total_seconds", "late", "slowest", "source", "stages": [{"stage","from","to","seconds","reasons"}]}`; `BankSms.captured_at`, `BankSms.received_at`, `BankSms.delivery`; row key `delay`.

- [ ] Failing tests: QNB-like case (12:44 centre, inbox capture 15:30 after app exit `low_memory`, sent 15:33) → `slowest == "to_app"`, reasons include `caught_from_inbox`, `app_closed_low_memory`; failed attempts case → `to_send` with `failed_attempts_3`, `upload_no_network`; no trace → two stages, `no_delivery_record` when slow; fast SMS → `late False`, no reasons.
- [ ] Implement; `/bank-sms` rows carry `delay`. Tests pass. Commit.

### Task 3: Portal shows late SMS and why

**Files:**
- Modify: `frontend/src/bankSms.tsx`, i18n messages (ar + en), styles
- Test: existing frontend test file for Bank SMS

- [ ] Failing test: a row with `delay.late` shows "late by 2h 50m" and, opened, each stage with its reasons in words.
- [ ] Implement badge + expandable detail; reason codes mapped to words in both languages, unknown code shown as is.
- [ ] `npm test`, `npm run build`, lint pass. Commit.

### Task 4: App records the capture trace

**Files:**
- Create: `android/app/src/main/java/com/relay/agent/domain/Delivery.kt` (`PhoneState`, `AppExit`, `CaptureTrace`, `UploadAttempt`, `Delivery`), `data/PhoneStateReader.kt`, `data/DeliveryCodec.kt`
- Modify: `domain/Events.kt` (`GenericEvent.trace`, `GenericEvent.delivery`, `OutboxEntry.queuedAt/attempts/attemptCount`), `data/EventCodec.kt`, `application/SmsCollector.kt`, `data/SmsReceiver.kt`, `data/SmsInbox.kt` (phone-received = DATE, centre = DATE_SENT), `RelayApplication.kt`, `data/InstaPayNotificationListener.kt`
- Test: `EventCodecTest.kt`, `SmsCollectorTest.kt`, `DeliveryCodecTest.kt`

- [ ] Failing tests: codec round-trips a trace; decodes an old payload without `delivery`; collector attaches the trace it is given (`source`, `trigger`, times).
- [ ] Implement; receiver passes `live/receiver` with phone-received = now; inbox catch-up passes `inbox/<trigger>` with last-check time and exits since the SMS; listener passes `notification/listener`. Commit.

### Task 5: App records attempts and sends the delivery

**Files:**
- Modify: `domain/Events.kt` (`EventOutbox.recordAttempt`), `data/EncryptedSqliteOutbox.kt` (DB v2, table `outbox_attempts`), `application/AgentController.kt`, `data/HttpRelayApi.kt`
- Test: `AgentControllerTest.kt`, `EventUploaderTest.kt`, `HttpRelayApiTest.kt`

- [ ] Failing tests: retryable failure records an attempt with its result; the next upload sends `attempts`, `attempt_count`, `queued_at`, `sent_at`; `invalid_envelope` on a traced event keeps it queued and the next batch has no `delivery`; HTTP body has `delivery` beside each event.
- [ ] Implement; estimator adds the trace's real size. CI (`ktlintCheck testFullDebugUnitTest lint… assemble…`) green. Commit, open PR.

### Task 6: Notification for each late SMS, with a confirmed fix (added 2026-12-19 by Ahmed)

**Files:**
- Create: `src/relay/domain/phone_fixes.py` (shared with the connection-gap PR)
- Modify: `src/relay/infrastructure/alerts.py` (kind `late_sms`: block at end of `current_alerts`, branch before final return of `describe`, section at end of `render_email`)
- Test: `tests/test_phone_fixes.py`, `tests/test_delivery_trace.py`

**Interfaces:**
- Produces: `PhoneFix(cause: str, en: str, ar: str)`; `confirmed_fixes(state: Mapping[str, Any]) -> list[PhoneFix]` reading health keys (`battery_unrestricted`, `background_restricted`, `power_save`, `standby_bucket`, `sms_allowed`, `instapay_allowed`) and delivery keys (`unrestricted`, `bucket`).
- Rule (Ahmed): a fix only when a logged flag confirms the cause; otherwise the notification states the delay and its stage, no advice, never a checklist.

- [ ] Failing tests: each flag → its fix; flags fine or missing → `[]`; late SMS today → one `late_sms` alert with stage and fixes from the capture/send state; fast SMS → none.
- [ ] Implement; email line and dashboard. Commit.
