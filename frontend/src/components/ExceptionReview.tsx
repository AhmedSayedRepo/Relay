import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, query } from "../api";
import type { EvidenceFirst, FieldResolution } from "../evidence";
import { evidenceFirst } from "../evidence";
import { useI18n } from "../i18n";
import type { Page, Transaction } from "../types";
import { useConfirm, useToast } from "./Feedback";
import { Bidi, StatusBadge } from "./Product";

export function ExceptionSummary({ receipt }: { receipt: Transaction }) {
  const { messages: m } = useI18n(); const evidence = evidenceFirst(receipt);
  if (!evidence) return <StatusBadge value="NEEDS_REVIEW" />;
  return <div><StatusBadge value={evidence.state} /><p className="hint">{m.exceptions.count.replace("{count}", String(evidence.blocking_fields.length))}</p>{evidence.blocking_fields.map((name) => <span className="badge warning" key={name}>{(m.exceptions.fields as Record<string, string>)[name] || name}</span>)}</div>;
}

const DIGITS: Record<string, string> = { "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4", "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9", "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4", "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9", "٫": ".", "٬": "" };
/** A typed correction in the form the server accepts (Arabic digits and
 * thousands commas allowed), or null with the field's own message. */
function cleanValue(field: string, typed: string): string | null {
  const value = typed.trim().replace(/[٠-٩۰-۹٫٬]/g, (c) => DIGITS[c] ?? c);
  if (field === "amount") { const amount = value.replace(/[,\s]/g, ""); return /^[0-9]{1,16}(\.[0-9]{1,2})?$/.test(amount) && Number(amount) > 0 ? amount : null; }
  if (field === "currency") return /^[A-Za-z]{3}$/.test(value) ? value.toUpperCase() : null;
  if (field === "date") return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : null;
  if (field === "time") return /^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$/.test(value) ? value : null;
  if (field === "reference_number") { const ref = value.replace(/[\s-]/g, ""); return /^[A-Za-z0-9]{8,40}$/.test(ref) ? ref : null; }
  return value || null;
}
const INPUT_TYPE: Record<string, string> = { date: "date", time: "time" };

/** The one value the machine suggests for a field, if its readings agree. */
function suggestion(resolution?: FieldResolution): string {
  const unique = [...new Set((resolution?.candidates || []).map((candidate) => candidate.normalized_value || candidate.value))];
  return unique.length === 1 ? unique[0] : "";
}

