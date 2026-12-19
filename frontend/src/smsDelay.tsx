import { formatMessage, useI18n } from "./i18n";

/** Where a bank SMS waited on its way to Relay, and why (from /bank-sms). */
export type SmsDelay = { total_seconds: number; late: boolean; slowest: string | null; source: string | null; stages: { stage: string; from: string; to: string; seconds: number; reasons: string[] }[] };
type Words = ReturnType<typeof useI18n>["messages"]["bankSms"];

export function duration(seconds: number, b: Words): string {
  const minutes = Math.floor(seconds / 60); const h = Math.floor(minutes / 60);
  return h ? formatMessage(b.hours, { h: String(h), m: String(minutes % 60) }) : formatMessage(b.minutes, { m: String(minutes) });
}

/** A reason code from the server in words; a code this page does not know yet is shown as is. */
export function reasonText(code: string, b: Words): string {
  const after = (prefix: string) => code.slice(prefix.length);
  if (code.endsWith("_at_send")) return formatMessage(b.atSend, { reason: reasonText(code.slice(0, -"_at_send".length), b) });
  if (code.startsWith("failed_attempts_")) return formatMessage(b.failedAttempts, { count: after("failed_attempts_") });
  if (code.startsWith("app_closed_")) return formatMessage(b.appClosed, { why: b.exits[after("app_closed_")] ?? after("app_closed_") });
  if (code.startsWith("caught_at_")) return formatMessage(b.caughtAt, { when: b.triggers[after("caught_at_")] ?? after("caught_at_") });
  if (code.startsWith("upload_") && code !== "upload_job_deferred") return formatMessage(b.uploadFailed, { why: b.uploads[after("upload_")] ?? after("upload_") });
  return b.delayReasons[code] ?? code;
}

/** Each stage with its length and reasons, the slowest first in weight. */
export function DelayDetail({ delay }: { delay: SmsDelay }) {
  const { messages: m } = useI18n(); const b = m.bankSms;
  return <div className="sms-delay"><strong>{b.lateTitle}</strong><ol>{delay.stages.map((stage) => <li key={stage.stage} className={stage.stage === delay.slowest ? "slowest" : undefined}>
    <span>{b.stages[stage.stage] ?? stage.stage}</span> <b>{duration(stage.seconds, b)}</b>
    {stage.reasons.length > 0 && <ul>{stage.reasons.map((reason) => <li key={reason}>{reasonText(reason, b)}</li>)}</ul>}
  </li>)}</ol></div>;
}
