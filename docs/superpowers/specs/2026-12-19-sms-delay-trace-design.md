# Bank SMS delay trace — design

Approved by Ahmed on 2026-12-19 (project thread "Log bank SMS delay causes on phones").

## Intent

A QNB SMS stamped 12:44 on 18 Dec reached the server at 15:34. Nobody could
say why without the phone in hand. Every bank SMS (and InstaPay notification)
should carry when each stage happened and, for any stage that took long, why —
so a delay explains itself on the server.

## Goals

- Record per SMS: SMS-centre time, time it reached the phone, time the app
  captured it and how (live receiver, inbox catch-up, notification listener),
  each failed upload attempt with its cause, and when the request that got
  through left the phone. Server receive time is already stored.
- With each, the phone's state: screen, network (type, validated), Doze /
  light Doze, battery saver, battery-optimisation exemption, background
  restriction, standby bucket, process start, boot time, and the app's recent
  process exits (Android's reason) for SMS caught late from the inbox.
- Server stores this with the event and splits the delay into stages
  (to_phone, to_app, to_send, to_server), each with seconds and reasons.
- Bank SMS page shows "late by …" on any SMS over 2 minutes; opening it shows
  the stages and reasons. Old events still split into "on the phone" and
  "sending" from the existing captured_at.

## Non-goals / anti-goals

- No message content in the trace: times, flags and Android names only.
- A bad or unknown trace never costs an SMS: the server drops the trace, not
  the event; the app never fails an upload because of the trace.
- Retries must not be refused as conflicts: the trace stays outside the
  content hash and size check of the event.

## Constraints

- The server compares the content hash of a re-sent event id; a changed
  envelope is a conflict → the trace is a separate optional `delivery` key,
  excluded from the hash.
- An older server rejects unknown envelope keys (`invalid_envelope`). Deploy
  the server first; the app also falls back: on `invalid_envelope` for an
  event sent with a trace, it keeps the event queued and resends it without
  traces for six hours.
- Request body limit 16 KB, app batch cap 14 KB: the batch estimator counts
  the trace's real size. Trace ≤ 3 KB.
- No Android SDK in the dev container: Android code is verified by CI.

## Approaches

1. **Trace in a separate `delivery` key, stored in event metadata, explained
   at read time (chosen).** Smallest change, keeps raw facts, the explanation
   can improve without new data.
2. Separate delivery-events table with one row per stage. Cleaner queries,
   but a migration, a new endpoint and more phone traffic for a diagnostic.
3. Extend the 15-minute heartbeat only. No per-SMS link; can't say why *this*
   SMS was late.

## Shape

App: `CaptureTrace` (source, trigger, sms-centre time, phone-received time,
last inbox check, phone state, exits) saved encrypted with the event; failed
attempts saved in a new outbox table (no content). At upload the controller
adds queued_at, attempts, attempt count, sent_at and phone state at send.

Server: `relay.domain.delivery.parse_delivery` (sanitise) and `explain`
(stages + reasons); `parse_submission` accepts optional `delivery`; ingestion
stores it as `metadata.delivery`; `/bank-sms` rows carry `delay`.

Left to the builder: reason wording in the portal, exact layout of the detail.