function FieldCard({ resolution, field, busy, submit, focus, flag = false }: { resolution?: FieldResolution; field: string; busy: boolean; submit: (field: string, action: "CONFIRM" | "CORRECT" | "UNAVAILABLE", value: string | null) => void; focus: (polygon: number[][]) => void; flag?: boolean }) {
  const { messages: m } = useI18n(); const [selected, setSelected] = useState(""); const [correcting, setCorrecting] = useState(false); const [value, setValue] = useState(""); const [invalid, setInvalid] = useState("");
  const candidates = resolution?.candidates || []; const unique = [...new Set(candidates.map((candidate) => candidate.normalized_value || candidate.value))]; const suggested = suggestion(resolution) || selected;
  const label = (m.exceptions.fields as Record<string, string>)[field] || field;
  if (resolution?.reason === "operator_unavailable") return <article className="exception-field decided"><h3>{label}</h3><p className="status" role="status">{m.exceptions.markedUnavailable}</p>
    <div className="exception-actions"><button type="button" disabled={busy} onClick={() => setCorrecting(!correcting)}>{m.exceptions.enterValue}</button></div>
    {correcting && <form onSubmit={(event) => { event.preventDefault(); const clean = cleanValue(field, value); if (clean === null) setInvalid((m.exceptions.invalid as Record<string, string>)[field] || m.exceptions.invalid.other); else { setInvalid(""); submit(field, "CORRECT", clean); } }}><label>{m.exceptions.corrected} {label}<input type={INPUT_TYPE[field] || "text"} inputMode={field === "amount" ? "decimal" : undefined} value={value} maxLength={160} onChange={(event) => { setValue(event.target.value); setInvalid(""); }} required /></label><button disabled={busy || !value.trim()} type="submit">{m.exceptions.save}</button>{invalid && <p role="alert" className="status error">{invalid}</p>}</form>}
  </article>;
  return <article className={"exception-field" + (flag ? " needs-fix" : "")}><h3>{label}{flag && <span className="badge danger">{m.exceptions.needsFix}</span>}</h3><p className="hint">{resolution?.reason || m.exceptions.missing}</p>
    {candidates.length > 0 && <fieldset disabled={busy}><legend>{m.exceptions.candidates}</legend>{candidates.map((candidate, index) => <div className="candidate-evidence" key={index}>
      {unique.length > 1 ? <label><input type="radio" name={field} value={candidate.normalized_value || candidate.value} checked={selected === (candidate.normalized_value || candidate.value)} onChange={() => setSelected(candidate.normalized_value || candidate.value)} /><Bidi>{candidate.value}</Bidi></label> : <Bidi>{candidate.value}</Bidi>}
      <small>{candidate.source} · {candidate.adapter} {candidate.adapter_version} · <Bidi>{candidate.source_event_id || "—"}</Bidi></small><p>{candidate.original_text}</p>{candidate.original_polygon && <button type="button" onClick={() => focus(candidate.original_polygon || [])}>{m.exceptions.region}</button>}
    </div>)}</fieldset>}
    <div className="exception-actions"><button type="button" className="confirm-button" disabled={busy || !suggested} onClick={() => submit(field, "CONFIRM", suggested)}>{m.exceptions.confirm}</button><button type="button" disabled={busy} onClick={() => setCorrecting(!correcting)}>{m.detail.correct}</button><button type="button" disabled={busy} onClick={() => submit(field, "UNAVAILABLE", null)}>{m.exceptions.unavailable}</button></div>
    {!suggested && <p className="hint">{m.exceptions.noSuggestion}</p>}
    {correcting && <form onSubmit={(event) => { event.preventDefault(); const clean = cleanValue(field, value); if (clean === null) setInvalid((m.exceptions.invalid as Record<string, string>)[field] || m.exceptions.invalid.other); else { setInvalid(""); submit(field, "CORRECT", clean); } }}><label>{m.exceptions.corrected} {label}<input type={INPUT_TYPE[field] || "text"} inputMode={field === "amount" ? "decimal" : undefined} value={value} maxLength={160} onChange={(event) => { setValue(event.target.value); setInvalid(""); }} required /></label><button disabled={busy || !value.trim()} type="submit">{m.exceptions.save}</button>{invalid && <p role="alert" className="status error">{invalid}</p>}</form>}
  </article>;
}

/** The amount stays correctable while the receipt is in Review, even when it
 * is not blocking: the bank SMS with the corrected amount confirms the rest. */
function AmountFix({ amount, busy, submit }: { amount: string; busy: boolean; submit: (value: string) => void }) {
  const { messages: m } = useI18n(); const [open, setOpen] = useState(false); const [value, setValue] = useState(""); const [invalid, setInvalid] = useState("");
  return <article className="exception-field"><h3>{m.exceptions.fields.amount}</h3><p className="hint">{m.exceptions.amountFixHint.replace("{amount}", amount || "—")}</p>
    <div className="exception-actions"><button type="button" disabled={busy} onClick={() => setOpen(!open)}>{m.exceptions.amountFix}</button></div>
    {open && <form onSubmit={(event) => { event.preventDefault(); const clean = cleanValue("amount", value); if (clean === null) setInvalid(m.exceptions.invalid.amount); else { setInvalid(""); submit(clean); } }}><label>{m.exceptions.corrected} {m.exceptions.fields.amount}<input value={value} inputMode="decimal" maxLength={32} onChange={(event) => { setValue(event.target.value); setInvalid(""); }} required /></label><button disabled={busy || !value.trim()} type="submit">{m.exceptions.save}</button>{invalid && <p role="alert" className="status error">{invalid}</p>}</form>}
  </article>;
}

