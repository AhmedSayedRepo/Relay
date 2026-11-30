import { useState } from "react";
import { FilterCard } from "./components/FilterCard";
import { Link } from "react-router-dom";
import { downloadExport, query } from "./api";
import { PageHeading, Pager, Status } from "./components/Layout";
import { useOnPeriodChange, usePeriod } from "./period";
import { PeriodBar } from "./shiftBar";
import { FilterMenu } from "./components/FilterMenu";
import { SearchBar, type SearchField } from "./components/SearchBar";
import { Icon } from "./components/Brand";
import { Bidi } from "./components/Product";
import { usePersisted } from "./filters";
import { useApi } from "./hooks";
import { useI18n } from "./i18n";
import type { Page } from "./types";

type AuditRow = { candidate_id: string; at: string; action: string; actor: string | null; automatic: boolean; rule: string | null; reason: string | null; amount: string | null; currency: string | null; sender: string | null };
type AuditPage = Page<AuditRow> & { counts?: { all?: number; automatic: number; people: number }; actors?: string[] };

const TONES: Record<string, string> = { confirmed: "success", rejected: "danger", rejected_copy: "danger", sent_back: "warning", not_a_copy: "warning" };

/** Who confirmed, rejected or sent back each receipt, and when. */
export function AuditTrail({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const a = m.audit;
  // The period is the shared one: the same shift, day or range as on the dashboard.
  const { range, key: periodKey } = usePeriod();
  const [actor, setActor] = usePersisted("audit.actor", ""); const [action, setAction] = usePersisted("audit.action", ""); const [offset, setOffset] = usePersisted("audit.offset", 0); const limit = 50;
  const [message, setMessage] = useState("");
  const [search, setSearch] = usePersisted("audit.search", ""); const [field, setField] = usePersisted<SearchField>("audit.searchField", "all");
  const filters = { ...range, actor: actor || undefined, action: action || undefined, search: search.trim() || undefined, search_field: search.trim() ? field : undefined };
  const { data, error, loading } = useApi<AuditPage>("/audit-trail" + query({ ...filters, limit, offset }), token, true);
  const reset = (apply: () => void) => { apply(); setOffset(0); };
  useOnPeriodChange(periodKey, () => setOffset(0));
  const money = (row: AuditRow) => row.amount ? Number(row.amount).toLocaleString(locale === "ar" ? "ar-EG" : "en", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " " + (row.currency || "") : "—";
  const reasons = m.transactions.reasons as Record<string, string>;
  const reasonText = (reason: string | null) => reason ? reasons[reason] ?? reasons["hidden_" + reason] ?? reason : "";
  const ruleText = (rule: string | null) => { if (!rule) return ""; const [base, retry] = rule.split(" · retry:"); return (a.rules[base] ?? base) + (retry ? " · " + a.rules.retry + ": " + retry : ""); };
  const why = (row: AuditRow) => [ruleText(row.rule), reasonText(row.reason)].filter(Boolean).join(" · ") || "—";
  async function exportExcel() { setMessage(m.reports.preparing); try { await downloadExport("/audit-trail/export.xlsx" + query({ ...filters, language: locale }), token); setMessage(m.reports.downloaded); } catch { setMessage(m.reports.failed); } }
  // Export beside the title; search and every filter in one strip.
  return <section><PageHeading title={m.pages.audit[0]} description={m.pages.audit[1]} help="audit-trail" actions={<button type="button" className="quiet-button with-icon" onClick={exportExcel}><Icon name="download" size={18} />{a.export}</button>} />
    <div className="panel toolbar"><PeriodBar token={token}><FilterMenu total={data?.total} search={<SearchBar value={search} onChange={(v) => { setSearch(v); setOffset(0); }} field={field} onField={(f) => { setField(f); setOffset(0); }} fields={["amount", "name", "person"]} />} fields={[
      { key: "by", label: a.by, value: actor, empty: "", set: (v) => reset(() => setActor(v)), options: [["", a.everyone], ["automatic", a.automatic], ["people", a.people], ...(data?.actors ?? []).map((email): [string, string] => [email, email])] },
      { key: "action", label: a.action, value: action, empty: "", set: (v) => reset(() => setAction(v)), options: [["", a.allActions], ...Object.entries(a.actions)] },
    ]} /></PeriodBar>
      <p className="hint">{a.hint}</p>{message && <p className="hint" role="status">{message}</p>}</div>
    {data && <div className="metric-grid strip">
      <FilterCard label={a.total} value={<Bidi>{data.counts?.all ?? data.total}</Bidi>} active={!actor} onPick={() => reset(() => setActor(""))} />
      <FilterCard tone="duplicate" label={a.relay} value={<Bidi>{data.counts?.automatic ?? 0}</Bidi>} active={actor === "automatic"} onPick={() => reset(() => setActor(actor === "automatic" ? "" : "automatic"))} />
      <FilterCard tone="review" label={a.people} value={<Bidi>{data.counts?.people ?? 0}</Bidi>} active={actor === "people"} onPick={() => reset(() => setActor(actor === "people" ? "" : "people"))} />
    </div>}
    <Status loading={loading} error={error} empty={data?.total === 0} emptyMessage={a.empty} />
    {data && data.total > 0 && <div className="table-wrap"><table><thead><tr><th>{a.time}</th><th>{a.action}</th><th>{a.by}</th><th>{a.why}</th><th>{a.amount}</th><th>{a.sender}</th><th>{a.receipt}</th></tr></thead><tbody>{data.items.map((row) => <tr key={row.candidate_id + row.action + row.at}>
      <td data-label={a.time}><Bidi>{new Date(row.at).toLocaleString(locale === "ar" ? "ar-EG" : "en", { dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Cairo" })}</Bidi></td>
      <td data-label={a.action}><span className={"badge " + (TONES[row.action] ?? "warning")}>{a.actions[row.action] ?? row.action}</span></td>
      <td data-label={a.by}>{row.automatic ? <span className="source-tag both">{a.automatic}</span> : <Bidi>{row.actor || "—"}</Bidi>}</td>
      <td data-label={a.why}><small>{why(row)}</small></td>
      <td data-label={a.amount}><Bidi>{money(row)}</Bidi></td>
      <td data-label={a.sender}><Bidi>{row.sender || "—"}</Bidi></td>
      <td data-label={a.receipt}><Link to={"/transactions/" + row.candidate_id}>{a.open}</Link></td>
    </tr>)}</tbody></table></div>}
    {data && <Pager total={data.total} limit={limit} offset={offset} setOffset={setOffset} />}
  </section>;
}
