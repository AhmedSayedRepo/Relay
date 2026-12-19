import { Fragment, useEffect, useState } from "react";
import { FilterCard } from "./components/FilterCard";
import { usePersisted } from "./filters";
import { Link } from "react-router-dom";
import { query } from "./api";
import { PageHeading, Pager, Status } from "./components/Layout";
import { useOnPeriodChange, usePeriod } from "./period";
import { PeriodBar } from "./shiftBar";
import { FilterMenu } from "./components/FilterMenu";
import { SearchBar, type SearchField } from "./components/SearchBar";
import { Bidi } from "./components/Product";
import { ConnectionLog } from "./connectionLog";
import { contextHelp } from "./help/topics";
import { useApi } from "./hooks";
import { formatMessage, useI18n } from "./i18n";
import type { Json, Page } from "./types";
import { DelayDetail, duration, type SmsDelay } from "./smsDelay";

type BankSmsRow = { event_id: string; device_id: string; device_name: string; sender: string | null; source?: "bank" | "instapay" | "both"; occurred_at: string; amount: string | null; currency: string | null; status: "MATCHED" | "UNUSED" | "NO_AMOUNT"; candidate_id: string | null; reason?: "waiting" | "rejected" | "hidden" | "receipt_used" | "no_receipt" | null; reason_candidate_id?: string | null; delay?: SmsDelay | null };
type BankSmsPage = Page<BankSmsRow> & { counts?: Record<string, number>; unused_totals?: { currency: string; amount: string }[] };