type Step = { action: "CONFIRM" | "CORRECT" | "UNAVAILABLE"; value: string | null };
// Left out when not read: only the amount and currency must have a value.
const DEFAULTABLE = ["reference_number", "date", "time"];
const NEXT_ORDER = ["in_progress", "ready", "duplicate", "missing"];
/** Every field still blocking was marked unavailable: nothing left to decide here. */
function allDecided(evidence: EvidenceFirst | null): boolean {
  return Boolean(evidence) && (evidence as EvidenceFirst).blocking_fields.every((name) => (evidence as EvidenceFirst).fields[name]?.reason === "operator_unavailable");
}
async function nextInQueue(token: string, current: string): Promise<string | null> {
  for (const category of NEXT_ORDER) {
    const page = await api<Page<Transaction>>("/review-queue" + query({ category, sort_direction: "asc", limit: 2 }), token);
    const found = Array.isArray(page?.items) ? page.items.find((item) => item.id !== current) : undefined;
    if (found) return String(found.id);
  }
  // Fallback when the categorized queue has nothing (or is unavailable).
  const fallback = await api<Transaction | null>("/receipts/next-exception", token);
  return fallback && fallback.id !== current ? String(fallback.id) : null;
}

export function ExceptionReview({ receipt, evidence, token, reload, focus }: { receipt: Transaction; evidence: EvidenceFirst; token: string; reload: () => void; focus: (polygon: number[][]) => void }) {
  const { messages: m, locale } = useI18n(); const navigate = useNavigate(); const [busy, setBusy] = useState(false); const [message, setMessage] = useState("");
  const pending = useRef<{ signature: string; id: string } | null>(null); const inFlight = useRef(false);
  // Fields that still stop the confirmation: shown, highlighted, to correct.
  const [needsFix, setNeedsFix] = useState<string[]>([]);
  const { confirm, dialog } = useConfirm(); const toast = useToast();
  // A real receipt rejected by mistake leaves its bank SMS unused: ask first.
  async function rejectAnyway() {
    let items: { amount: string; currency: string; at: string }[] = [];
    try { const found = await api<{ items?: typeof items }>(`/receipts/${receipt.id}/unused-sms`, token); items = Array.isArray(found?.items) ? found.items : []; } catch { return true; }
    if (items.length === 0) return true;
    const sms = items[0]; const tag = locale === "ar" ? "ar-EG" : "en-GB";
    const amount = Number(sms.amount).toLocaleString(tag, { minimumFractionDigits: 2 }) + " " + sms.currency;
    const time = new Date(sms.at).toLocaleTimeString(tag, { hour: "2-digit", minute: "2-digit", timeZone: "Africa/Cairo" });
    return confirm({ message: m.exceptions.unusedSmsWarning.replace("{amount}", amount).replace("{time}", time), confirm: m.feedback.rejectAnyway, cancel: m.feedback.keepIt, danger: true });
  }
  // Readers may touch a receipt a moment after it comes back to Review: fetch
  // its latest revision once and try again instead of asking for a refresh.
  const changed = (caught: unknown) => caught instanceof Error && caught.message.startsWith("Receipt changed");
  const known: Record<string, string> = { "An unreviewed historical reference must be adjudicated first.": m.exceptions.referenceWaits, ...(m.exceptions.serverErrors as Record<string, string>) };
  // Server refusals in the reader's language: invalid values by field, the
  // bank-SMS time check with its time, the rest from the list above.
  const INVALID: Record<string, string> = { "Invalid amount.": "amount", "Invalid currency.": "currency", "Invalid explicit date or time.": "time", "Invalid reference.": "reference_number", "Invalid explicit InstaPay reference.": "reference_number", "A bounded explicit value is required.": "other", "Invalid participant value.": "other" };
  const reason = (caught: unknown) => {
    if (!(caught instanceof Error) || !caught.message) return m.exceptions.failed;
    const text = caught.message; const field = INVALID[text]; const sms = /must match the bank SMS \(([^,)]+)/.exec(text);
    if (field) return (m.exceptions.invalid as Record<string, string>)[field];
    if (sms) return m.exceptions.smsMismatch.replace("{when}", sms[1]);
    return known[text] ?? (locale === "ar" ? m.exceptions.failed : text);
  };
  async function latest(): Promise<string | null> {
    try { const fresh = await api<Transaction>(`/transactions/${receipt.id}`, token); return typeof fresh?.updated_at === "string" ? fresh.updated_at : null; } catch { return null; }
  }
  async function submit(field: string | undefined, action: "CONFIRM" | "CORRECT" | "UNAVAILABLE" | "REJECT", value: string | null) {
    if (inFlight.current || typeof receipt.updated_at !== "string") return;
    if (action === "REJECT" && !(await rejectAnyway())) return;
    inFlight.current = true; setBusy(true); setMessage("");
    const payload = { expected_updated_at: receipt.updated_at, field, action, value }; const signature = JSON.stringify(payload);
    if (pending.current?.signature !== signature) pending.current = { signature, id: crypto.randomUUID() };
    const send = (id: string, expected: string) => api<Transaction>(`/receipts/${receipt.id}/exceptions`, token, { method: "POST", body: JSON.stringify({ command_id: id, ...payload, expected_updated_at: expected }) });
    try { let saved: Transaction; try { saved = await send(pending.current.id, receipt.updated_at); } catch (caught) { const fresh = changed(caught) ? await latest() : null; if (!fresh) throw caught; saved = await send(crypto.randomUUID(), fresh); } pending.current = null; const after = evidenceFirst(saved); const finished = after?.state === "REVIEW_FINALIZED" || action === "REJECT" || allDecided(after); toast(action === "REJECT" ? m.feedback.rejected : finished ? m.feedback.confirmed : field === "amount" && action === "CORRECT" ? m.exceptions.amountFixed : m.feedback.saved); if (finished) { const nextId = await nextInQueue(token, String(receipt.id)); if (nextId) navigate(`/transactions/${nextId}`); else { reload(); setMessage(m.exceptions.noNext); } } else reload(); }
    catch (caught) { inFlight.current = false; setBusy(false); setMessage(reason(caught)); }
  }
  // One click confirms the receipt: the amount must have a value (suggested
  // or corrected); the currency is the one read, else EGP; the date and time
  // are the bank SMS's when one identified the receipt, else the ones read;
  // a reference, date or time not read is left out (it no longer blocks).
  const open = evidence.blocking_fields.filter((name) => evidence.fields[name]?.reason !== "operator_unavailable");
  const smsCheck = (receipt.resolution_result as unknown as { sms_time_check?: { local?: unknown } } | null)?.sms_time_check;
  const smsLocal = typeof smsCheck?.local === "string" && smsCheck.local.length >= 16 ? smsCheck.local : "";
  const plan = open.map((name): readonly [string, Step] => {
    const read = suggestion(evidence.fields[name]);
    if (name === "amount") return [name, { action: "CONFIRM", value: read }];
    if (name === "currency") return [name, read ? { action: "CONFIRM", value: read } : { action: "CORRECT", value: "EGP" }];
    if (name === "classification") return [name, { action: "CONFIRM", value: "INSTAPAY_TRANSFER_RECEIPT" }];
    if (name === "layout") return [name, { action: "CONFIRM", value: "supported" }];
    if (smsLocal && (name === "date" || name === "time")) return [name, { action: "CORRECT", value: name === "date" ? smsLocal.slice(0, 10) : smsLocal.slice(11, 16) }];
    return [name, read ? { action: "CONFIRM", value: read } : { action: "UNAVAILABLE", value: null }];
  });
  const missing = plan.filter(([name, step]) => name === "amount" && !step.value).map(([name]) => (m.exceptions.fields as Record<string, string>)[name] || name);
  async function confirmAll() {
    if (inFlight.current || typeof receipt.updated_at !== "string" || !plan.length || missing.length) return;
    inFlight.current = true; setBusy(true); setMessage("");
    let updated: unknown = receipt.updated_at; let saved: Transaction | null = null;
    const post = async (field: string, step: Step) => {
      const body = (expected: unknown) => JSON.stringify({ command_id: crypto.randomUUID(), expected_updated_at: expected, field, action: step.action, value: step.value });
      try { return await api<Transaction>(`/receipts/${receipt.id}/exceptions`, token, { method: "POST", body: body(updated) }); }
      catch (caught) { const fresh = changed(caught) ? await latest() : null; if (!fresh) throw caught; return await api<Transaction>(`/receipts/${receipt.id}/exceptions`, token, { method: "POST", body: body(fresh) }); }
    };
    try {
      for (const [field, step] of plan) {
        try {
          try { saved = await post(field, step); }
          catch (caught) {
            // A reference, date or time read wrongly (or not matching the bank
            // SMS) is left out instead of stopping the confirmation.
            if (!DEFAULTABLE.includes(field) || step.action === "UNAVAILABLE") throw caught;
            saved = await post(field, { action: "UNAVAILABLE", value: null });
          }
        } catch (caught) { if (!changed(caught)) setNeedsFix((before) => before.includes(field) ? before : [...before, field]); throw caught; }
        updated = saved?.updated_at;
      }
      const after = evidenceFirst(saved as Transaction); toast(m.feedback.confirmed);
      if (after?.state === "REVIEW_FINALIZED" || allDecided(after)) { const nextId = await nextInQueue(token, String(receipt.id)); if (nextId) navigate(`/transactions/${nextId}`); else { reload(); setMessage(m.exceptions.noNext); } } else reload();
    } catch (caught) { inFlight.current = false; setBusy(false); setMessage(reason(caught)); }
  }
  async function next() {
    if (inFlight.current) return; inFlight.current = true; setBusy(true); setMessage(""); pending.current = null;
    try { const nextId = await nextInQueue(token, String(receipt.id)); if (nextId) navigate(`/transactions/${nextId}`); else { setMessage(m.exceptions.noNext); inFlight.current = false; setBusy(false); } }
    catch { setMessage(m.exceptions.failed); inFlight.current = false; setBusy(false); }
  }
  const resolved = Object.entries(evidence.fields).filter(([, field]) => field.state === "RESOLVED");
  return <article className="panel wide exception-review"><h2>{m.exceptions.title}</h2><StatusBadge value={evidence.state} /><p className="hint">{m.exceptions.safety}</p>{unreadable(receipt) && <p className="status">{m.exceptions.unreadable}</p>}{message && <p role="alert" className="status error">{message}</p>}
    {typeof receipt.updated_at !== "string" && <p role="alert">{m.exceptions.failed}</p>}
    {open.length > 0 && <div className="exception-actions decide-all"><button type="button" className="confirm-button" disabled={busy || typeof receipt.updated_at !== "string" || missing.length > 0} onClick={() => void confirmAll()}>{m.exceptions.confirmAll}</button><button type="button" className="danger-button" disabled={busy || typeof receipt.updated_at !== "string"} onClick={() => void submit(undefined, "REJECT", null)}>{m.exceptions.rejectReceipt}</button>{missing.length > 0 && <p className="hint">{m.exceptions.confirmAllNeeds.replace("{fields}", missing.join(locale === "ar" ? "، " : ", "))}</p>}</div>}
    {evidence.state === "NEEDS_REVIEW" && !evidence.blocking_fields.includes("amount") && <AmountFix amount={String(evidence.fields.amount?.value || "")} busy={busy || typeof receipt.updated_at !== "string"} submit={(value) => void submit("amount", "CORRECT", value)} />}
    {evidence.blocking_fields.length ? evidence.blocking_fields.filter((field) => field === "amount" || needsFix.includes(field)).map((field) => <FieldCard key={field} field={field} resolution={evidence.fields[field]} busy={busy || typeof receipt.updated_at !== "string"} submit={(name, action, value) => void submit(name, action, value)} focus={focus} flag={needsFix.includes(field) || (field === "amount" && missing.length > 0)} />) : <p role="status">{m.exceptions.complete}</p>}
    <details><summary>{m.exceptions.resolved}</summary><dl className="fact-list">{resolved.map(([name, field]) => <div key={name}><dt>{(m.exceptions.fields as Record<string, string>)[name] || name}</dt><dd><Bidi>{field.value || "—"}</Bidi></dd></div>)}</dl></details>
    <div className="exception-actions"><button type="button" disabled={busy || typeof receipt.updated_at !== "string"} onClick={() => void submit(undefined, "REJECT", null)}>{m.detail.reject}</button><button type="button" disabled={busy} onClick={() => void next()}>{m.common.next}</button></div>
  {dialog}</article>;
}

/** Nothing at all could be read from the image: a person types its details. */
function unreadable(receipt: Transaction): boolean {
  const machine = receipt.machine_result; const evidence = machine && typeof machine === "object" ? (machine as Record<string, unknown>).classification_evidence : null;
  return Array.isArray(evidence) && evidence.includes("unreadable_image");
}
