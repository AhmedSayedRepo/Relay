import { useEffect, useState } from "react";
import { usePersisted } from "./filters";
import { Link } from "react-router-dom";
import { query } from "./api";
import { DateTimeFields, PageHeading, Pager, Status } from "./components/Layout";
import { SearchBar, type SearchField } from "./components/SearchBar";
import { Bidi } from "./components/Product";
import { contextHelp } from "./help/topics";
import { cairoDate, useApi } from "./hooks";
import { formatMessage, useI18n } from "./i18n";
import type { Json, Page } from "./types";

type BankSmsRow = { event_id: string; device_id: string; device_name: string; sender: string | null; source?: "bank" | "instapay" | "both"; occurred_at: string; amount: string | null; currency: string | null; status: "MATCHED" | "UNUSED" | "NO_AMOUNT"; candidate_id: string | null; reason?: "waiting" | "rejected" | "hidden" | "receipt_used" | "no_receipt" | null; reason_candidate_id?: string | null };
type BankSmsPage = Page<BankSmsRow> & { counts?: Record<string, number>; unused_totals?: { currency: string; amount: string }[] };

/** Every bank SMS the SMS phone received, and whether it confirmed a receipt. */
export function BankSms({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const b = m.bankSms;
  const [dateFrom, setDateFrom] = usePersisted("day.dateFrom", () => cairoDate()); const [dateTo, setDateTo] = usePersisted("day.dateTo", () => cairoDate());
  const [timeFrom, setTimeFrom] = usePersisted("day.timeFrom", "00:00"); const [timeTo, setTimeTo] = usePersisted("day.timeTo", "23:59");
  const [device, setDevice] = usePersisted("sms.device", ""); const [status, setStatus] = usePersisted("sms.status", ""); const [offset, setOffset] = usePersisted("sms.offset", 0); const limit = 50;
  const [search, setSearch] = usePersisted("sms.search", ""); const [field, setField] = usePersisted<SearchField>("sms.searchField", "all");
  const filters = { date_from: dateFrom, date_to: dateTo, time_from: timeFrom || undefined, time_to: timeTo || undefined, device_id: device || undefined, search: search.trim() || undefined, search_field: search.trim() ? field : undefined };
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
  const money = (amount: string | null, currency: string | null) => amount ? Number(amount).toLocaleString(locale === "ar" ? "ar-EG" : "en", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " " + (currency || "") : "—";
  const reset = (apply: () => void) => { apply(); setOffset(0); };
  // Phone status beside the title; search and every filter in one strip.
  return <section><PageHeading title={m.pages.bankSms[0]} description={m.pages.bankSms[1]} help={contextHelp.devices} actions={smsPhones.length > 0 ? <div className="phone-status" title={b.connectionHint}>{smsPhones.map((item) => { const state = connection(item.last_seen_at); return <span key={String(item.id)} className={"badge " + (state.on ? "success" : "danger")}>{String(item.name ?? "")}: {state.text}</span>; })}</div> : undefined} />
    <div className="panel toolbar"><div className="filter-bar"><SearchBar value={search} onChange={(v) => reset(() => setSearch(v))} field={field} onField={(f) => reset(() => setField(f))} fields={["amount", "name", "device"]} /><DateTimeFields dateFrom={dateFrom} dateTo={dateTo} timeFrom={timeFrom} timeTo={timeTo} set={(df, dt, tf, tt) => reset(() => { setDateFrom(df); setDateTo(dt); setTimeFrom(tf); setTimeTo(tt); })} />
      <label>{b.phone}<select value={device} onChange={(e) => reset(() => setDevice(e.target.value))}><option value="">{b.allPhones}</option>{phones.map((item) => <option key={String(item.id)} value={String(item.id)}>{String(item.name ?? "")}</option>)}</select></label>
      <label>{b.status}<select value={status} onChange={(e) => reset(() => setStatus(e.target.value))}><option value="">{b.allStatuses}</option>{Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label></div>
      <p className="hint">{b.hint}</p></div>
    {data && <div className="metric-grid strip">
      {(["MATCHED", "UNUSED", "NO_AMOUNT"] as const).map((key) => <article key={key} className="metric"><span>{labels[key]}</span><strong><Bidi>{Number(data.counts?.[key]) || 0}</Bidi></strong></article>)}
      <article className="metric money"><span>{b.unusedMoney}</span><strong><Bidi>{(data.unused_totals ?? []).map((item) => money(item.amount, item.currency)).join(" · ") || "0"}</Bidi></strong></article>
    </div>}
    <Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={b.empty} />
    {data && data.total > 0 && <div className="table-wrap"><table><thead><tr><th>{b.time}</th><th>{b.phone}</th><th>{b.sender}</th><th>{b.source}</th><th>{b.amount}</th><th>{b.status}</th><th>{b.receipt}</th></tr></thead><tbody>{data.items.map((row) => <tr key={row.event_id}>
      <td data-label={b.time}><Bidi>{new Date(row.occurred_at).toLocaleString(locale === "ar" ? "ar-EG" : "en", { dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Cairo" })}</Bidi></td>
      <td data-label={b.phone}>{row.device_name}</td>
      <td data-label={b.sender}><Bidi>{row.sender || "—"}</Bidi></td>
      <td data-label={b.source}>{row.source ? <span className={"source-tag " + row.source}>{m.sms.sources[row.source]}</span> : "—"}</td>
      <td data-label={b.amount}><Bidi>{money(row.amount, row.currency)}</Bidi></td>
      <td data-label={b.status}><span className={"badge " + tone[row.status]}>{labels[row.status]}</span></td>
      <td data-label={b.receipt}>{row.candidate_id ? <Link to={"/transactions/" + row.candidate_id}>{b.openReceipt}</Link> : row.reason ? <span className="sms-why"><small>{b.reasons[row.reason]}</small>{row.reason_candidate_id && <Link to={"/transactions/" + row.reason_candidate_id}>{b.openReceipt}</Link>}</span> : "—"}</td>
    </tr>)}</tbody></table></div>}
    {data && <Pager total={data.total} limit={limit} offset={offset} setOffset={setOffset} />}
  </section>;
}
