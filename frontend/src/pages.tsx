import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, downloadExport, query } from "./api";
import { DateFields, LANDING, PageHeading, Pager, Status } from "./components/Layout";
import { duration } from "./smsDelay";
import { Bidi, ReceiptJourney, StatusBadge } from "./components/Product";
import { AddDevice, DeviceActions, DeviceBranch } from "./components/DeviceAdmin";
import { accountsFor, type BankAccount } from "./components/BankAccountsCard";
import { Icon, type IconName } from "./components/Brand";
import { ExceptionReview, ExceptionSummary } from "./components/ExceptionReview";
import { useConfirm, useToast } from "./components/Feedback";
import { SearchBar, plainDigits, type SearchField } from "./components/SearchBar";
import { evidenceFirst } from "./evidence";
import { contextHelp, getHelpTopics } from "./help/topics";
import { cairoDate, defaultDates, useApi } from "./hooks";
import { formatMessage, useI18n, type Locale } from "./i18n";
import type { Messages } from "./i18n/en";
import type { DashboardData, DuplicateGroup, Job, Json, Page, PhoneHealth, Transaction } from "./types";
import { can, canReview, useRole } from "./role";
import { presetFilters, usePersisted } from "./filters";
import { FilterMenu } from "./components/FilterMenu";
import { usePeriod, useOnPeriodChange, type Shift, type ShiftTotals } from "./period";
import { PeriodBar } from "./shiftBar";