/** Every bank SMS the SMS phone received, and whether it confirmed a receipt. */
export function BankSms({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const b = m.bankSms;
  // The period is the shared one: the same shift, day or range as on the dashboard.
  const { range, key: periodKey } = usePeriod();
  const [device, setDevice] = usePersisted("sms.device", ""); const [status, setStatus] = usePersisted("sms.status", ""); const [offset, setOffset] = usePersisted("sms.offset", 0); const limit = 50;
  const [search, setSearch] = usePersisted("sms.search", ""); const [field, setField] = usePersisted<SearchField>("sms.searchField", "all");
  const filters = { ...range, device_id: device || undefined, search: search.trim() || undefined, search_field: search.trim() ? field : undefined };
  const { data, error, loading } = useApi<BankSmsPage>("/bank-sms" + query({ ...filters, status: status || undefined, limit, offset }), token, true);
  const phones = useApi<Page<Record<string, Json>>>("/operations/devices?limit=100", token, true).data?.items ?? [];
  // SMS phones check in every 15 minutes: two missed check-ins (30 minutes) count as not connected.
  const smsPhones = phones.filter((item) => { const settings = item.configuration; return typeof settings === "object" && settings !== null && !Array.isArray(settings) && (settings as Record<string, Json>).sms_enabled === true; });
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const timer = window.setInterval(() => setNow(Date.now()), 60_000); return () => window.clearInterval(timer); }, []);
  const connection = (seen: Json | undefined) => {
    const at = typeof seen === "string" ? Date.parse(seen) : NaN;
    if (Number.isNaN(at)) return { on: false, text: b.neverSeen };
    if (now - at < 30 * 60 * 1000) return { on: true, text: b.connected };
    return { on: false, text: formatMessage(b.disconnected, { time: new Date(at).toLocaleString(locale === "ar" ? "ar-EG" : "en", { dateStyle: "short", timeStyle: "short", timeZone: "Africa/Cairo" }) }) };
  };
  const labels: Record<string, string> = { MATCHED: b.matched, UNUSED: b.unused, NO_AMOUNT: b.noAmount };
  const tone: Record<string, string> = { MATCHED: "success", UNUSED: "warning", NO_AMOUNT: "neutral" };
  const cardTone: Record<string, string> = { MATCHED: "", UNUSED: "review", NO_AMOUNT: "muted" };
  const money = (amount: string | null, currency: string | null) => amount ? Number(amount).toLocaleString(locale === "ar" ? "ar-EG" : "en", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " " + (currency || "") : "—";
  const reset = (apply: () => void) => { apply(); setOffset(0); };
  const [opened, setOpened] = useState("");
  useOnPeriodChange(periodKey, () => setOffset(0));
  // Phone status beside the title; search and every filter in one strip.
  return <section><PageHeading title={m.pages.bankSms[0]} description={m.pages.bankSms[1]} help={contextHelp.devices} actions={phones.length > 0 ? <><ConnectionLog token={token} phones={phones.map((item) => ({ id: String(item.id), name: String(item.name ?? ""), sms: smsPhones.includes(item) }))} />{smsPhones.length > 0 && <div className="phone-status" title={b.connectionHint}>{smsPhones.map((item) => { const state = connection(item.last_seen_at); return <span key={String(item.id)} className={"badge " + (state.on ? "success" : "danger")}>{String(item.name ?? "")}: {state.text}</span>; })}</div>}</> : undefined} />
    <div className="panel toolbar"><PeriodBar token={token}><FilterMenu total={data?.total} search={<SearchBar value={search} onChange={(v) => reset(() => setSearch(v))} field={field} onField={(f) => reset(() => setField(f))} fields={["amount", "name", "device"]} />} fields={[
      { key: "phone", label: b.phone, value: device, empty: "", set: (v) => reset(() => setDevice(v)), options: [["", b.allPhones], ...phones.map((item): [string, string] => [String(item.id), String(item.name ?? "")])] },
      { key: "status", label: b.status, value: status, empty: "", set: (v) => reset(() => setStatus(v)), options: [["", b.allStatuses], ...Object.entries(labels)] },
    ]} /></PeriodBar>
      <p className="hint">{b.hint}</p></div>
    {data && <div className="metric-grid strip">
      {(["MATCHED", "UNUSED", "NO_AMOUNT"] as const).map((key) => <FilterCard key={key} tone={cardTone[key]} label={labels[key]} value={<Bidi>{Number(data.counts?.[key]) || 0}</Bidi>} active={status === key} onPick={() => reset(() => setStatus(status === key ? "" : key))} />)}
      <FilterCard tone="money review" label={b.unusedMoney} value={<Bidi>{(data.unused_totals ?? []).map((item) => money(item.amount, item.currency)).join(" · ") || "0"}</Bidi>} active={status === "UNUSED"} onPick={() => reset(() => setStatus(status === "UNUSED" ? "" : "UNUSED"))} />
    </div>}
    <Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={b.empty} />
    {data && data.total > 0 && <div className="table-wrap"><table><thead><tr><th>{b.time}</th><th>{b.phone}</th><th>{b.sender}</th><th>{b.source}</th><th>{b.amount}</th><th>{b.status}</th><th>{b.receipt}</th></tr></thead><tbody>{data.items.map((row) => <Fragment key={row.event_id}><tr>
      <td data-label={b.time}><Bidi>{new Date(row.occurred_at).toLocaleString(locale === "ar" ? "ar-EG" : "en", { dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Cairo" })}</Bidi>
        {row.delay?.late && <button type="button" className="badge warning sms-late" aria-expanded={opened === row.event_id} onClick={() => setOpened(opened === row.event_id ? "" : row.event_id)}>{formatMessage(b.lateBy, { time: duration(row.delay.total_seconds, b) })}</button>}</td>
      <td data-label={b.phone}>{row.device_name}</td>
      <td data-label={b.sender}><Bidi>{row.sender || "—"}</Bidi></td>
      <td data-label={b.source}>{row.source ? <span className={"source-tag " + row.source}>{m.sms.sources[row.source]}</span> : "—"}</td>
      <td data-label={b.amount}><Bidi>{money(row.amount, row.currency)}</Bidi></td>
      <td data-label={b.status}><span className={"badge " + tone[row.status]}>{labels[row.status]}</span></td>
      <td data-label={b.receipt}>{row.candidate_id ? <Link to={"/transactions/" + row.candidate_id}>{b.openReceipt}</Link> : row.reason ? <span className="sms-why"><small>{b.reasons[row.reason]}</small>{row.reason_candidate_id && <Link to={"/transactions/" + row.reason_candidate_id}>{b.openReceipt}</Link>}</span> : "—"}</td>
    </tr>{opened === row.event_id && row.delay && <tr className="sms-delay-row"><td colSpan={7}><DelayDetail delay={row.delay} /></td></tr>}</Fragment>)}</tbody></table></div>}
    {data && <Pager total={data.total} limit={limit} offset={offset} setOffset={setOffset} />}
  </section>;
}