const dash = "—";
function formatAmount(amount: string | null, currency: string | null, locale: Locale) {
  if (!amount || !currency) return dash;
  const number = Number(amount);
  try { return Number.isFinite(number) ? new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en", { style: "currency", currency, currencyDisplay: "code" }).format(number) : amount + " " + currency; }
  catch { return amount + " " + currency; }
}
function stamp(value: string | null | undefined, locale: Locale, seconds = false) { return value ? new Date(value).toLocaleString(locale === "ar" ? "ar-EG" : "en", { dateStyle: "medium", timeStyle: seconds ? "medium" : "short" }) : dash; }
function display(value: Json | undefined) { return value === null || value === undefined ? dash : typeof value === "object" ? JSON.stringify(value, null, 2) : String(value); }
function Amount({ amount, currency, locale }: { amount: string | null; currency: string | null; locale: Locale }) { return <Bidi>{formatAmount(amount, currency, locale)}</Bidi>; }
/** `seconds` for when a photo reached the phone: copies arrive seconds apart. */
function Timestamp({ value, locale, seconds = false }: { value: string | null | undefined; locale: Locale; seconds?: boolean }) { return <Bidi>{stamp(value, locale, seconds)}</Bidi>; }

function ProtectedImage({ path, token, alt, polygon = [] }: { path: string; token: string; alt: string; polygon?: number[][] }) {
  const { messages: m } = useI18n(); const [url, setUrl] = useState(""); const [failed, setFailed] = useState<"" | "error" | "expired">("");
  const [size, setSize] = useState([0, 0]);
  useEffect(() => {
    let current = true; let objectUrl = "";
    fetch(path, { headers: { Authorization: "Bearer " + token } })
      .then((response) => { if (response.status === 410) throw new Error("expired"); if (!response.ok) throw new Error(); return response.blob(); })
      .then((blob) => { if (current) { objectUrl = URL.createObjectURL(blob); setUrl(objectUrl); } })
      .catch((reason: unknown) => current && setFailed(reason instanceof Error && reason.message === "expired" ? "expired" : "error"));
    return () => { current = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [path, token]);
  // Past image retention the picture is gone but the transaction's details stay.
  if (failed === "expired") return <p className="status image-expired" role="status">{m.detail.imageExpired}</p>;
  if (failed) return <p className="status error" role="alert">{m.detail.imageFailed}</p>;
  if (!url) return <div className="image-placeholder" role="status">{m.detail.imageLoading}</div>;
  const safePolygon = polygon.length >= 3 && polygon.every((point) => point.length === 2 && point.every(Number.isFinite) && point[0] >= 0 && point[1] >= 0 && point[0] <= size[0] && point[1] <= size[1]);
  return <div className="receipt-region"><img className="receipt-image" src={url} alt={alt} onLoad={(event) => setSize([event.currentTarget.naturalWidth, event.currentTarget.naturalHeight])} />{safePolygon && size[0] > 0 && <svg aria-label={m.exceptions.region} role="img" viewBox={`0 0 ${size[0]} ${size[1]}`} preserveAspectRatio="none"><polygon points={polygon.map((point) => point.join(",")).join(" ")} /></svg>}</div>;
}

type Money = { currency: string; amount: string | null; transaction_count: number }[];
function MoneyValue({ totals, locale }: { totals: Money | undefined; locale: Locale }) {
  const list = Array.isArray(totals) ? totals : [];
  if (!list.length) return <Bidi>0</Bidi>;
  return <>{list.map((item) => <span className="money-line" key={item.currency}><Amount amount={item.amount} currency={item.currency} locale={locale} /></span>)}</>;
}

/** A dashboard number; the whole card opens its list when `to` is set. */
function MetricCard({ to, tone = "", label, value, hint, tip, filters }: { to: string; tone?: string; label: string; value: ReactNode; hint?: ReactNode; tip?: string; filters?: Record<string, unknown> }) {
  const body = <><span>{label}</span><strong>{value}</strong>{hint && <small>{hint}</small>}</>;
  // The list opens on the same period with this card's own filter (and no leftover ones).
  return to ? <Link className={"metric metric-link " + tone} to={to} title={tip} onClick={() => { if (filters) presetFilters(filters); }}>{body}</Link> : <article className={"metric " + tone} title={tip}>{body}</article>;
}

type Alert = { key: string; kind: "silent_phone" | "sms_without_receipt" | "old_receipt" | "old_app" | "rejected_with_sms" | "no_instapay" | "receipt_without_sms" | "late_sms" | "phone_gap"; count?: number; minutes?: number; stage?: string; fixes?: { cause: string; en: string; ar: string }[]; version?: string; latest?: string; id?: string; until?: string | null; cause?: string; detail?: string | null; device?: string; waiting?: number; amount?: string | null; currency?: string; reference?: string | null; since?: string | null; health?: PhoneHealth | null; reason?: "reference" | "date" | null; paid_on?: string | null; first_seen?: string | null; access_off?: boolean; disconnected?: boolean; missing?: boolean; stopped?: boolean; bank?: boolean };

const cairoDay = (iso: string, locale: Locale) => new Date(iso).toLocaleDateString(locale === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", timeZone: "Africa/Cairo" });
const cairoClock = (iso: string | null | undefined, locale: Locale) => iso ? new Date(iso).toLocaleTimeString(locale === "ar" ? "ar-EG" : "en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Africa/Cairo" }) : "";

/** "5 min ago" / "منذ ٥ دقائق", or "" when never. */
function ago(iso: string | null | undefined, locale: Locale): string {
  if (!iso) return "";
  const minutes = Math.round((Date.parse(iso) - Date.now()) / 60_000);
  const words = new Intl.RelativeTimeFormat(locale === "ar" ? "ar-EG" : "en", { numeric: "auto" });
  if (Math.abs(minutes) < 60) return words.format(minutes, "minute");
  if (Math.abs(minutes) < 60 * 24) return words.format(Math.round(minutes / 60), "hour");
  return words.format(Math.round(minutes / 1440), "day");
}

/** What the phone's app says about why it was quiet: current risks first, then the last silence. */
function phoneNotes(health: PhoneHealth | null | undefined, d: Messages["dashboard"], locale: Locale): string[] {
  if (!health) return [];
  const notes = (health.risks ?? []).map((code) => d.phoneRisks[code]).filter(Boolean);
  const gap = health.gap;
  const kill = gap?.detail ? (d.phoneKills as Record<string, string>)[gap.detail] : undefined;
  if (gap && d.phoneGaps[gap.reason]) notes.push(formatMessage(d.phoneGapLine, { reason: d.phoneGaps[gap.reason] + (kill ? ` (${kill})` : ""), time: cairoClock(gap.at ?? gap.to, locale) }));
  if (health.last_crash?.error) notes.push(formatMessage(d.phoneCrash, { time: cairoClock(health.last_crash.at, locale), error: health.last_crash.error }));
  return notes;
}

/** Green within the hour, amber after, grey when never. */
const freshness = (iso: string | null | undefined) => !iso ? "never" : Date.now() - Date.parse(iso) < 3_600_000 ? "fresh" : "stale";

// Today's warnings (a silent cashier phone, a bank SMS with no receipt), beside
// the review workload. Always "today", whatever range the dashboard shows.
// Each kind has its own colour, icon and short label, most urgent first, so a
// long list can be read (and filtered) at a glance.
const ALERT_ORDER: Alert["kind"][] = ["silent_phone", "no_instapay", "receipt_without_sms", "old_receipt", "rejected_with_sms", "sms_without_receipt", "late_sms", "phone_gap", "old_app"];
const ALERT_ICON: Record<Alert["kind"], IconName> = { silent_phone: "devices", no_instapay: "bankSms", receipt_without_sms: "transactions", old_receipt: "duplicates", rejected_with_sms: "rejected", sms_without_receipt: "bankSms", late_sms: "bankSms", phone_gap: "devices", old_app: "download" };
function Alerts({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const d = m.dashboard;
  const loaded = useApi<{ alerts: Alert[] }>("/alerts", token, true).data?.alerts;
  const [only, setOnly] = useState<Alert["kind"] | "">("");
  const alerts = useMemo(() => [...(loaded ?? [])].sort((a, b) => ALERT_ORDER.indexOf(a.kind) - ALERT_ORDER.indexOf(b.kind)), [loaded]);
  const kinds = ALERT_ORDER.filter((kind) => alerts.some((item) => item.kind === kind));
  const shown = only && kinds.includes(only) ? alerts.filter((item) => item.kind === only) : alerts;
  const money = (item: Alert) => Number(item.amount ?? 0).toLocaleString(locale === "ar" ? "ar-EG" : "en-US", { minimumFractionDigits: 2 }) + " " + (item.currency ?? "");
  const clock = (item: Alert) => item.since ? cairoClock(item.since, locale) : "";
  const causes = m.connectionLog.causes as Record<string, string>;
  // A time today shows as a clock; an earlier day (a gap that began last evening) gets its date too.
  const gapTime = (iso: string | null | undefined) => !iso ? "" : new Date(iso).toLocaleDateString("en-CA", { timeZone: "Africa/Cairo" }) === cairoDate() ? cairoClock(iso, locale) : cairoDay(iso, locale) + " " + cairoClock(iso, locale);
  const body = (item: Alert): [ReactNode, ReactNode, ReactNode] => {
    switch (item.kind) {
      case "silent_phone": if (item.waiting) return [<bdi>{item.device}</bdi>, formatMessage(d.alertSmsWaitingMeta, { count: String(item.waiting), time: clock(item) }), d.alertSmsWaitingTip];
        return [<bdi>{item.device}</bdi>, <>{item.since ? formatMessage(item.bank ? d.alertSilentBankMeta : d.alertSilentMeta, { time: clock(item) }) : d.alertSilentNeverMeta}{phoneNotes(item.health, d, locale).map((note) => <small key={note} className="health-note">{note}</small>)}</>, item.bank ? d.alertSilentBankTip : d.alertSilentTip];
      case "no_instapay": return item.access_off
        ? [<bdi>{item.device}</bdi>, d.alertInstapayOffMeta, d.alertInstapayOffTip]
        : item.disconnected ? [<bdi>{item.device}</bdi>, d.alertInstapayDisconnectedMeta, d.alertInstapayReconnectTip]
        : item.missing ? [d.alertInstapayMissingTitle, formatMessage(d.alertInstapayMissingMeta, { count: String(item.count ?? 0), time: clock(item) }), d.alertInstapayReconnectTip]
        : [item.stopped ? d.alertInstapayStoppedTitle : d.alertNoInstapayTitle, item.stopped ? formatMessage(d.alertInstapayStoppedMeta, { count: String(item.count ?? 0), time: clock(item) }) : formatMessage(d.alertNoInstapayMeta, { count: String(item.count ?? 0) }), d.alertNoInstapayTip];
      case "old_receipt": return [<Link to={"/transactions/" + item.id}><Bidi>{item.amount ? money(item) : d.alertOldTitle}</Bidi></Link>, <>{formatMessage(d.alertOldMeta, { phone: item.device ?? "", time: clock(item) })}{item.reason === "reference" && item.first_seen ? " · " + formatMessage(d.alertOldReference, { day: cairoDay(item.first_seen, locale) }) : item.paid_on ? " · " + formatMessage(d.alertOldDate, { day: cairoDay(item.paid_on + "T12:00:00Z", locale) }) : null}</>, d.alertOldTip];
      case "receipt_without_sms": return [<Link to={"/transactions/" + item.id}><Bidi>{item.amount ? money(item) : d.alertNoSmsTitle}</Bidi></Link>, formatMessage(d.alertNoSmsMeta, { phone: item.device ?? "", time: clock(item) }), d.alertNoSmsTip];
      case "rejected_with_sms": return [<Link to={"/transactions/" + item.id}><Bidi>{money(item)}</Bidi></Link>, formatMessage(d.alertRejectedMeta, { time: clock(item) }), <Link to="/rejected">{d.alertRejectedTip}</Link>];
      case "late_sms": return [<bdi>{item.device}</bdi>, formatMessage(d.alertLateMeta, { phone: item.device ?? "", time: clock(item), late: duration((item.minutes ?? 0) * 60, m.bankSms), stage: m.bankSms.stages[item.stage ?? ""] ?? item.stage ?? "" }), item.fixes?.length ? item.fixes.map((fix) => <span key={fix.cause} className="alert-fix">{locale === "ar" ? fix.ar : fix.en}</span>) : d.alertLateNoFix];
      case "phone_gap": return [<bdi>{item.device}</bdi>, formatMessage(d.alertGapMeta, { from: gapTime(item.since), until: gapTime(item.until), cause: causes[item.cause ?? "unknown"] ?? causes.unknown }), item.fixes?.length ? item.fixes.map((fix) => <span key={fix.cause} className="alert-fix">{locale === "ar" ? fix.ar : fix.en}</span>) : d.alertLateNoFix];
      case "old_app": return [<bdi>{item.device}</bdi>, formatMessage(d.alertOldAppMeta, { version: item.version ?? "", latest: item.latest ?? "" }), <a href={locale === "en" ? LANDING + "en/" : LANDING} target="_blank" rel="noopener noreferrer">{d.alertOldAppTip}</a>];
      default: return [<Bidi>{money(item)}</Bidi>, formatMessage(d.alertSmsMeta, { time: clock(item) }), d.alertSmsTip];
    }
  };
  return <article className={"panel alerts-panel" + (alerts.length ? " has-alerts" : "")} aria-live="polite">
    <div className="panel-head"><h2>{d.alertsTitle}</h2>{alerts.length > 0 ? <span className="count-pill danger"><Bidi>{alerts.length}</Bidi></span> : null}</div>
    {alerts.length === 0 ? <div className="all-clear"><Icon name="review" size={28} /><p>{d.alertsNone}</p></div> : <>
      <p className="subhead">{d.alertsResets}</p>
      {kinds.length > 1 ? <div className="alert-filter" role="group" aria-label={d.alertsTitle}>{kinds.map((kind) => <button type="button" key={kind} className={"alert-chip tone-" + kind} aria-pressed={only === kind} title={d.alertKinds[kind]} onClick={() => setOnly(only === kind ? "" : kind)}><i aria-hidden="true" />{d.alertKindsShort[kind]}<b><Bidi>{alerts.filter((item) => item.kind === kind).length}</Bidi></b></button>)}</div> : null}
      <ul className="alerts-list">{shown.map((item) => { const [title, meta, tip] = body(item); return <li key={item.key} className={"alert-item tone-" + item.kind}><span className="alert-icon"><Icon name={ALERT_ICON[item.kind]} size={18} /></span><div><span className="alert-kind">{d.alertKinds[item.kind]}</span><strong>{title}</strong><span>{meta}</span><small>{tip}</small></div></li>; })}</ul></>}
  </article>;
}

const QUEUE_TONES = { ready: "success", missing: "warning", duplicate: "duplicate", in_progress: "accent", done: "neutral" } as const;

/** The review workload: one bar for the mix, then a clickable row per kind. */
function Workload({ queue, waiting, sms, unused, role }: { queue: (readonly [keyof typeof QUEUE_TONES, number])[]; waiting: number; sms: Record<string, number>; unused: number; role: ReturnType<typeof useRole> }) {
  const { messages: m } = useI18n(); const d = m.dashboard; const total = queue.reduce((sum, [, value]) => sum + value, 0);
  const row = (key: keyof typeof QUEUE_TONES, value: number) => {
    const body = <><span className={"dot " + QUEUE_TONES[key]} aria-hidden="true" /><span className="label">{m.review.categories[key]}</span><Bidi className="value">{value}</Bidi></>;
    return <li key={key} className={value ? "" : "zero"} title={d.tips.queue[key]}>{can(role, "page.review") ? <Link to={"/review?category=" + key}>{body}</Link> : <div>{body}</div>}</li>;
  };
  return <article className="panel workload-panel">
    <div className="panel-head"><h2>{d.workloadTitle}</h2><span className="count-pill"><Bidi>{waiting}</Bidi></span></div>
    <p className="subhead">{formatMessage(d.workloadIntro, { count: waiting })}</p>
    <div className="mix-bar" aria-hidden="true">{total > 0 ? queue.filter(([, value]) => value > 0).map(([key, value]) => <span key={key} className={QUEUE_TONES[key]} style={{ flexGrow: value }} />) : <span className="neutral" style={{ flexGrow: 1 }} />}</div>
    <ul className="queue-rows">{queue.map(([key, value]) => row(key, value))}</ul>
    <h3>{d.smsTitle}</h3>
    <div className="sms-tiles">{(["VERIFIED", "WAITING", "UNMATCHED", "AMBIGUOUS"] as const).map((key) => <div key={key} className={"sms-tile " + key.toLowerCase()} title={d.tips.sms[key]}><Bidi className="value">{Number(sms[key]) || 0}</Bidi><span>{(d.sms as Record<string, string>)[key]}</span></div>)}
      <div className={"sms-tile unused wide" + (unused ? " attention" : "")} title={d.tips.sms.UNUSED}><Bidi className="value">{unused}</Bidi><span>{d.smsUnused}</span></div></div>
  </article>;
}

export function Dashboard({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const d = m.dashboard;
  // The period is shared with the other pages: a card opens its list on the same shift, day or range.
  const { period, open, range } = usePeriod();
  const shiftNumber = period?.kind === "shift" ? period.shift.number : period === null ? open?.number : undefined;
  const [message, setMessage] = useState(""); const [messageError, setMessageError] = useState(false);
  async function download() { setMessage(m.reports.preparing); setMessageError(false); try { await downloadExport("/reports/export.xlsx" + query({ ...range, language: locale, shift: shiftNumber }), token); setMessage(m.reports.downloaded); } catch { setMessage(m.reports.failed); setMessageError(true); } }
  return <section className="dashboard"><PageHeading title={m.pages.dashboard[0]} description={m.pages.dashboard[1]} help={contextHelp.dashboard} />
    <div className="panel dash-filters"><PeriodBar token={token} allowClose actions={<button type="button" className="with-icon range-export" aria-label={d.exportExcel} onClick={() => void download()}><Icon name="download" size={18} /><span className="label-long">{d.exportExcel}</span><span className="label-short" aria-hidden="true">Excel</span></button>} />
      {message && <p role={messageError ? "alert" : "status"} className={"status" + (messageError ? " error" : "")}>{message}</p>}</div>
    {period?.kind === "shift" && <AdjustedNote token={token} shift={period.shift} />}
    <DashboardNumbers token={token} range={range} />
  </section>;
}

/** The chosen closed shift changed after it closed: then and now. */
function AdjustedNote({ token, shift }: { token: string; shift: Shift }) {
  const { locale, messages: m } = useI18n(); const s = m.shifts;
  // Fresh from the server: the chosen shift was kept from before the change.
  const listed = useApi<{ items: Shift[] }>("/shifts" + query({ date_from: shift.day, date_to: shift.day }), token, true).data;
  const adjusted = listed?.items.find((item) => item.id === shift.id)?.adjusted ?? shift.adjusted;
  if (!adjusted) return null;
  // Each amount in its own left-to-right box; the count in brackets after it.
  const totals = (value: ShiftTotals, sign = false): ReactNode => {
    const tag = locale === "ar" ? "ar-EG" : "en";
    const signed = sign ? { signDisplay: "exceptZero" as const } : {};
    const amount = (value: string, currency: string) => new Intl.NumberFormat(tag, { style: "currency", currency, currencyDisplay: "code", ...signed }).format(Number(value));
    const money = Object.entries(value.money);
    const count = new Intl.NumberFormat(tag, signed).format(value.count);
    return <>{money.length ? money.map(([currency, value], index) => <span key={currency}>{index > 0 && " + "}<Bidi>{amount(value, currency)}</Bidi></span>) : <Bidi>{amount("0", "EGP")}</Bidi>} ({formatMessage(m.dashboard.receiptsCount, { count })})</>;
  };
  const change: ShiftTotals = { count: adjusted.after.count - adjusted.before.count, money: Object.fromEntries([...new Set([...Object.keys(adjusted.before.money), ...Object.keys(adjusted.after.money)])].map((currency) => [currency, String(Number(adjusted.after.money[currency] ?? 0) - Number(adjusted.before.money[currency] ?? 0))])) };
  return <div className="adjusted-note" role="note"><span className="adjusted-dot" aria-hidden="true" /><div><strong>{s.adjustedTitle}</strong><p>{s.adjustedBody}</p><dl className="adjusted-facts"><div><dt>{s.adjustedBefore}</dt><dd>{totals(adjusted.before)}</dd></div><div><dt>{s.adjustedAfter}</dt><dd>{totals(adjusted.after)}</dd></div><div className="adjusted-change"><dt>{s.adjustedChange}</dt><dd>{totals(change, true)}</dd></div></dl><small>{adjusted.emailed ? s.adjustedEmailed : s.adjustedNoEmail}</small></div></div>;
}

/** Everything the dashboard counts, for one shift's period. */
function DashboardNumbers({ token, range }: { token: string; range: { date_from: string; date_to: string; time_from: string; time_to: string } }) {
  const { locale, messages: m } = useI18n(); const role = useRole(); const d = m.dashboard;
  const { data, error, loading } = useApi<DashboardData>("/dashboard" + query(range), token, true);
  const workload = useApi<Record<string, number>>("/review-queue/categories" + query(range), token, true).data;
  const sms = (data?.sms_by_status ?? {}) as Record<string, number>; const n = (value: unknown) => Number(value) || 0;
  const queue = (["ready", "missing", "duplicate", "in_progress", "done"] as const).map((key) => [key, n(workload?.[key])] as const);
  const waiting = queue.reduce((sum, [, value]) => sum + value, 0);
  const received = data ? data.transactions_by_device.reduce((sum, item) => sum + n(item.count), 0) : 0;
  return <>
    <Status loading={loading} error={error} />{data && <>
      <div className="metric-grid">
        <MetricCard to={can(role, "page.bank_sms") ? "/bank-sms" : ""} filters={{ "sms.search": "", "sms.status": "", "sms.device": "", "sms.offset": 0 }} tone="money" label={d.smsReceived} tip={d.tips.smsReceived} value={<MoneyValue totals={data.bank_sms_received_totals} locale={locale} />} hint={formatMessage(d.smsReceivedHint, { count: n(data.bank_sms_received_count) })} />
        <MetricCard to="/transactions" filters={{ "transactions.search": "", "transactions.review": "AUTO_ACCEPTED", "transactions.duplicate": "", "transactions.currency": "", "transactions.offset": 0 }} label={d.confirmedTotal} tip={d.tips.confirmedTotal} value={<MoneyValue totals={data.totals_by_currency} locale={locale} />} hint={<>{formatMessage(d.receiptsCount, { count: n(data.final_transaction_count) })} · {d.autoConfirmed} <Bidi>{n(data.auto_confirmed_count)}</Bidi> · {d.manualConfirmed} <Bidi>{n(data.manual_confirmed_count)}</Bidi></>} />
        <MetricCard to={can(role, "page.review") ? "/review" : ""} filters={{ "review.search": "", "review.offset": 0 }} tone="review" label={d.notConfirmed} tip={d.tips.notConfirmed} value={<MoneyValue totals={data.review_totals_by_currency} locale={locale} />} hint={<>{formatMessage(d.receiptsCount, { count: n(data.needs_review_count) })}{canReview(role) ? <> · {d.openReview}</> : null}</>} />
        <MetricCard to={can(role, "page.bank_sms") ? "/bank-sms" : ""} filters={{ "sms.search": "", "sms.status": "MATCHED", "sms.device": "", "sms.offset": 0 }} label={d.smsMatchedCard} tip={d.tips.smsMatched} value={<Bidi>{n(sms.VERIFIED)}</Bidi>} hint={formatMessage(n(data.rejected_count) ? d.smsMatchedHintRejected : d.smsMatchedHint, { count: received, rejected: n(data.rejected_count) })} />
        <MetricCard to="/duplicates" tone="duplicate" label={d.duplicatesConfirmed} tip={d.tips.duplicatesConfirmed} value={<Bidi>{data.duplicate_group_count}</Bidi>} hint={d.duplicatesConfirmedHint} />
        <MetricCard to={can(role, "page.review") ? "/review?category=duplicate" : ""} filters={{ "review.search": "", "review.offset": 0 }} tone="duplicate" label={d.duplicatesPossible} tip={d.tips.duplicatesPossible} value={<Bidi>{n(workload?.duplicate)}</Bidi>} hint={d.duplicatesPossibleHint} />
      </div>
      <div className="two-column">
      <Workload queue={queue} waiting={waiting} sms={sms} unused={n(data.bank_sms_unused_count)} role={role} /><Alerts token={token} /></div>
      <article className="panel wide"><div className="section-heading"><div><h2>{d.phonesTitle}</h2><p className="subhead">{d.phonesIntro}</p></div></div>{data.transactions_by_device.length ? <div className="table-wrap flush"><table><thead><tr><th>{d.phone}</th><th>{d.received}</th><th>{d.confirmed}</th><th>{d.smsMatchedCol}</th><th>{d.total}</th><th>{d.lastPhoto}</th><th>{d.lastSeen}</th></tr></thead><tbody>{data.transactions_by_device.map((item) => <tr key={item.device_id}><td data-label={d.phone}>{item.device_name}</td><td data-label={d.received}><Bidi>{item.count}</Bidi></td><td data-label={d.confirmed}><Bidi>{n(item.confirmed_count)}</Bidi></td><td data-label={d.smsMatchedCol}><Bidi>{n(item.sms_verified_count)}</Bidi></td><td data-label={d.total}><Amount amount={item.confirmed_amount ?? null} currency="EGP" locale={locale} /></td><td data-label={d.lastPhoto}><span className={"seen " + freshness(item.last_photo_at)}>{ago(item.last_photo_at, locale) || d.never}</span></td><td data-label={d.lastSeen}><span className={"seen " + freshness(item.last_seen_at)}>{ago(item.last_seen_at, locale) || d.never}</span>{phoneNotes(item.health, d, locale).map((note) => <small key={note} className="health-note">{note}</small>)}</td></tr>)}</tbody></table></div> : <p className="empty-inline">{d.noPhones}</p>}</article>
      <article className="panel pulse-panel"><div className="section-heading"><div><h2>{d.activity}</h2><p className="subhead">{d.deviceHealth}</p></div><span className="pulse" aria-hidden="true" /></div><dl className="fact-list"><div title={d.tips.pulse.receiptImages}><dt>{d.receiptImages}</dt><dd><Bidi>{data.receipt_image_activity}</Bidi></dd></div>{data.hidden_image_count > 0 && <div title={d.tips.pulse.hiddenImages}><dt>{d.hiddenImages}</dt><dd><Bidi>{data.hidden_image_count}</Bidi></dd></div>}<div title={d.tips.pulse.smsEvents}><dt>{d.smsEvents}</dt><dd><Bidi>{data.sms_activity}</Bidi></dd></div><div title={d.tips.pulse.pendingProcessing}><dt>{d.pendingProcessing}</dt><dd><Bidi>{data.pending_processing_count}</Bidi></dd></div>{/* Tap through to the images that could not be read, ready to retry. */}<div title={d.tips.pulse.failedProcessing} className={data.processing_failure_count > 0 ? "pulse-link" : undefined}><dt>{data.processing_failure_count > 0 ? <Link to="/processing?status=FAILED">{d.failedProcessing}</Link> : d.failedProcessing}</dt><dd>{data.processing_failure_count > 0 ? <Link to="/processing?status=FAILED" aria-label={d.failedProcessing}><Bidi>{data.processing_failure_count}</Bidi><Icon name="back" size={16} /></Link> : <Bidi>{data.processing_failure_count}</Bidi>}</dd></div></dl></article>
    </>}
  </>;
}

/** A value read by a machine but not yet confirmed, shown as a suggestion. */
function suggested(item: Transaction, field: string): string | null {
  const resolution = item.resolution_result as { fields?: Record<string, { value?: unknown; trust?: unknown }> } | null | undefined;
  const fields = resolution?.fields;
  const entry = fields?.[field];
  return entry && entry.trust === "MACHINE_ONLY" && typeof entry.value === "string" ? entry.value : null;
}

/** A confirmed name, else the text reader's reading marked as suggested. */
/** One side of a transfer. A name the text reader saw is marked "suggested"
 * only while the receipt still waits for review; once accepted it is shown plainly. */
function Party({ label, value, guess, settled }: { label: string; value: string | null; guess: string | null; settled: boolean }) {
  const { messages: m } = useI18n(); const shown = value || guess;
  return <div className="party"><span className="party-label">{label}</span>
    {shown ? <bdi className="party-value" dir="ltr">{shown}</bdi> : <span className="muted">{dash}</span>}
    {!value && guess && !settled && <span className="tag-suggested">{m.transactions.suggestedValue}</span>}</div>;
}

/** Why a receipt waits for review or was rejected. */
// Which reader gave the amount, from the field's first candidate.
function amountReader(item: Transaction, m: Messages): string | null {
  const record = (value: Json | undefined) => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, Json> : {};
  const field = record(record(record(item.resolution_result).fields).amount); const r = m.detail.readers;
  const list = Array.isArray(field.candidates) ? field.candidates : []; const first = record(list[0]);
  const adapter = String(first.adapter ?? ""); const kind = String(first.source ?? ""); const trust = String(field.trust ?? "");
  if (trust === "OPERATOR_CORRECTED" || (!adapter && trust.startsWith("OPERATOR"))) return r.reviewer;
  if (!adapter) return null;
  if (kind === "prefill") return r.imported;
  if (adapter.startsWith("ppocr")) return r.paddle;
  if (kind === "model" || adapter.includes("donut")) return r.model;
  if (adapter.startsWith("text_reader") || adapter.startsWith("instapay") || adapter.includes("tesseract")) return r.tesseract;
  return adapter;
}

// Review shows a possible repeat once: the original (or first copy) with its copies behind one compare link.
function repeatGroups(items: Transaction[]): Transaction[][] {
  const groups = new Map<string, Transaction[]>();
  for (const item of items) { const key = item.similar_to ?? item.id; groups.set(key, [...(groups.get(key) ?? []), item]); }
  return [...groups.entries()].map(([key, group]) => { const lead = group.find((one) => one.id === key) ?? group[0]; return [lead, ...group.filter((one) => one !== lead)]; });
}

/** A receipt's review reason with its amount and open fields filled in. */
function reasonText(item: Transaction, reasons: Record<string, string>, fields: Record<string, string>, locale: string): string | null {
  if (!item.status_reason) return null;
  const blocking = (item.resolution_result as { blocking_fields?: unknown } | null | undefined)?.blocking_fields;
  const open = Array.isArray(blocking) ? blocking.map((name) => fields[String(name)] ?? String(name)).join(locale === "ar" ? "، " : ", ") : "";
  return (reasons[item.status_reason] ?? item.status_reason).replace("{amount}", item.suggested_amount ?? item.amount ?? "—").replace("{fields}", open || "—");
}

function ReceiptFlags({ item }: { item: Transaction }) {
  const { messages: m, locale } = useI18n(); const reasons = m.transactions.reasons as Record<string, string>;
  const text = reasonText(item, reasons, m.exceptions.fields as Record<string, string>, locale);
  if (!text) return null;
  const tone = item.review_status === "REJECTED" || item.status_reason === "old_receipt" ? "danger" : "warning";
  return <span className="reason-line"><span className={"reason-tag " + tone}>{text}</span>
    {item.similar_to && <Link className="similar-link" to={"/compare/" + item.id}>{m.transactions.compareSimilar}</Link>}</span>;
}

export function Transactions({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const { range, key: periodKey } = usePeriod();
  const [search, setSearch] = usePersisted("transactions.search", ""); const [field, setField] = usePersisted<SearchField>("transactions.searchField", "all"); const [review, setReview] = usePersisted("transactions.review", ""); const [duplicate, setDuplicate] = usePersisted("transactions.duplicate", "");
  const [currency, setCurrency] = usePersisted("transactions.currency", ""); const [sort, setSort] = usePersisted("transactions.sort", "folder_at"); const [direction, setDirection] = usePersisted("transactions.direction", "desc"); const [offset, setOffset] = usePersisted("transactions.offset", 0); const limit = 25;
  useOnPeriodChange(periodKey, () => setOffset(0));
  const path = "/transactions" + query({ ...range, search: search.trim() || undefined, search_field: search.trim() ? field : undefined, review_status: review || undefined, duplicate_status: duplicate || undefined, currency: currency || undefined, sort_by: sort, sort_direction: direction, limit, offset });
  const { data, error, loading } = useApi<Page<Transaction>>(path, token, true);
  return <section><PageHeading title={m.pages.transactions[0]} description={m.pages.transactions[1]} help={contextHelp.transactions} actions={<span className="muted">{m.filters.applyHint}</span>} />
    <div className="panel toolbar"><PeriodBar token={token}><FilterMenu total={data?.total} search={<SearchBar value={search} onChange={(v) => { setSearch(v); setOffset(0); }} field={field} onField={(f) => { setField(f); setOffset(0); }} fields={["amount", "reference", "name", "device"]} />} fields={[
      { key: "review", label: m.filters.review, value: review, empty: "", set: (v) => { setReview(v); setOffset(0); }, options: [["", m.common.all], ["NEEDS_REVIEW", m.statuses.NEEDS_REVIEW], ["AUTO_ACCEPTED", m.statuses.AUTO_ACCEPTED], ["REJECTED", m.statuses.REJECTED]] },
      { key: "duplicate", label: m.filters.duplicate, value: duplicate, empty: "", set: (v) => { setDuplicate(v); setOffset(0); }, options: [["", m.common.all], ["DUPLICATE", m.transactions.duplicateItem], ["CANONICAL", m.transactions.canonical], ["UNIQUE", m.transactions.unique], ["COPY", m.transactions.copies]] },
      { key: "currency", label: m.filters.currency, value: currency, empty: "", set: (v) => { setCurrency(v); setOffset(0); }, kind: "text", placeholder: "EGP" },
      { key: "sort", label: m.filters.sort, value: sort, empty: "folder_at", set: (v) => { setSort(v); setOffset(0); }, options: [["folder_at", m.filters.arrived], ["created_at", m.filters.relayEntry], ["transaction_occurred_at", m.filters.transactionDate], ["amount", m.filters.amount], ["reference", m.filters.reference], ["review_status", m.filters.review]] },
      { key: "direction", label: m.filters.order, value: direction, empty: "desc", set: (v) => { setDirection(v); setOffset(0); }, kind: "toggle", options: [["desc", m.filters.newest], ["asc", m.filters.oldest]] },
    ]} /></PeriodBar></div>
    <Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={m.state.noTransactions} />{data && data.total > 0 && <div className="table-wrap"><table className="responsive-table"><thead><tr><th>{m.transactions.arrived}</th><th>{m.transactions.reference}</th><th>{m.transactions.amount}</th><th>{m.transactions.parties}</th><th>{m.transactions.review}</th><th>{m.transactions.duplicate}</th><th>{m.sms.column}</th><th>{m.transactions.device}</th></tr></thead><tbody>{data.items.map((item) => <tr key={item.id}><td data-label={m.transactions.arrived}><Timestamp value={item.folder_at ?? item.created_at} locale={locale} seconds /><span className="cell-sub">{m.transactions.relayEntry} <Timestamp value={item.created_at} locale={locale} /></span></td><td data-label={m.transactions.reference}><Link aria-label={m.transactions.openEvidence + " " + (item.reference_original || item.id)} to={"/transactions/" + item.id}><Bidi>{item.reference_original || suggested(item, "reference_number") || m.transactions.noReference}</Bidi></Link>{!item.reference_original && suggested(item, "reference_number") && <span className="muted"> · {m.transactions.suggestedValue}</span>}</td><td data-label={m.transactions.amount}>{item.amount || !suggested(item, "amount") ? <Amount amount={item.amount} currency={item.currency} locale={locale} /> : <><Amount amount={suggested(item, "amount")} currency={suggested(item, "currency") || "EGP"} locale={locale} /><span className="muted"> · {m.transactions.suggestedValue}</span></>}</td><td data-label={m.transactions.parties}><div className="parties"><Party label={m.transactions.partyFrom} value={item.sender_name} guess={item.suggested_sender} settled={item.review_status !== "NEEDS_REVIEW"} /><Party label={m.transactions.partyTo} value={item.recipient_name} guess={item.suggested_recipient} settled={item.review_status !== "NEEDS_REVIEW"} /></div></td><td data-label={m.transactions.review}><StatusBadge value={item.review_status} /> <ReceiptFlags item={item} /></td><td data-label={m.transactions.duplicate}>{item.is_canonical ? m.transactions.canonical : item.duplicate_of_candidate_id ? m.transactions.duplicateItem : m.transactions.unique}</td><td data-label={m.sms.column}><SmsBadge value={item.sms_verification} />{item.sms_source && <span className={"source-tag list " + item.sms_source}>{m.sms.sources[item.sms_source]}</span>}</td><td data-label={m.transactions.device}>{item.device_name}</td></tr>)}</tbody></table></div>}{data && <Pager total={data.total} limit={limit} offset={offset} setOffset={setOffset} />}
  </section>;
}

/** What the bank SMS that day says about a set-aside receipt's amount. */
function SmsMatch({ match }: { match?: { at: string | null; used_by: string | null } }) {
  const { locale, messages: m } = useI18n(); const r = m.rejected;
  if (!match) return null;
  if (!match.at) return <small className="sms-note">{r.smsNone}</small>;
  const time = cairoClock(match.at, locale);
  if (!match.used_by) return <small className="sms-note free">{formatMessage(r.smsFree, { time })}</small>;
  return <small className="sms-note used">{formatMessage(r.smsUsed, { time })} <Link to={"/transactions/" + match.used_by}>{r.openUsed}</Link></small>;
}

/** Receipts set aside: rejected (by a person or by Relay) or hidden as not a
 * receipt, each with a button to bring it back to Review. */
export function SetAside({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const r = m.rejected; const role = useRole(); const { range, key: periodKey } = usePeriod();
  const [offset, setOffset] = usePersisted("rejected.offset", 0); const limit = 25;
  const [search, setSearch] = usePersisted("rejected.search", ""); const [field, setField] = usePersisted<SearchField>("rejected.searchField", "all");
  const [busy, setBusy] = useState(""); const [message, setMessage] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  useOnPeriodChange(periodKey, () => { setOffset(0); setPicked([]); });
  const { data, error, loading, reload } = useApi<Page<Transaction>>("/transactions" + query({ ...range, search: search.trim() || undefined, search_field: search.trim() ? field : undefined, review_status: "SET_ASIDE", sort_by: "folder_at", sort_direction: "desc", limit, offset }), token, true);
  const reasons = m.transactions.reasons as Record<string, string>;
  const admin = can(role, "action.delete_receipts"); const shown = data?.items.map((item) => item.id) ?? [];
  const toggle = (id: string) => setPicked((now) => now.includes(id) ? now.filter((one) => one !== id) : [...now, id]);
  async function bringBack(id: string) {
    setBusy(id); setMessage("");
    try { await api("/receipts/" + encodeURIComponent(id) + "/reopen", token, { method: "POST" }); setMessage(r.broughtBack); reload(); }
    catch (caught) { setMessage(caught instanceof Error ? caught.message : r.failed); }
    finally { setBusy(""); }
  }
  const { confirm, dialog } = useConfirm();
  async function remove(ids: string[]) {
    if (ids.length === 0 || !(await confirm({ message: formatMessage(r.deleteConfirm, { count: ids.length }), confirm: m.feedback.delete, danger: true }))) return;
    setBusy("delete"); setMessage("");
    try {
      const result = await api<{ deleted: number; skipped: number }>("/receipts/delete", token, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }) });
      setMessage(formatMessage(r.deleted, { count: result.deleted })); setPicked([]); reload();
    } catch (caught) { setMessage(caught instanceof Error ? caught.message : r.failed); }
    finally { setBusy(""); }
  }
  return <section><PageHeading title={m.pages.rejected[0]} description={m.pages.rejected[1]} help={contextHelp.transactions} actions={admin && data && data.total > 0 ? <button type="button" className="danger-button" disabled={picked.length === 0 || busy === "delete"} onClick={() => void remove(picked)}>{formatMessage(r.deleteSelected, { count: picked.length })}</button> : undefined} />
    <div className="panel toolbar"><PeriodBar token={token}><SearchBar value={search} onChange={(v) => { setSearch(v); setOffset(0); }} field={field} onField={(f) => { setField(f); setOffset(0); }} fields={["amount", "reference", "name", "device"]} /></PeriodBar></div>
    {message && <p className="status" role="status">{message}</p>}
    <Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={r.empty} />
    {data && data.total > 0 && <div className="table-wrap"><table className="responsive-table"><thead><tr>{admin && <th><input type="checkbox" aria-label={r.selectAll} checked={shown.length > 0 && shown.every((id) => picked.includes(id))} onChange={(event) => setPicked(event.target.checked ? shown : [])} /></th>}<th>{m.transactions.arrived}</th><th>{m.transactions.device}</th><th>{m.transactions.amount}</th><th>{r.why}</th><th>{r.action}</th></tr></thead><tbody>{data.items.map((item) => <tr key={item.id}>
      {admin && <td data-label={r.select}><input type="checkbox" aria-label={r.select} checked={picked.includes(item.id)} onChange={() => toggle(item.id)} /></td>}
      <td data-label={m.transactions.arrived}><Link to={"/transactions/" + item.id}><Timestamp value={item.folder_at || item.created_at} locale={locale} seconds /></Link></td>
      <td data-label={m.transactions.device}>{item.device_name}</td>
      <td data-label={m.transactions.amount}>{item.amount || item.suggested_amount ? <Amount amount={String(item.amount || item.suggested_amount)} currency={item.currency || "EGP"} locale={locale} /> : dash}</td>
      <td data-label={r.why}><span className="reason-tag danger">{reasonText(item, reasons, m.exceptions.fields as Record<string, string>, locale) ?? dash}</span><SmsMatch match={item.sms_match as { at: string | null; used_by: string | null } | undefined} /></td>
      <td data-label={r.action}><div className="row-actions">{can(role, "action.bring_back") ? <button type="button" className="quiet-button" disabled={busy === item.id} onClick={() => void bringBack(item.id)}>{r.bringBack}</button> : null}{admin && <button type="button" className="danger-link" disabled={busy === "delete"} onClick={() => void remove([item.id])}>{r.delete}</button>}{!canReview(role) && !admin && dash}</div></td>
    </tr>)}</tbody></table></div>}
    {data && <Pager total={data.total} limit={limit} offset={offset} setOffset={(next) => { setOffset(next); setPicked([]); }} />}
  {dialog}</section>;
}

/** A possible copy beside the receipt it may copy: both photos and details,
 * with differences marked, and one click to reject it or keep it. */
export function CompareReceipts({ token }: { token: string }) {
  const { id = "" } = useParams(); const { locale, messages: m } = useI18n(); const c = m.compare; const role = useRole(); const navigate = useNavigate();
  const { data: mine, error, loading } = useApi<Transaction>("/transactions/" + encodeURIComponent(id), token);
  const otherId = typeof mine?.similar_to === "string" ? mine.similar_to : "";
  const { data: fetched } = useApi<Transaction>("/transactions/" + encodeURIComponent(otherId || id), token);
  const other = otherId && fetched?.id === otherId ? fetched : null;
  const [message, setMessage] = useState("");
  const toast = useToast();
  async function act(path: string, body?: object) {
    setMessage("");
    try { await api(path, token, { method: "POST", ...(body ? { body: JSON.stringify(body) } : {}) }); toast(body ? m.feedback.copyRejected : m.feedback.notCopy); navigate("/review?category=duplicate"); }
    catch (caught) { setMessage(caught instanceof Error ? caught.message : c.failed); }
  }
  const rows: [string, (item: Transaction) => Json | undefined][] = [
    [m.transactions.amount, (item) => item.amount ?? suggested(item, "amount")],
    [m.transactions.reference, (item) => item.reference_original ?? suggested(item, "reference_number")],
    [m.transactions.arrived, (item) => item.folder_at ?? item.created_at],
    [m.transactions.device, (item) => item.device_name],
    [c.sender, (item) => item.suggested_sender],
    [c.status, (item) => m.statuses[item.review_status as keyof typeof m.statuses] ?? item.review_status],
    [c.sms, (item) => item.sms_verification === "VERIFIED" ? c.smsMatched : c.noSms]
  ];
  const side = (item: Transaction | null | undefined, title: string) => <article className={"panel compare-side" + (item?.review_status === "AUTO_ACCEPTED" ? " confirmed" : "")}><h2>{title}</h2>{item ? <><ProtectedImage key={item.id} path={item.image_url} token={token} alt={title} /><dl className="compare-facts">{rows.map(([label, read]) => { const value = read(item); const theirs = item === mine ? (other ? read(other) : undefined) : (mine ? read(mine) : undefined); const differs = value !== undefined && theirs !== undefined && String(value) !== String(theirs); return <div key={label} className={differs ? "differs" : undefined}><dt>{label}</dt><dd>{value === null || value === undefined || value === "" ? dash : label === m.transactions.arrived ? <Timestamp value={String(value)} locale={locale} seconds /> : <Bidi>{String(value)}</Bidi>}</dd></div>; })}</dl><Link to={"/transactions/" + item.id}>{c.openDetail}</Link></> : <p className="muted">{c.noOther}</p>}</article>;
  return <section><PageHeading title={c.title} description={c.description} help={contextHelp.review} />
    <Status loading={loading} error={error} />
    {mine && <><div className="compare-grid">{side(other, c.first)}{side(mine, c.copy)}</div>
      {other && other.sms_verification !== "VERIFIED" && mine.review_status === "NEEDS_REVIEW" && <p className="hint">{c.firstWaitsSms}</p>}
      {message && <p className="status" role="status">{message}</p>}
      {can(role, "action.reject_copies") && mine.review_status === "NEEDS_REVIEW" && <div className="compare-actions"><button type="button" className="danger-button" onClick={() => void act("/receipts/reject-copies", { ids: [mine.id] })}>{c.rejectCopy}</button><button type="button" className="quiet-button" onClick={() => void act("/receipts/" + encodeURIComponent(mine.id) + "/not-a-copy")}>{c.notCopy}</button></div>}</>}
  </section>;
}

export function TransactionDetail({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const { id = "" } = useParams(); const role = useRole();
  const { data, error, loading, reload } = useApi<Transaction & Record<string, Json>>("/transactions/" + encodeURIComponent(id), token);
  const [region, setRegion] = useState<{ receiptId: string; polygon: number[][] } | null>(null); const evidence = data ? evidenceFirst(data) : null;
  // A confirmed receipt someone doubts goes back to Review; its bank SMS is freed.
  const [sending, setSending] = useState(false); const [sent, setSent] = useState("");
  const { confirm, dialog } = useConfirm();
  async function sendBack() {
    if (!(await confirm({ message: m.detail.sendBackConfirm, confirm: m.detail.sendBack }))) return;
    setSending(true);
    try { await api("/receipts/" + encodeURIComponent(id) + "/reopen", token, { method: "POST" }); setSent(m.detail.sentBack); reload(); }
    catch (caught) { setSent(caught instanceof Error ? caught.message : m.detail.sendBackFailed); }
    finally { setSending(false); }
  }
  // A rejected receipt is never reviewed, so its values are what the readers
  // read: shown, marked as read by machine, instead of blanks.
  const rejected = data?.review_status === "REJECTED";
  const read = (name: string) => { const fields = data?.resolution_result && typeof data.resolution_result === "object" && !Array.isArray(data.resolution_result) ? (data.resolution_result as Record<string, Json>).fields : null; const field = fields && typeof fields === "object" && !Array.isArray(fields) ? (fields as Record<string, Json>)[name] : null; const value = field && typeof field === "object" && !Array.isArray(field) ? field.value : null; return typeof value === "string" && value ? value : null; };
  const machineRead = (value: ReactNode) => <span className="read-value">{value}<span className="read-chip">{m.detail.machineRead}</span></span>;
  // The receipt's own date and time, written like every other time on the page.
  const readTime = (() => { const date = read("date"); if (!date) return null; const time = read("time"); const when = new Date(`${date}T${time ? String(time).slice(0, 8) : "00:00:00"}Z`); if (Number.isNaN(when.getTime())) return null; return when.toLocaleString(locale === "ar" ? "ar-EG" : "en", time ? { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" } : { dateStyle: "medium", timeZone: "UTC" }); })();
  const reasonText = data?.status_reason ? (m.transactions.reasons as Record<string, string>)[data.status_reason] ?? data.status_reason : null;
  const facts = data ? [[m.detail.reference, data.reference_original || !rejected || !read("reference_number") ? <Bidi>{data.reference_original || dash}</Bidi> : machineRead(<Bidi>{read("reference_number")}</Bidi>)], [m.detail.amount, data.amount || !rejected || !read("amount") ? <Amount amount={data.amount} currency={data.currency} locale={locale} /> : machineRead(<Amount amount={read("amount")} currency={read("currency") ?? data.currency} locale={locale} />)], [m.detail.transactionTime, data.transaction_occurred_at || !rejected || !readTime ? <Timestamp value={data.transaction_occurred_at} locale={locale} /> : machineRead(<Bidi>{readTime}</Bidi>)], [m.detail.relayEntry, <Timestamp value={data.created_at} locale={locale} />], [m.detail.review, <StatusBadge value={data.review_status} />], ...(data.review_status === "NEEDS_REVIEW" && reasonText ? [[m.detail.waitingWhy, reasonText]] : []), ...(rejected && reasonText ? [[m.detail.rejectedWhy, <span className="read-value">{reasonText}{data.status_reason === "copy" && data.similar_to && <Link className="original-link" to={"/transactions/" + data.similar_to}>{m.detail.openOriginal}</Link>}</span>]] : []), [m.detail.processing, <StatusBadge value={data.processing_status} />], [m.detail.device, data.device_name], [m.detail.source, (m.detail.sources as Record<string, string>)[data.source_type] ?? data.source_type], [m.detail.amountReader, amountReader(data, m) || dash], [m.detail.smsMatch, <SmsBadge value={data.sms_verification} />]] : [];
  return <section><PageHeading title={m.pages.transactionDetail[0]} description={m.pages.transactionDetail[1]} help={contextHelp.transactionDetail} /><Status loading={loading} error={error} />{data && data.id === id && <><ReceiptJourney transaction={data} /><div className="detail-grid">
    <article className="panel receipt-panel"><h2>{m.detail.receiptImage}</h2><ProtectedImage key={data.id} path={data.image_url} token={token} polygon={region?.receiptId === data.id ? region.polygon : []} alt={formatMessage(m.detail.receiptAlt, { reference: data.reference_original || data.id })} /></article>
    <article className="panel final-panel"><h2>{m.detail.reviewedTitle}</h2><p className="subhead">{m.detail.reviewedPriority}</p><dl className="fact-list">{facts.map(([label, value]) => <div key={String(label)}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>{data.duplicate_group_id && <Link className="button-link" to={"/duplicates/" + data.duplicate_group_id}>{m.detail.openDuplicate}</Link>}{data.review_status === "AUTO_ACCEPTED" && can(role, "action.bring_back") && <button type="button" className="quiet-button send-back" disabled={sending} onClick={() => void sendBack()}>{m.detail.sendBack}</button>}{sent && <p className="status" role="status">{sent}</p>}</article>
    {evidence && !canReview(role) ? <article className="panel wide"><h2>{m.exceptions.title}</h2><p className="hint">{m.users.readOnly}</p><ExceptionSummary receipt={data} /></article> : evidence ? <ExceptionReview key={data.id + String(data.updated_at)} receipt={data} evidence={evidence} token={token} reload={reload} focus={(polygon) => setRegion({ receiptId: data.id, polygon })} /> : <p className="panel wide status error" role="alert">{m.exceptions.failed}</p>}
    <SmsVerificationPanel key={"sms-" + data.id + String(data.updated_at)} id={data.id} token={token} rejected={data.review_status === "REJECTED"} reviewing={data.review_status === "NEEDS_REVIEW"} onRestored={reload} />
    <details className="panel wide evidence-details"><summary>{m.detail.showEvidence}</summary><h2>{m.detail.machine}</h2><p className="hint">{m.detail.machineHint}</p><h3>{m.detail.provenance}</h3><pre dir="ltr">{display(data.ocr)}</pre><h3>{m.detail.history}</h3><pre dir="ltr">{display({ review_history: data.review_history, duplicate_resolution_history: data.duplicate_resolution_history })}</pre></details>
  </div></>}{dialog}</section>;
}

export function Duplicates({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const initial = defaultDates(); const [dateFrom, setDateFrom] = useState(initial.dateFrom); const [dateTo, setDateTo] = useState(initial.dateTo); const [search, setSearch] = useState(""); const [offset, setOffset] = useState(0); const limit = 25;
  const { data, error, loading } = useApi<Page<DuplicateGroup>>("/duplicate-groups" + query({ date_from: dateFrom, date_to: dateTo, search: search || undefined, limit, offset }), token);
  return <section><PageHeading title={m.pages.duplicates[0]} description={m.pages.duplicates[1]} help={contextHelp.duplicates} /><div className="filter-bar"><label className="grow">{m.filters.searchReferences}<input value={search} onChange={(e) => setSearch(e.target.value)} /></label><DateFields {...{ dateFrom, dateTo, setDateFrom, setDateTo }} /></div><Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={m.state.noDuplicates} />{data && data.total > 0 && <div className="card-list">{data.items.map((group) => <article className="record-card duplicate-row" key={group.group_id}><div><h2><Link to={"/duplicates/" + group.group_id}><Bidi>{group.reference_original || m.transactions.noReference}</Bidi></Link></h2><p className="subhead">{formatMessage(m.duplicates.groupSize, { count: group.group_size })} · {group.device_name}</p><p><Amount amount={group.amount} currency={group.currency} locale={locale} /> · {m.duplicates.canonical} <Bidi>{group.canonical_candidate_id}</Bidi></p></div><div><StatusBadge value="DUPLICATE" tone="warning" /><p className="hint">{m.duplicates.evidencePreserved}</p></div></article>)}</div>}{data && <Pager total={data.total} limit={limit} offset={offset} setOffset={setOffset} />}</section>;
}

export function DuplicateDetail({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const { id = "" } = useParams(); const [offset, setOffset] = useState(0); const limit = 20; const [message, setMessage] = useState(""); const [messageError, setMessageError] = useState(false);
  const { data, error, loading, reload } = useApi<{ group_id: string; group_size: number; members: Transaction[] }>("/duplicate-groups/" + encodeURIComponent(id) + query({ limit, offset }), token);
  async function decide(candidateId: string, form: FormData) { setMessage(""); setMessageError(false); try { await api("/duplicate-groups/" + encodeURIComponent(id) + "/members/" + encodeURIComponent(candidateId) + "/resolution", token, { method: "POST", body: JSON.stringify({ decision: form.get("decision"), note: form.get("note") || null }) }); setMessage(m.duplicates.recorded); reload(); } catch { setMessage(m.duplicates.failed); setMessageError(true); } }
  const canonical = data?.members.find((item) => item.is_canonical) || data?.members[0];
  function difference(value: string | null, base: string | null) { return value === base ? m.duplicates.matches : m.duplicates.differs; }
  return <section><PageHeading title={m.pages.duplicateDetail[0]} description={m.pages.duplicateDetail[1]} help={contextHelp.duplicateDetail} /><div className="reason-banner"><strong>{m.duplicates.reason}</strong><p>{m.duplicates.referenceReason}</p><span>{m.duplicates.evidencePreserved}</span></div><Status loading={loading} error={error} />{message && <p className={"status" + (messageError ? " error" : "")} role={messageError ? "alert" : "status"}>{message}</p>}{data && <><div className="compare-grid">{data.members.map((item) => <article className={"panel comparison-card" + (item.is_canonical ? " canonical" : "")} key={item.id}><h2><Bidi>{item.reference_original || m.transactions.noReference}</Bidi></h2><p className="subhead">{item.is_canonical ? m.duplicates.canonical : m.duplicates.candidate}</p><ProtectedImage path={item.image_url} token={token} alt={formatMessage(m.detail.receiptAlt, { reference: item.reference_original || item.id })} /><dl className="fact-list compare-facts"><div><dt>{m.detail.amount}</dt><dd><Amount amount={item.amount} currency={item.currency} locale={locale} />{!item.is_canonical && <small className={difference(item.amount, canonical?.amount || null) === m.duplicates.differs ? "difference" : "match"}>{difference(item.amount, canonical?.amount || null)}</small>}</dd></div><div><dt>{m.detail.transactionTime}</dt><dd><Timestamp value={item.transaction_occurred_at} locale={locale} /></dd></div><div><dt>{m.duplicates.received}</dt><dd><Timestamp value={item.received_at} locale={locale} /></dd></div><div><dt>{m.duplicates.sender}</dt><dd>{item.sender_name || dash}{!item.is_canonical && <small className={difference(item.sender_name, canonical?.sender_name || null) === m.duplicates.differs ? "difference" : "match"}>{difference(item.sender_name, canonical?.sender_name || null)}</small>}</dd></div><div><dt>{m.duplicates.recipient}</dt><dd>{item.recipient_name || dash}</dd></div><div><dt>{m.detail.amountReader}</dt><dd>{amountReader(item, m) || dash}</dd></div><div><dt>{m.detail.smsMatch}</dt><dd><SmsBadge value={item.sms_verification} /></dd></div></dl><Link to={"/transactions/" + item.id}>{m.duplicates.openFull}</Link><form className="decision-form" action={(form) => void decide(item.id, form)}><label>{m.duplicates.operatorDecision}<select name="decision" defaultValue="UNRESOLVED"><option value="UNRESOLVED">{m.duplicates.unresolved}</option><option value="CONFIRMED_DUPLICATE">{m.duplicates.confirmed}</option><option value="NOT_DUPLICATE">{m.duplicates.notDuplicate}</option></select></label><label>{m.duplicates.note}<textarea name="note" maxLength={500} /></label><button type="submit">{m.duplicates.record}</button></form></article>)}</div><Pager total={data.group_size} limit={limit} offset={offset} setOffset={setOffset} /></>}</section>;
}

export function ReviewQueue({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const { range, key: periodKey } = usePeriod(); const [search, setSearch] = usePersisted("review.search", ""); const [field, setField] = usePersisted<SearchField>("review.searchField", "all"); const [direction, setDirection] = usePersisted("review.direction", "desc"); const [offset, setOffset] = usePersisted("review.offset", 0); const limit = 25;
  useOnPeriodChange(periodKey, () => setOffset(0));
  const [params] = useSearchParams(); const [category, setCategory] = useState(params.get("category") || "");
  const filters = { ...range, search: search.trim() || undefined, search_field: search.trim() ? field : undefined };
  const { data, error, loading, reload } = useApi<Page<Transaction>>("/review-queue" + query({ ...filters, category: category || undefined, sort_direction: direction, limit, offset }), token, true);
  const { data: counts } = useApi<Record<string, number>>("/review-queue/categories" + query(filters), token, true);
  const tabs: [string, string][] = [["", m.review.categories.all], ["ready", m.review.categories.ready], ["missing", m.review.categories.missing], ["duplicate", m.review.categories.duplicate], ["in_progress", m.review.categories.in_progress], ["done", m.review.categories.done]];
  const total = counts ? Object.entries(counts).reduce((sum, [key, value]) => key === "done" ? sum : sum + (Number(value) || 0), 0) : undefined;
  const role = useRole(); const [picked, setPicked] = useState<string[]>([]); const [notice, setNotice] = useState("");
  const copies = category === "duplicate" && can(role, "action.reject_copies");
  const { confirm, dialog } = useConfirm();
  async function rejectCopies() {
    if (picked.length === 0 || !(await confirm({ message: formatMessage(m.compare.rejectSelectedConfirm, { count: picked.length }), confirm: m.feedback.reject, danger: true }))) return;
    try { const result = await api<{ rejected: number }>("/receipts/reject-copies", token, { method: "POST", body: JSON.stringify({ ids: picked }) }); setNotice(formatMessage(m.compare.rejected, { count: result.rejected })); setPicked([]); reload(); }
    catch (caught) { setNotice(caught instanceof Error ? caught.message : m.compare.failed); }
  }
  // One strip: search, period and order on a line, the categories under them.
  return <section><PageHeading title={m.pages.review[0]} description={m.review.oldestHint} help={contextHelp.review} />
    <div className="panel toolbar"><PeriodBar token={token}><FilterMenu total={data?.total} search={<SearchBar value={search} onChange={(v) => { setSearch(v); setOffset(0); }} field={field} onField={(f) => { setField(f); setOffset(0); }} fields={["amount", "reference", "name", "device"]} />} fields={[
      { key: "direction", label: m.filters.order, value: direction, empty: "desc", set: (v) => { setDirection(v); setOffset(0); }, kind: "toggle", options: [["desc", m.filters.newest], ["asc", m.filters.oldest]] },
    ]} /></PeriodBar>
    <div className="category-tabs" role="tablist" aria-label={m.review.categories.label}>{tabs.map(([key, label]) => { const count = key ? counts?.[key] : total; return <button key={key || "all"} type="button" role="tab" aria-selected={category === key} className={category === key ? "active" : ""} onClick={() => { setCategory(key); setOffset(0); }}>{label}{count !== undefined && <span className="count">{count}</span>}</button>; })}</div>
    {category && <p className="hint">{(m.review.categories.hints as Record<string, string>)[category]}{category === "duplicate" && <> <Link to="/duplicates">{m.review.openDuplicates}</Link></>}</p>}</div>{copies && data && data.total > 0 && <div className="bulk-bar"><label className="check-all"><input type="checkbox" checked={data.items.length > 0 && data.items.every((item) => picked.includes(item.id))} onChange={(event) => setPicked(event.target.checked ? data.items.map((item) => item.id) : [])} /> {m.compare.selectAll}</label><button type="button" className="danger-button" disabled={picked.length === 0} onClick={() => void rejectCopies()}>{formatMessage(m.compare.rejectSelected, { count: picked.length })}</button></div>}{notice && <p className="status" role="status">{notice}</p>}<Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={m.state.noReview} />{data && data.total > 0 && <div className="card-list">{repeatGroups(data.items).map(([item, ...rest]) => { const ids = [item, ...rest].filter((one) => one.similar_to).map((one) => one.id); const mine = ids.length ? ids : [item.id]; const on = mine.every((one) => picked.includes(one)); return <article className="record-card review-row clickable" key={item.id}>{copies && <input type="checkbox" className="card-check" aria-label={m.compare.select} checked={on} onChange={() => setPicked((now) => on ? now.filter((one) => !mine.includes(one)) : [...new Set([...now, ...mine])])} />}<div><h2><Link className="card-link" to={"/transactions/" + item.id}><Bidi>{item.reference_original || suggested(item, "reference_number") || m.review.needsReview}</Bidi></Link></h2><p className="subhead">{m.transactions.arrived} <Timestamp value={item.folder_at ?? item.created_at} locale={locale} seconds /> · {item.device_name}</p><p><Amount amount={item.amount ?? suggested(item, "amount")} currency={item.currency ?? suggested(item, "currency") ?? "EGP"} locale={locale} />{!item.amount && suggested(item, "amount") && <span className="muted"> · {m.transactions.suggestedValue}</span>} <ReceiptFlags item={item} />{rest.length > 0 && <> <span className="badge warning">{formatMessage(m.transactions.groupCount, { count: rest.length + 1 })}</span>{!item.similar_to && <Link className="similar-link" to={"/compare/" + rest[0].id}>{m.transactions.compareSimilar}</Link>}</>}</p></div><ExceptionSummary receipt={item} /></article>; })}</div>}{data && <Pager total={data.total} limit={limit} offset={offset} setOffset={setOffset} />}{dialog}</section>;
}

export function ProcessingQueue({ token }: { token: string }) {
  // Opened from the dashboard with ?status=FAILED (read from the address, so the page also works outside a router).
  const { locale, messages: m } = useI18n(); const [status, setStatus] = useState(() => new URLSearchParams(window.location.hash.split("?")[1] ?? "").get("status") || ""); const [shown, setShown] = useState(""); const [message, setMessage] = useState(""); const [messageError, setMessageError] = useState(false); const [offset, setOffset] = useState(0); const limit = 25;
  const { data, error, loading, reload } = useApi<{ items: Job[]; has_more: boolean }>("/processing/jobs" + query({ status: status || undefined, limit, offset }), token); /* Any failed image may be read again (five attempts in all). */ const canRetry = (job: Job) => job.status === "FAILED" && job.attempt_count < 5;
  async function retry(id: string) { setMessage(""); setMessageError(false); try { await api("/processing/jobs/" + id + "/retry", token, { method: "POST" }); setMessage(m.processing.retryQueued); reload(); } catch { setMessage(m.processing.retryFailed); setMessageError(true); } }
  return <section><PageHeading title={m.pages.processing[0]} description={m.pages.processing[1]} help={contextHelp.processing} /><div className="filter-bar"><label>{m.filters.status}<select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}><option value="">{m.common.all}</option>{["PENDING", "PROCESSING", "SUCCEEDED", "NEEDS_REVIEW", "FAILED", "SKIPPED"].map((item) => <option value={item} key={item}>{(m.statuses as Record<string, string>)[item]}</option>)}</select></label></div>{message && <p className={"status" + (messageError ? " error" : "")} role={messageError ? "alert" : "status"}>{message}</p>}<Status loading={loading} error={error} empty={data?.items.length === 0} emptyMessage={m.state.noProcessing} />{data && data.items.length > 0 && <>{(() => { const job = data.items.find((item) => item.id === shown); return job ? <div className="panel job-image-panel">
      {/* The picture itself, to see why it could not be read (above the table, so it fits a phone). */}
      <div className="section-heading"><h2>{m.processing.image}</h2><button type="button" className="quiet-button" onClick={() => setShown("")}>{m.processing.hideImage}</button></div>
      <p className="hint">{job.failure_code ? (m.failures as Record<string, string>)[job.failure_code] || m.failures.default : dash}</p>
      <ProtectedImage key={job.id} path={`/api/v1/objects/${job.object_id}/content`} token={token} alt={m.processing.image} />
      {canRetry(job) && <div className="form-actions"><button type="button" onClick={() => void retry(job.id)}>{m.processing.retry}</button></div>}
    </div> : null; })()}<div className="table-wrap"><table className="responsive-table"><thead><tr><th>{m.filters.status}</th><th>{m.processing.object}</th><th>{m.processing.failure}</th><th>{m.processing.attempts}</th><th>{m.processing.nextAttempt}</th><th>{m.processing.action}</th><th>{m.processing.image}</th></tr></thead><tbody>{data.items.map((job) => { const allowed = canRetry(job); return <tr key={job.id}><td data-label={m.filters.status}><StatusBadge value={job.status} /></td><td data-label={m.processing.object}><Bidi>{job.object_id}</Bidi></td><td data-label={m.processing.failure}>{job.failure_code ? (m.failures as Record<string, string>)[job.failure_code] || m.failures.default : dash}</td><td data-label={m.processing.attempts}><Bidi>{job.attempt_count + " / " + job.max_attempts}</Bidi></td><td data-label={m.processing.nextAttempt}><Timestamp value={job.next_attempt_at} locale={locale} /></td><td data-label={m.processing.action}>{allowed ? <button type="button" onClick={() => void retry(job.id)}>{m.processing.retry}</button> : <span className="muted">{m.processing.noAction}</span>}</td><td data-label={m.processing.image}><button type="button" className="quiet-button" aria-expanded={shown === job.id} onClick={() => { const next = shown === job.id ? "" : job.id; setShown(next); if (next) window.scrollTo({ top: 0, behavior: "smooth" }); }}>{shown === job.id ? m.processing.hideImage : m.processing.showImage}</button></td></tr>; })}</tbody></table></div><nav className="pager" aria-label={m.common.page}><span><Bidi>{m.common.page + " " + (Math.floor(offset / limit) + 1)}</Bidi></span><button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>{m.common.previous}</button><button type="button" disabled={!data.has_more} onClick={() => setOffset(offset + limit)}>{m.common.next}</button></nav></>}</section>;
}

export function Reports({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const initial = defaultDates(); const [dateFrom, setDateFrom] = useState(initial.dateFrom); const [dateTo, setDateTo] = useState(initial.dateTo); const [timeFrom, setTimeFrom] = useState(""); const [timeTo, setTimeTo] = useState(""); const [currency, setCurrency] = useState(""); const [message, setMessage] = useState(""); const [messageError, setMessageError] = useState(false);
  const range = { date_from: dateFrom, date_to: dateTo, time_from: timeFrom || undefined, time_to: timeTo || undefined };
  const path = query({ ...range, currency: currency || undefined, language: locale }); const { data, error, loading } = useApi<DashboardData>("/reports/summary" + query(range), token);
  async function download() { setMessage(m.reports.preparing); setMessageError(false); try { await downloadExport("/reports/export.xlsx" + path, token); setMessage(m.reports.downloaded); } catch { setMessage(m.reports.failed); setMessageError(true); } }
  return <section><PageHeading title={m.pages.reports[0]} description={m.pages.reports[1]} help={contextHelp.reports} /><p className="hint">{m.reports.folderBasis}</p><div className="filter-bar"><DateFields {...{ dateFrom, dateTo, setDateFrom, setDateTo }} /><label>{m.reports.timeFrom}<input type="time" value={timeFrom} onChange={(e) => setTimeFrom(e.target.value)} /></label><label>{m.reports.timeTo}<input type="time" value={timeTo} onChange={(e) => setTimeTo(e.target.value)} /></label><label>{m.filters.currency}<input className="short" dir="ltr" maxLength={3} value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} /></label><button type="button" onClick={() => void download()}>{m.reports.export}</button></div>{message && <p role={messageError ? "alert" : "status"} className={"status" + (messageError ? " error" : "")}>{message}</p>}<Status loading={loading} error={error} />{data && <article className="panel report-scope"><h2>{m.reports.scope}</h2><p className="scope-count"><Bidi>{formatMessage(m.reports.scopeLine, { transactions: data.final_transaction_count, duplicates: data.duplicate_group_count, review: data.needs_review_count })}</Bidi></p><p className="hint">{m.reports.contents}</p></article>}</section>;
}

function configurationLabel(key: string, m: Messages) {
  const value = key.toLowerCase(); if (value.includes("sms") && value.includes("rule")) return m.devices.smsRules; if (value.includes("image") && value.includes("rule")) return m.devices.imageRules; if (value.includes("source")) return m.devices.imageSources; if (value.includes("sms")) return m.devices.sms; if (value.includes("image")) return m.devices.images; return key.replaceAll("_", " ");
}
type SmsInfo = { event_id: string; device_id: string; amount: string; currency: string; occurred_at: string; in_window?: boolean };
type SmsVerification = { status: string; method: string | null; sms: SmsInfo | null; source?: "bank" | "instapay" | "both" | null; option_count: number; options: SmsInfo[] };
const smsTone = (value: string) => value === "VERIFIED" ? "success" : value === "AMBIGUOUS" || value === "WAITING" ? "warning" : value === "UNMATCHED" ? "danger" : "neutral";
function SmsBadge({ value }: { value: Json | undefined }) {
  const { messages: m } = useI18n(); const key = typeof value === "string" && value ? value : "NOT_CHECKED";
  return <span className={"badge " + smsTone(key)}><span aria-hidden="true" className="status-dot" />{(m.sms.states as Record<string, string>)[key] || key}</span>;
}

type UnusedSms = { event_id: string; at: string; amount: string; currency: string };

export function SmsVerificationPanel({ id, token, rejected = false, reviewing = false, onRestored }: { id: string; token: string; rejected?: boolean; reviewing?: boolean; onRestored?: () => void }) {
  const { locale, messages: m } = useI18n(); const path = "/receipts/" + encodeURIComponent(id) + "/sms-verification";
  const { data, error, loading } = useApi<SmsVerification>(path, token);
  const [view, setView] = useState<SmsVerification | null>(null); const [busy, setBusy] = useState(false); const [failed, setFailed] = useState<string | false>(false);
  const current = view ?? data; const options = Array.isArray(current?.options) ? current.options : [];
  const toast = useToast();
  // A rejected receipt is left out of the SMS check: Re-check looks for an
  // unused bank SMS with its amount and says plainly what it found.
  const [found, setFound] = useState<UnusedSms[] | null>(null);
  async function lookForSms() {
    setBusy(true); setFailed(false);
    try { const result = await api<{ items?: UnusedSms[] }>("/receipts/" + encodeURIComponent(id) + "/unused-sms", token); setFound(Array.isArray(result?.items) ? result.items : []); }
    catch { setFailed(m.sms.searchFailed); }
    finally { setBusy(false); }
  }
  async function restore(sms: UnusedSms) {
    setBusy(true); setFailed(false);
    try { await api("/receipts/" + encodeURIComponent(id) + "/restore-with-sms", token, { method: "POST", body: JSON.stringify({ sms_event_id: sms.event_id }) }); toast(m.sms.restored); onRestored?.(); }
    catch { setFailed(m.sms.failed); }
    finally { setBusy(false); }
  }
  async function act(init: RequestInit, target = path) {
    setBusy(true); setFailed(false);
    const done = target !== path ? m.feedback.smsRechecked : init.method === "DELETE" ? m.feedback.smsCleared : m.feedback.smsUsed;
    try {
      if (target === path) { setView(await api<SmsVerification>(path, token, init)); toast(done); }
      else {
        // Re-check: say what it found for this receipt, not just that it ran.
        await api(target, token, init); const fresh = await api<SmsVerification>(path, token); setView(fresh);
        if (fresh?.status === "VERIFIED") { toast(m.feedback.smsFound); onRestored?.(); } else toast(m.feedback.smsNotFound, true);
      }
    }
    catch { setFailed(target !== path ? m.sms.searchFailed : m.sms.failed); }
    finally { setBusy(false); }
  }
  if (loading && !current) return <article className="panel wide sms-panel"><p className="hint">{m.sms.loading}</p></article>;
  if (error || !current) return <article className="panel wide sms-panel"><p className="status error" role="alert">{m.sms.unavailable}</p></article>;
  return <article className="panel wide sms-panel" aria-labelledby="sms-title"><div className="section-heading"><div><h2 id="sms-title">{m.sms.title}</h2><p className="subhead">{m.sms.eyebrow}</p></div><SmsBadge value={current.status} /></div>
    <p className="hint">{(m.sms.explain as Record<string, string>)[String(current.status)] || ""}</p>
    {current.sms && <dl className="fact-list">{current.source && <div><dt>{m.sms.source}</dt><dd><span className={"source-tag " + current.source}>{m.sms.sources[current.source]}</span></dd></div>}<div><dt>{m.sms.amount}</dt><dd><Amount amount={current.sms.amount} currency={current.sms.currency} locale={locale} /></dd></div><div><dt>{m.sms.time}</dt><dd><Timestamp value={current.sms.occurred_at} locale={locale} /></dd></div><div><dt>{m.sms.method}</dt><dd>{current.method === "MANUAL" ? m.sms.manual : m.sms.auto}</dd></div></dl>}
    {options.length > 0 && <><h3>{m.sms.options}</h3><ul className="sms-options">{options.map((option) => <li key={option.event_id}><span><Amount amount={option.amount} currency={option.currency} locale={locale} /> · <Timestamp value={option.occurred_at} locale={locale} />{option.in_window === false && <span className="muted"> · {m.sms.outsideWindow}</span>}</span><button disabled={busy} onClick={() => void act({ method: "PUT", body: JSON.stringify({ sms_event_id: option.event_id }) })}>{m.sms.use}</button></li>)}</ul></>}
    {rejected && found !== null && (found.length === 0
      ? <p className="status" role="status">{m.sms.noneForRejected}</p>
      : <div className="sms-found" role="status"><p><strong>{m.sms.foundForRejected}</strong></p><ul className="sms-options">{found.map((sms) => <li key={sms.event_id}><span><Amount amount={sms.amount} currency={sms.currency} locale={locale} /> · <Timestamp value={sms.at} locale={locale} /></span><button type="button" disabled={busy} onClick={() => void restore(sms)}>{m.sms.restoreConfirm}</button></li>)}</ul></div>)}
    <div className="sms-actions"><button className="quiet-button" disabled={busy} onClick={() => void (rejected ? lookForSms() : act({ method: "POST" }, reviewing ? "/receipts/" + encodeURIComponent(id) + "/sms-check" : "/verification/sms/run"))}>{m.sms.recheck}</button>{current.method && <button className="quiet-button" disabled={busy} onClick={() => void act({ method: "DELETE" })}>{m.sms.clear}</button>}</div>
    {failed && <p className="status error" role="alert">{failed}</p>}
  </article>;
}

/** A receipts phone's receipts are checked against the bank SMS of the
 * accounts serving its branch (set in Settings); only money in / out is set
 * here. A bank SMS phone shows the account its messages belong to. */
export function SmsSources({ deviceId, token, branchId, accountId, accounts }: { deviceId: string; token: string; branchId?: string | null; accountId?: string | null; accounts: BankAccount[] | null }) {
  const { messages: m } = useI18n(); const path = "/devices/" + encodeURIComponent(deviceId) + "/sms-sources";
  type Sources = { sms_device_ids: string[]; direction: string };
  const { data, error, loading } = useApi<Sources>(path, token);
  const [saved, setSaved] = useState<string | null>(null); const [busy, setBusy] = useState(false); const [failed, setFailed] = useState(false); const toast = useToast();
  const direction = saved ?? (data?.direction === "OUT" ? "OUT" : "IN");
  async function save(next: string) {
    setBusy(true); setFailed(false);
    try { const done = await api<Sources>(path, token, { method: "PUT", body: JSON.stringify({ sms_device_ids: [], direction: next }) }); setSaved(done.direction === "OUT" ? "OUT" : "IN"); toast(m.feedback.saved); }
    catch { setFailed(true); }
    finally { setBusy(false); }
  }
  const settings = <a href="#/email-settings">{m.bankAccounts.title}</a>;
  const own = accounts?.find((account) => account.id === accountId);
  if (own) return <section className="training-consent"><h3>{m.bankAccounts.smsPhoneTitle}</h3><p className="hint">{m.bankAccounts.smsPhoneOf} <strong><bdi>{own.name}</bdi></strong>. {m.bankAccounts.changeIn} {settings}.</p></section>;
  const serving = accounts ? accountsFor(accounts, branchId).filter((account) => !account.devices.some((device) => device.id === deviceId)) : [];
  return <section className="training-consent"><h3>{m.sms.sourcesTitle}</h3>{loading ? <p className="hint">{m.sms.loading}</p> : error ? <p className="status error" role="alert">{m.sms.unavailable}</p> : <>
    <label>{m.sms.directionLabel}<select value={direction} disabled={busy} onChange={(e) => void save(e.target.value)}><option value="IN">{m.sms.directionIn}</option><option value="OUT">{m.sms.directionOut}</option></select></label>
    {accounts && <p className="hint">{serving.length ? <>{m.bankAccounts.checkedAgainst} {serving.map((account, index) => <span key={account.id}>{index > 0 && "، "}<strong><bdi>{account.name}</bdi></strong></span>)}</> : <>{m.bankAccounts.noneForBranch} {settings}.</>}</p>}
    {failed && <p className="status error" role="alert">{failed}</p>}</>}</section>;
}

type DeviceConfig = { version: number; schema_version: number; settings: Record<string, Json> };
const IMAGE_SOURCE = "receipts";
const AMOUNT_WORDS = ["EGP", "جنيه", "ج.م", "ج م", "L.E"];
function collectors(settings: Record<string, Json>): Record<string, Json> { const value = settings.collectors; return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, Json> : {}; }
function senderList(settings: Record<string, Json>): string { const sms = collectors(settings).sms as Record<string, Json> | undefined; const rules = Array.isArray(sms?.rules) ? sms.rules : []; return rules.map((rule) => (rule as { sender?: { value?: string } })?.sender?.value || "").filter(Boolean).join(", "); }
export function CollectionSettings({ deviceId, token }: { deviceId: string; token: string }) {
  const { messages: m } = useI18n(); const path = "/devices/" + encodeURIComponent(deviceId) + "/configuration";
  const { data, error, loading, reload } = useApi<DeviceConfig>(path, token);
  const [saved, setSaved] = useState<DeviceConfig | null>(null); const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const [draft, setDraft] = useState<{ images: boolean; sms: boolean; senders: string } | null>(null);
  const current = saved ?? data; const settings = current?.settings ?? {}; const parts = collectors(settings);
  const stored = { images: (parts.images as { enabled?: boolean } | undefined)?.enabled === true, sms: (parts.sms as { enabled?: boolean } | undefined)?.enabled === true, senders: senderList(settings) };
  const form = draft ?? stored; const dirty = draft !== null && (draft.images !== stored.images || draft.sms !== stored.sms || draft.senders.trim() !== stored.senders);
  const change = (next: Partial<typeof form>) => { setDraft({ ...form, ...next }); setNotice(null); };
  async function save() {
    if (!current) return;
    const list = form.senders.split(/[,\n]/).map((value) => value.trim()).filter(Boolean).slice(0, 20);
    const next: Record<string, Json> = { ...parts };
    next.images = { enabled: form.images, sources: [{ id: IMAGE_SOURCE, type: "saf_tree" }], rules: [{ id: "all-images", enabled: true, source_id: IMAGE_SOURCE, mime_types: ["image/jpeg", "image/png", "image/webp"] }] };
    // No sender listed: accept any sender, but only messages that show an amount.
    next.sms = { enabled: form.sms, rules: list.length ? list.map((value, index) => ({ id: "sender-" + (index + 1), enabled: true, sender: { mode: "contains", value } })) : [{ id: "any-bank", enabled: true, body: { any_contains: AMOUNT_WORDS } }] };
    setBusy(true); setNotice(null);
    try { setSaved(await api<DeviceConfig>(path, token, { method: "PUT", body: JSON.stringify({ expected_version: current.version, schema_version: 1, settings: { ...settings, collectors: next } }) })); setDraft(null); setNotice({ text: m.devices.collectionSaved, error: false }); }
    catch (err) {
      const conflict = err instanceof ApiError && err.status === 409;
      setNotice({ text: conflict ? m.devices.collectionChanged : m.devices.collectionFailed + (err instanceof Error && err.message ? " (" + err.message + ")" : ""), error: true });
      if (conflict) { setSaved(null); setDraft(null); reload(); }
    }
    finally { setBusy(false); }
  }
  return <section className="training-consent"><h3>{m.devices.collectionTitle}</h3>{loading && !current ? <p className="hint">{m.devices.trainingLoading}</p> : error || !current ? <p className="status error" role="alert">{m.devices.collectionUnavailable}</p> : <>
    <label className="toggle-row"><input type="checkbox" checked={form.images} disabled={busy} onChange={(e) => change({ images: e.target.checked })} />{m.devices.imagesToggle}</label>
    <label className="toggle-row"><input type="checkbox" checked={form.sms} disabled={busy} onChange={(e) => change({ sms: e.target.checked })} />{m.devices.smsToggle}</label>
    {form.sms && <><label>{m.devices.sendersOptional}<input dir="ltr" value={form.senders} maxLength={600} placeholder="CIB, NBE, InstaPay" disabled={busy} onChange={(e) => change({ senders: e.target.value })} /></label>{!form.senders.trim() && <p className="hint">{m.devices.smsAnySender}</p>}</>}
    <div className="button-row"><button type="button" disabled={busy || !dirty} onClick={() => void save()}>{busy ? m.devices.collectionSaving : m.devices.collectionSave}</button>{dirty && !busy && <button type="button" className="quiet-button" onClick={() => { setDraft(null); setNotice(null); }}>{m.link.cancel}</button>}</div>
    {notice ? <p className={"status" + (notice.error ? " error" : "")} role={notice.error ? "alert" : "status"}>{notice.text}</p> : <p className="hint">{m.devices.collectionHint}</p>}</>}</section>;
}

function TrainingConsent({ deviceId, token }: { deviceId: string; token: string }) {
  const { messages: m } = useI18n(); const path = "/devices/" + encodeURIComponent(deviceId) + "/training-consent";
  const { data, error, loading } = useApi<{ enabled: boolean }>(path, token);
  const [enabled, setEnabled] = useState<boolean | null>(null); const [busy, setBusy] = useState(false); const [failed, setFailed] = useState(false); const toast = useToast();
  const current = enabled ?? data?.enabled ?? false;
  async function toggle(next: boolean) {
    setBusy(true); setFailed(false);
    try { const result = await api<{ enabled: boolean }>(path, token, { method: "PUT", body: JSON.stringify({ enabled: next }) }); setEnabled(result.enabled); toast(m.feedback.saved); }
    catch { setFailed(true); }
    finally { setBusy(false); }
  }
  return <section className="training-consent"><h3>{m.devices.training}</h3>{loading ? <p className="hint">{m.devices.trainingLoading}</p> : error ? <p className="status error" role="alert">{m.devices.trainingUnavailable}</p> : <><label className="toggle-row"><input type="checkbox" checked={current} disabled={busy} onChange={(e) => void toggle(e.target.checked)} />{m.devices.trainingToggle}</label><p className="hint">{current ? m.devices.trainingOn : m.devices.trainingOff}</p>{failed && <p className="status error" role="alert">{m.devices.trainingFailed}</p>}</>}</section>;
}


export function Devices({ token }: { token: string }) {
  // The list is short (one page): search filters it here, digits either way.
  const [search, setSearch] = useState(""); const [field, setField] = useState<SearchField>("all");
  const matchesSearch = (device: Record<string, Json>) => { const needle = plainDigits(search.trim()).toLocaleLowerCase(); if (!needle) return true; const seen = field === "device" ? [device.name] : [device.name, device.external_device_id, device.app_version, device.status]; return seen.some((value) => plainDigits(String(value ?? "")).toLocaleLowerCase().includes(needle)); };
  const { locale, messages: m } = useI18n(); const { data, error, loading, reload } = useApi<Page<Record<string, Json>>>("/operations/devices?limit=100", token);
  const [linking, setLinking] = useState("");
  // Which bank accounts check each phone's receipts (set in Settings).
  const accounts = useApi<{ items: BankAccount[] }>("/bank-accounts", token);
  // The newest version any phone runs; a phone behind it likely missed an update.
  const parts = (value: Json | undefined) => String(value ?? "").split(".").map((part) => Number.parseInt(part, 10)).filter((part) => !Number.isNaN(part));
  const older = (a: number[], b: number[]) => { for (let i = 0; i < Math.max(a.length, b.length); i += 1) { if ((a[i] ?? 0) !== (b[i] ?? 0)) return (a[i] ?? 0) < (b[i] ?? 0); } return false; };
  // Each app is released on its own, so compare a phone only with phones
  // running the same app ("0.8.9-receipts" with Receipts, "0.8.9" with Bank SMS).
  const kind = (value: Json | undefined) => String(value ?? "").split("-").slice(1).join("-");
  const newestOf = (value: Json | undefined) => (data?.items ?? []).filter((device) => kind(device.app_version) === kind(value)).map((device) => parts(device.app_version)).filter((p) => p.length > 0).reduce<number[]>((best, p) => (older(best, p) ? p : best), []);
  const behind = (value: Json | undefined) => { const p = parts(value); const top = newestOf(value); return p.length > 0 && top.length > 0 && older(p, top); };
  // Add beside the title; search and the bank SMS phone on one line; phones two by two.
  return <section><PageHeading title={m.pages.devices[0]} description={m.pages.devices[1]} help={contextHelp.devices} actions={<AddDevice token={token} added={(device) => { reload(); setLinking(device.id); }} />} />
    <div className="panel toolbar"><div className="filter-bar"><SearchBar value={search} onChange={setSearch} field={field} onField={setField} fields={["device"]} />{data && data.items.length > 0 && <p className="hint sms-accounts-hint">{m.bankAccounts.devicesHint} <a href="#/email-settings">{m.bankAccounts.title}</a>.</p>}</div></div>
    <Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={m.state.noDevices} />
    {data && <div className="card-list device-list">{data.items.filter(matchesSearch).map((item) => { const id = String(item.id); const name = display(item.name); const collects = (item.configuration && typeof item.configuration === "object" && !Array.isArray(item.configuration) ? item.configuration : {}) as Record<string, Json>; const config = Object.entries(collects); return <article className="record-card device-card" key={id} aria-label={name}>
      <header className="device-head"><div><div className="device-title"><h2>{name}</h2><DeviceBranch id={item.branch_id as string | null | undefined} />{item.app_version ? <span className={"version-tag" + (behind(item.app_version) ? " behind" : "")} title={m.devices.appVersion}><Bidi>{"v" + String(item.app_version).split("-")[0]}</Bidi></span> : null}</div><p className="subhead"><StatusBadge value={String(item.status)} />{item.status === "ACTIVE" && freshness(item.last_seen_at as string | null) !== "fresh" && <> <span className="badge danger device-offline">{item.last_seen_at ? formatMessage(m.devices.offline, { ago: ago(item.last_seen_at as string, locale) }) : m.devices.neverConnected}</span></>} · {m.devices.lastSeen} <Timestamp value={item.last_seen_at as string | null} locale={locale} /></p>{phoneNotes(item.health as unknown as PhoneHealth | null | undefined, m.dashboard, locale).map((note) => <small key={note} className="health-note">{note}</small>)}<p>{m.devices.externalId} <Bidi>{display(item.external_device_id)}</Bidi> · {m.devices.appVersion} <Bidi>{display(item.app_version)}</Bidi>{behind(item.app_version) && <span className="badge warning version-behind">{formatMessage(m.devices.behind, { latest: newestOf(item.app_version).join(".") })}</span>}</p></div>
        <dl><div><dt>{m.devices.configVersion}</dt><dd><Bidi>{display(item.configuration_version)}</Bidi></dd></div><div><dt>{m.devices.transactions}</dt><dd><Bidi>{display(item.transaction_count)}</Bidi></dd></div><div><dt>{m.devices.duplicates}</dt><dd><Bidi>{display(item.duplicate_count)}</Bidi></dd></div><div><dt>{m.devices.needsReview}</dt><dd><Bidi>{display(item.needs_review_count)}</Bidi></dd></div></dl></header>
      <DeviceActions id={id} name={name} status={String(item.status)} branchId={item.branch_id as string | null | undefined} token={token} changed={reload} linkOpen={linking === id} setLinkOpen={(open) => setLinking(open ? id : "")} />
      <details className="device-settings" open><summary>{formatMessage(m.devices.settingsFor, { name })}</summary><div className="device-settings-grid">
        <section className="device-config settings-block"><h3>{m.devices.collection}</h3><dl>{config.map(([key, value]) => <div key={key}><dt>{configurationLabel(key, m)}</dt><dd>{typeof value === "boolean" ? value ? m.common.yes : m.common.no : <Bidi>{display(value)}</Bidi>}</dd></div>)}</dl></section>
        <div className="settings-block"><CollectionSettings deviceId={id} token={token} /></div>
        <div className="settings-block"><SmsSources key={id} deviceId={id} token={token} branchId={item.branch_id as string | null | undefined} accountId={item.bank_account_id as string | null | undefined} accounts={Array.isArray(accounts.data?.items) ? accounts.data.items : null} /></div>
        {/* Training uses receipt images only; a phone that only collects bank SMS has nothing to train on. */}
        {!(collects.sms_enabled === true && collects.images_enabled !== true) && <div className="settings-block"><TrainingConsent deviceId={id} token={token} /></div>}
      </div></details>
    </article>; })}</div>}</section>;
}

export function HelpPage() {
  const { locale, messages: m } = useI18n(); const [search, setSearch] = useState(""); const topics = useMemo(() => getHelpTopics(locale), [locale]);
  const results = useMemo(() => { const needle = search.trim().toLocaleLowerCase(locale); return needle ? topics.filter((topic) => (topic.title + " " + topic.summary).toLocaleLowerCase(locale).includes(needle)) : topics; }, [locale, search, topics]);
  return <section><PageHeading title={m.pages.help[0]} description={m.pages.help[1]} help={contextHelp.help} /><label className="help-search">{m.helpUi.search}<input value={search} onChange={(e) => setSearch(e.target.value)} /></label><div className="help-cards">{results.map((topic) => <article id={topic.id} className="panel help-card" key={topic.id}><h2>{topic.title}</h2><p className="subhead"><Bidi>{topic.id}</Bidi></p><p>{topic.summary}</p><ol>{topic.steps.map((step) => <li key={step}>{step}</li>)}</ol></article>)}</div>{results.length === 0 && <p className="status empty">{m.helpUi.noMatch}</p>}</section>;
}
