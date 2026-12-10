import { useState, type CSSProperties, type FormEvent } from "react";
import { api, ApiError } from "./api";
import { Icon, RelayMark } from "./components/Brand";
import { fitLogo, PRESETS, shades, type Branding } from "./branding";
import { PageHeading, Status } from "./components/Layout";
import { contextHelp } from "./help/topics";
import { useApi } from "./hooks";
import { PlatformNotices } from "./notices";
import { formatMessage, useI18n } from "./i18n";

/** A company as the platform owner sees it: numbers only, never receipts. */
export type PlatformCompany = {
  id: string; name: string; name_ar: string | null; status: "ACTIVE" | "SUSPENDED"; created_at: string;
  owner_email: string | null; owner_pending: boolean; branches: number; devices: number; users: number; receipts_month: number; last_activity: string | null;
  plan: { id: string; name: string } | null; paid_until: string | null; billing: Billing; stops_on: string | null; billing_active?: boolean;
};
/** none: no plan (unlimited, never ends); due: ends within 7 days; grace: ended, stops on stops_on. */
export type Billing = "none" | "active" | "due" | "grace" | "stopped";
export type Plan = { id: string; name: string; price: number; max_devices: number | null; max_branches: number | null; max_users: number | null; companies: number };
type Payment = { id: string; paid_on: string; amount: number; months: number; note: string | null };
type Subscription = { plan_id: string | null; paid_until: string | null; billing_active?: boolean; payments: Payment[] };
export type SignupRequest = { id: string; company_name: string; contact_name: string; email: string; phone: string; branches: number; notes: string | null; created_at: string };
type PlatformEmail = { sender_name: string; sender_email: string; password_set: boolean };

const number = (value: number, locale: string) => new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en-GB").format(value);
const when = (value: string, locale: string) => new Intl.DateTimeFormat(locale === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Africa/Cairo" }).format(new Date(value));
const day = (value: string, locale: string) => new Intl.DateTimeFormat(locale === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "Africa/Cairo" }).format(new Date(value));

type Tab = "companies" | "messages" | "plans" | "requests" | "email";
const shortDay = (value: string, locale: string) => day(value + "T12:00:00Z", locale);

/** The platform owner's page: companies, sign-up requests, the platform's sender. */
export function PlatformPage({ token }: { token: string }) {
  const { messages: m } = useI18n(); const p = m.platform;
  const [tab, setTab] = useState<Tab>("companies"); const [round, setRound] = useState(0);
  const companies = useApi<{ items: PlatformCompany[] }>("/platform/companies?r=" + round, token);
  const requests = useApi<{ items: SignupRequest[] }>("/platform/requests?r=" + round, token);
  const waiting = requests.data?.items.length ?? 0;
  const reload = () => setRound((value) => value + 1);
  return <section><PageHeading title={p.title} description={p.intro} help={contextHelp.help} />
    <div className="platform-tabs" role="tablist">
      {(["companies", "messages", "plans", "requests", "email"] as const).map((key) => <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? "on" : ""} onClick={() => setTab(key)}>
        {p.tabs[key]}{key === "requests" && waiting > 0 && <span className="count-pill danger">{waiting}</span>}</button>)}
    </div>
    {tab === "companies" && <Companies token={token} items={companies.data?.items} loading={companies.loading} error={companies.error} reload={reload} />}
    {tab === "messages" && <PlatformNotices token={token} companies={companies.data?.items ?? []} />}
    {tab === "plans" && <Plans token={token} />}
    {tab === "requests" && <Requests token={token} items={requests.data?.items} loading={requests.loading} error={requests.error} reload={reload} />}
    {tab === "email" && <PlatformEmailCard token={token} />}
  </section>;
}

function Companies({ token, items, loading, error, reload }: { token: string; items?: PlatformCompany[]; loading: boolean; error: string; reload: () => void }) {
  const { locale, messages: m } = useI18n(); const p = m.platform;
  const [adding, setAdding] = useState(false); const [busy, setBusy] = useState(""); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const [open, setOpen] = useState("");
  async function toggle(company: PlatformCompany) {
    const name = locale === "ar" ? company.name_ar || company.name : company.name;
    if (company.status === "ACTIVE" && !window.confirm(formatMessage(p.suspendConfirm, { name }))) return;
    setBusy(company.id);
    try { await api("/platform/companies/" + company.id, token, { method: "PATCH", body: JSON.stringify({ status: company.status === "ACTIVE" ? "SUSPENDED" : "ACTIVE" }) }); reload(); }
    catch { setNotice({ text: p.failed, error: true }); } finally { setBusy(""); }
  }
  return <>
    <div className="platform-bar"><button type="button" onClick={() => { setAdding((value) => !value); setNotice(null); }} aria-expanded={adding}><Icon name="plus" size={18} />{p.add}</button></div>
    {adding && <AddCompany token={token} done={(text) => { setAdding(false); setNotice({ text, error: false }); reload(); }} cancel={() => setAdding(false)} />}
    {notice && <p className={"status" + (notice.error ? " error" : "")} role="status">{notice.text}</p>}
    <Status loading={loading && !items} error={error} />
    <ul className="company-grid">{(items ?? []).map((company) => <li key={company.id} className={"panel company-card" + (company.status === "SUSPENDED" ? " paused" : "")}>
      <div className="company-head"><span className="company-icon" aria-hidden="true"><Icon name="company" size={20} /></span>
        <div><strong><bdi>{locale === "ar" ? company.name_ar || company.name : company.name}</bdi></strong><small>{formatMessage(p.since, { date: day(company.created_at, locale) })}</small></div>
        <span className={"badge " + (company.status === "ACTIVE" ? "success" : "warning")}>{company.status === "ACTIVE" ? p.active : p.suspended}</span>
        <button type="button" className="icon-button edit-company" aria-label={p.editDetails} title={p.editDetails} aria-expanded={open === "edit:" + company.id} onClick={() => setOpen(open === "edit:" + company.id ? "" : "edit:" + company.id)}><Icon name="edit" size={16} /></button></div>
      {open === "edit:" + company.id && <CompanyDetailsPanel token={token} company={company} done={() => { setOpen(""); reload(); }} />}
      <dl className="company-stats">
        <div><dt>{p.branches}</dt><dd>{number(company.branches, locale)}</dd></div>
        <div><dt>{p.devices}</dt><dd>{number(company.devices, locale)}</dd></div>
        <div><dt>{p.users}</dt><dd>{number(company.users, locale)}</dd></div>
        <div><dt>{p.receipts}</dt><dd>{number(company.receipts_month, locale)}</dd></div>
      </dl>
      <p className="company-meta"><span>{p.owner_}: <bdi dir="ltr">{company.owner_email ?? "—"}</bdi>{company.owner_pending && <em> · {p.invited}</em>}{(company.owner_pending || !company.owner_email) && <> · <button type="button" className="text-button invite-again" aria-expanded={open === "inv:" + company.id} onClick={() => setOpen(open === "inv:" + company.id ? "" : "inv:" + company.id)}>{p.inviteAgain}</button></>}</span>
        <span>{company.last_activity ? formatMessage(p.lastActive, { time: when(company.last_activity, locale) }) : p.never}</span></p>
      <BillingLine company={company} />
      <div className="company-actions"><button type="button" className="quiet-button" aria-expanded={open === company.id} onClick={() => setOpen(open === company.id ? "" : company.id)}>{m.billing.subscription}</button>
        <button type="button" className="quiet-button" aria-expanded={open === "look:" + company.id} onClick={() => setOpen(open === "look:" + company.id ? "" : "look:" + company.id)}>{m.branding.look}</button>
        <button type="button" className="quiet-button" aria-expanded={open === "set:" + company.id} onClick={() => setOpen(open === "set:" + company.id ? "" : "set:" + company.id)}>{m.companySettings.button}</button>
        <button type="button" className={company.status === "ACTIVE" ? "quiet-button danger-text" : ""} disabled={busy === company.id} onClick={() => void toggle(company)}>{company.status === "ACTIVE" ? p.suspend : p.resume}</button></div>
      {open === company.id && <SubscriptionPanel token={token} company={company} done={reload} />}
      {open === "look:" + company.id && <BrandingPanel token={token} company={company} />}
      {open === "set:" + company.id && <CompanySettingsPanel token={token} company={company} />}
      {open === "inv:" + company.id && <InviteAgainPanel token={token} company={company} done={() => { setOpen(""); reload(); }} />}
    </li>)}</ul>
  </>;
}

function AddCompany({ token, done, cancel }: { token: string; done: (notice: string) => void; cancel: () => void }) {
  const { messages: m } = useI18n(); const p = m.platform;
  const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget); setBusy(true); setError("");
    const body = { name: String(form.get("name") ?? "").trim(), name_ar: String(form.get("name_ar") ?? "").trim() || null, owner_email: String(form.get("owner_email") ?? "").trim().toLowerCase() };
    try { await api("/platform/companies", token, { method: "POST", body: JSON.stringify(body) }); done(formatMessage(p.created, { name: body.name, email: body.owner_email })); }
    catch (failure) { setError(failure instanceof ApiError && failure.status === 409 ? p.noEmail : p.failed); } finally { setBusy(false); }
  }
  return <form className="panel form-panel add-company" onSubmit={(event) => void submit(event)}>
    <h2>{p.addTitle}</h2>
    <div className="form-row"><label>{p.name}<input name="name" required maxLength={120} disabled={busy} /></label><label>{p.nameAr}<input name="name_ar" maxLength={120} disabled={busy} dir="rtl" /></label></div>
    <label>{p.owner}<input name="owner_email" type="email" dir="ltr" required maxLength={254} disabled={busy} placeholder="owner@company.com" /></label>
    <p className="hint">{p.ownerHint}</p>
    {error && <p className="status error" role="alert">{error}</p>}
    <div className="form-actions"><button type="submit" disabled={busy}>{p.create}</button><button type="button" className="quiet-button" disabled={busy} onClick={cancel}>{p.cancel}</button></div>
  </form>;
}

function Requests({ token, items, loading, error, reload }: { token: string; items?: SignupRequest[]; loading: boolean; error: string; reload: () => void }) {
  const { locale, messages: m } = useI18n(); const p = m.platform;
  const [busy, setBusy] = useState(""); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  async function decide(request: SignupRequest, approve: boolean) {
    setBusy(request.id); setNotice(null);
    try {
      await api(`/platform/requests/${request.id}/${approve ? "approve" : "reject"}`, token, { method: "POST" });
      setNotice({ text: approve ? formatMessage(p.approved, { name: request.company_name }) : p.rejectedDone, error: false }); reload();
    } catch (failure) { setNotice({ text: failure instanceof ApiError && failure.status === 409 ? p.noEmail : p.failed, error: true }); } finally { setBusy(""); }
  }
  return <>
    {notice && <p className={"status" + (notice.error ? " error" : "")} role="status">{notice.text}</p>}
    <Status loading={loading && !items} error={error} />
    {items && items.length === 0 && <div className="panel all-clear"><Icon name="check" size={26} /><p>{p.requestsNone}</p></div>}
    <ul className="request-list">{(items ?? []).map((request) => <li key={request.id} className="panel request-card">
      <div className="company-head"><span className="company-icon" aria-hidden="true"><Icon name="company" size={20} /></span>
        <div><strong><bdi>{request.company_name}</bdi></strong><small>{formatMessage(p.received, { time: when(request.created_at, locale) })}</small></div></div>
      <dl className="request-facts">
        <div><dt>{p.contact}</dt><dd><bdi>{request.contact_name}</bdi></dd></div>
        <div><dt>{m.signup.email}</dt><dd><bdi dir="ltr">{request.email}</bdi></dd></div>
        <div><dt>{p.phone}</dt><dd><bdi dir="ltr">{request.phone}</bdi></dd></div>
        <div><dt>{p.branchCount}</dt><dd>{number(request.branches, locale)}</dd></div>
        {request.notes && <div className="wide"><dt>{p.notes}</dt><dd>{request.notes}</dd></div>}
      </dl>
      <div className="company-actions"><button type="button" disabled={busy === request.id} onClick={() => void decide(request, true)}>{p.approve}</button><button type="button" className="quiet-button danger-text" disabled={busy === request.id} onClick={() => void decide(request, false)}>{p.reject}</button></div>
    </li>)}</ul>
  </>;
}

function PlatformEmailCard({ token }: { token: string }) {
  const { messages: m } = useI18n(); const p = m.platform; const e = m.emailSettings;
  const { data } = useApi<PlatformEmail>("/platform/email", token);
  const [busy, setBusy] = useState(false); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget); setBusy(true); setNotice(null);
    const body = { sender_name: String(form.get("sender_name") ?? "").trim(), sender_email: String(form.get("sender_email") ?? "").trim(), app_password: String(form.get("app_password") ?? "") || null };
    try { await api("/platform/email", token, { method: "PUT", body: JSON.stringify(body) }); setNotice({ text: e.saved, error: false }); }
    catch (failure) { setNotice({ text: failure instanceof ApiError && failure.status === 409 ? e.passwordNeeded : e.saveFailed, error: true }); } finally { setBusy(false); }
  }
  async function test() {
    setBusy(true); setNotice(null);
    try { const result = await api<{ sent_to: string }>("/platform/email/test", token, { method: "POST" }); setNotice({ text: formatMessage(e.testSent, { email: result.sent_to }), error: false }); }
    catch { setNotice({ text: e.unreachable, error: true }); } finally { setBusy(false); }
  }
  return <form key={data?.sender_email ?? "new"} className="panel form-panel platform-mail" onSubmit={(event) => void submit(event)}>
    <p className={"badge " + (data?.password_set ? "success" : "warning")}>{data?.password_set ? e.source.portal : e.source.none}</p>
    <p className="hint">{p.emailHint}</p>
    <div className="form-row"><label>{e.senderName}<input name="sender_name" defaultValue={data?.sender_name ?? ""} maxLength={120} required disabled={busy} placeholder="Relay" /></label>
      <label>{e.senderEmail}<input name="sender_email" type="email" dir="ltr" defaultValue={data?.sender_email ?? ""} maxLength={254} required disabled={busy} placeholder="name@gmail.com" /></label></div>
    <label>{e.appPassword}<input name="app_password" type="password" dir="ltr" autoComplete="new-password" maxLength={200} disabled={busy} placeholder={data?.password_set ? e.passwordKept : "xxxx xxxx xxxx xxxx"} /></label>
    {notice && <p className={"status" + (notice.error ? " error" : "")} role="status">{notice.text}</p>}
    <div className="form-actions"><button type="submit" disabled={busy}>{e.save}</button><button type="button" className="quiet-button" disabled={busy || !data?.password_set} onClick={() => void test()}>{e.test}</button></div>
  </form>;
}

/** The company's subscription in one line: its plan and until when. */
function BillingLine({ company }: { company: PlatformCompany }) {
  const { locale, messages: m } = useI18n(); const b = m.billing;
  const until = company.paid_until ? shortDay(company.paid_until, locale) : "";
  const text = company.billing_active === false ? b.noEnd : company.billing === "none" ? b.noPlan
    : company.billing === "due" ? formatMessage(b.dueSoon, { date: until })
    : company.billing === "grace" ? formatMessage(b.expired, { date: until, stop: company.stops_on ? shortDay(company.stops_on, locale) : "" })
    : company.billing === "stopped" ? b.stopped : formatMessage(b.paidUntil, { date: until });
  const tone = company.billing_active === false ? "success" : company.billing === "active" ? "success" : company.billing === "none" ? "" : company.billing === "due" ? "warning" : "danger";
  return <p className={"billing-line " + tone}><Icon name="calendar" size={16} /><span>{company.plan && <strong><bdi>{company.plan.name}</bdi> · </strong>}{text}</span></p>;
}

function SubscriptionPanel({ token, company, done }: { token: string; company: PlatformCompany; done: () => void }) {
  const { locale, messages: m } = useI18n(); const b = m.billing;
  const [round, setRound] = useState(0);
  const plans = useApi<{ items: Plan[] }>("/platform/plans", token).data?.items ?? [];
  const sub = useApi<Subscription>(`/platform/companies/${company.id}/subscription?r=${round}`, token).data;
  const [busy, setBusy] = useState(false); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "Africa/Cairo" });
  // The plan is saved as soon as it is chosen (no button of its own).
  async function choose(plan: string) {
    setBusy(true); setNotice(null);
    try { await api(`/platform/companies/${company.id}/plan`, token, { method: "PUT", body: JSON.stringify({ plan_id: plan || null }) }); setNotice({ text: b.planSaved, error: false }); setRound((value) => value + 1); done(); }
    catch { setNotice({ text: m.platform.failed, error: true }); } finally { setBusy(false); }
  }
  async function pay(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const element = event.currentTarget; const form = new FormData(element); setBusy(true); setNotice(null);
    const body = { amount: Number(form.get("amount")), months: Number(form.get("months")), paid_on: String(form.get("paid_on") || today), note: String(form.get("note") ?? "").trim() || null };
    try {
      const result = await api<{ paid_until: string }>(`/platform/companies/${company.id}/payments`, token, { method: "POST", body: JSON.stringify(body) });
      setNotice({ text: formatMessage(b.recorded, { date: shortDay(result.paid_until, locale) }), error: false }); element.reset(); setRound((value) => value + 1); done();
    } catch { setNotice({ text: m.platform.failed, error: true }); } finally { setBusy(false); }
  }
  const billed = sub?.billing_active !== false;
  async function change(body: { billing_active?: boolean; paid_until?: string }, text: string) {
    setBusy(true); setNotice(null);
    try { await api(`/platform/companies/${company.id}/subscription`, token, { method: "PUT", body: JSON.stringify(body) }); setNotice({ text, error: false }); setRound((value) => value + 1); done(); }
    catch { setNotice({ text: m.platform.failed, error: true }); } finally { setBusy(false); }
  }
  return <div className="subscription-panel">
    <label className="checkbox billing-switch"><input type="checkbox" checked={billed} disabled={busy || !sub} onChange={(event) => void change({ billing_active: event.target.checked }, event.target.checked ? b.billingOn : b.billingOff)} /><span><strong>{b.billingActive}</strong><small>{billed ? b.billingActiveHint : b.billingOffHint}</small></span></label>
    <div className="plan-choice">
      <label>{b.plan}<select name="plan" key={sub?.plan_id ?? "none"} defaultValue={sub?.plan_id ?? ""} disabled={busy} onChange={(event) => void choose(event.target.value)}>
        <option value="">{b.noPlanOption}</option>
        {plans.map((plan) => <option key={plan.id} value={plan.id}>{plan.name} · {formatMessage(b.perMonth, { price: number(plan.price, locale) })}</option>)}
      </select></label>
    </div>
    {billed && sub?.plan_id && <form className="end-date" key={sub.paid_until ?? "none"} onSubmit={(event) => { event.preventDefault(); const value = String(new FormData(event.currentTarget).get("paid_until") ?? ""); if (value) void change({ paid_until: value }, formatMessage(b.endSaved, { date: shortDay(value, locale) })); }}>
      <label>{b.endsOn}<input name="paid_until" type="date" defaultValue={sub.paid_until ?? ""} required disabled={busy} /></label>
      <button type="submit" className="quiet-button" disabled={busy}>{b.saveEnd}</button>
    </form>}
    {billed && <form className="payment-form" onSubmit={(event) => void pay(event)}>
      <h3>{b.payment}</h3>
      <div className="form-row"><label>{b.amount}<input name="amount" type="number" min={1} max={10000000} step="0.01" required inputMode="decimal" dir="ltr" disabled={busy} /></label>
        <label>{b.months}<select name="months" defaultValue="1" disabled={busy}>{[1, 3, 6, 12].map((count) => <option key={count} value={count}>{formatMessage(b.monthsValue, { count: number(count, locale) })}</option>)}</select></label></div>
      <div className="form-row"><label>{b.paidOn}<input name="paid_on" type="date" defaultValue={today} max={today} required disabled={busy} /></label>
        <label>{b.note}<input name="note" maxLength={200} disabled={busy} /></label></div>
      <button type="submit" disabled={busy}>{b.record}</button>
    </form>}
    {notice && <p className={"status" + (notice.error ? " error" : "")} role="status">{notice.text}</p>}
    <div className="payment-history"><h3>{b.history}</h3>
      {sub && sub.payments.length === 0 ? <p className="hint">{b.historyNone}</p> : <ul>{(sub?.payments ?? []).slice(0, 5).map((item) => <li key={item.id}>
        <span>{shortDay(item.paid_on, locale)}</span><strong>{number(item.amount, locale)} {locale === "ar" ? "جنيه" : "EGP"}</strong><span>{formatMessage(b.monthsValue, { count: number(item.months, locale) })}</span>{item.note && <small>{item.note}</small>}</li>)}</ul>}
    </div>
  </div>;
}

function Plans({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const b = m.billing;
  const [round, setRound] = useState(0); const [editing, setEditing] = useState<Plan | "new" | null>(null);
  const { data, loading, error } = useApi<{ items: Plan[] }>("/platform/plans?r=" + round, token);
  const limit = (value: number | null) => value == null ? b.unlimited : number(value, locale);
  return <>
    <div className="platform-bar"><button type="button" onClick={() => setEditing(editing === "new" ? null : "new")} aria-expanded={editing === "new"}><Icon name="plus" size={18} />{b.newPlan}</button></div>
    {editing && <PlanForm key={editing === "new" ? "new" : editing.id} token={token} plan={editing === "new" ? null : editing} done={() => { setEditing(null); setRound((value) => value + 1); }} cancel={() => setEditing(null)} />}
    <Status loading={loading && !data} error={error} />
    {data && data.items.length === 0 && !editing && <div className="panel all-clear"><Icon name="calendar" size={26} /><p>{b.plansNone}</p></div>}
    <ul className="company-grid">{(data?.items ?? []).map((plan) => <li key={plan.id} className="panel company-card plan-card">
      <div className="company-head"><span className="company-icon" aria-hidden="true"><Icon name="calendar" size={20} /></span>
        <div><strong><bdi>{plan.name}</bdi></strong><small>{formatMessage(b.perMonth, { price: number(plan.price, locale) })}</small></div>
        <span className="badge">{formatMessage(b.usedBy, { count: number(plan.companies, locale) })}</span></div>
      <dl className="company-stats three">
        <div><dt>{b.devices}</dt><dd>{limit(plan.max_devices)}</dd></div>
        <div><dt>{b.branches}</dt><dd>{limit(plan.max_branches)}</dd></div>
        <div><dt>{b.users}</dt><dd>{limit(plan.max_users)}</dd></div>
      </dl>
      <div className="company-actions"><button type="button" className="quiet-button" onClick={() => setEditing(plan)}>{b.editPlan}</button></div>
    </li>)}</ul>
  </>;
}

function PlanForm({ token, plan, done, cancel }: { token: string; plan: Plan | null; done: () => void; cancel: () => void }) {
  const { messages: m } = useI18n(); const b = m.billing;
  const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget); setBusy(true); setError("");
    const most = (key: string) => { const value = String(form.get(key) ?? "").trim(); return value ? Number(value) : null; };
    const body = { name: String(form.get("name") ?? "").trim(), price: Number(form.get("price")), max_devices: most("max_devices"), max_branches: most("max_branches"), max_users: most("max_users") };
    try { await api(plan ? "/platform/plans/" + plan.id : "/platform/plans", token, { method: plan ? "PATCH" : "POST", body: JSON.stringify(body) }); done(); }
    catch { setError(m.platform.failed); } finally { setBusy(false); }
  }
  return <form className="panel form-panel add-company" onSubmit={(event) => void submit(event)}>
    <h2>{plan ? plan.name : b.newPlan}</h2>
    <div className="form-row"><label>{b.planName}<input name="name" required maxLength={60} defaultValue={plan?.name} disabled={busy} /></label>
      <label>{b.price}<input name="price" type="number" min={0} max={10000000} step="0.01" required dir="ltr" defaultValue={plan?.price} disabled={busy} /></label></div>
    <div className="form-row three"><label>{b.maxDevices}<input name="max_devices" type="number" min={1} max={10000} dir="ltr" defaultValue={plan?.max_devices ?? ""} placeholder={b.unlimited} disabled={busy} /></label>
      <label>{b.maxBranches}<input name="max_branches" type="number" min={1} max={10000} dir="ltr" defaultValue={plan?.max_branches ?? ""} placeholder={b.unlimited} disabled={busy} /></label>
      <label>{b.maxUsers}<input name="max_users" type="number" min={1} max={10000} dir="ltr" defaultValue={plan?.max_users ?? ""} placeholder={b.unlimited} disabled={busy} /></label></div>
    <p className="hint">{b.unlimitedHint}</p>
    {error && <p className="status error" role="alert">{error}</p>}
    <div className="form-actions"><button type="submit" disabled={busy}>{b.savePlan}</button><button type="button" className="quiet-button" disabled={busy} onClick={cancel}>{m.platform.cancel}</button></div>
  </form>;
}

/** The company's names, English and Arabic. The owner's email changes by sending the invite again. */
function CompanyDetailsPanel({ token, company, done }: { token: string; company: PlatformCompany; done: () => void }) {
  const { messages: m } = useI18n(); const p = m.platform;
  const [busy, setBusy] = useState(false); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget); setBusy(true); setNotice(null);
    try { await api(`/platform/companies/${company.id}/details`, token, { method: "PUT", body: JSON.stringify({ name: String(form.get("name") ?? "").trim(), name_ar: String(form.get("name_ar") ?? "").trim() || null }) }); setNotice({ text: p.detailsSaved, error: false }); window.setTimeout(done, 900); }
    catch { setNotice({ text: m.platform.failed, error: true }); } finally { setBusy(false); }
  }
  return <form className="branding-panel details-panel" onSubmit={(event) => void save(event)}>
    <label>{p.name}<input name="name" dir="ltr" required minLength={2} maxLength={120} defaultValue={company.name} disabled={busy} /></label>
    <label>{p.nameAr}<input name="name_ar" dir="rtl" maxLength={120} defaultValue={company.name_ar ?? ""} disabled={busy} /></label>
    <p className="hint">{company.owner_pending || !company.owner_email ? p.emailByInvite : p.emailByUsers}</p>
    {notice && <p className={"status" + (notice.error ? " error" : "")} role={notice.error ? "alert" : "status"}>{notice.text}</p>}
    <div className="form-actions"><button type="submit" disabled={busy}>{p.saveDetails}</button></div>
  </form>;
}

/** Send the company's invite again: to the same address or a corrected one. Only the newest link works. */
function InviteAgainPanel({ token, company, done }: { token: string; company: PlatformCompany; done: () => void }) {
  const { messages: m } = useI18n(); const p = m.platform;
  const [email, setEmail] = useState(company.owner_email ?? ""); const [busy, setBusy] = useState(false); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setNotice(null);
    try { const sent = await api<{ email: string }>(`/platform/companies/${company.id}/invite`, token, { method: "POST", body: JSON.stringify({ email: email.trim() }) }); setNotice({ text: formatMessage(p.inviteSent, { email: sent.email }), error: false }); window.setTimeout(done, 1500); }
    catch { setNotice({ text: m.platform.failed, error: true }); } finally { setBusy(false); }
  }
  return <form className="branding-panel invite-again-panel" onSubmit={(event) => void send(event)}>
    <label>{p.inviteEmail}<input type="email" dir="ltr" required value={email} disabled={busy} onChange={(event) => setEmail(event.target.value)} /></label>
    <p className="hint">{p.inviteAgainHint}</p>
    {notice && <p className={"status" + (notice.error ? " error" : "")} role={notice.error ? "alert" : "status"}>{notice.text}</p>}
    <div className="form-actions"><button type="submit" disabled={busy || !email.trim()}>{p.sendInvite}</button></div>
  </form>;
}

type CompanySettings = { period_mode: "shift" | "day"; day_ends_at: string | null; language: "ar" | "en" };

/** How the company works: shifts, or by date (one day per branch that closes by itself). */
function CompanySettingsPanel({ token, company }: { token: string; company: PlatformCompany }) {
  const { messages: m } = useI18n(); const g = m.companySettings;
  const saved = useApi<CompanySettings>(`/platform/companies/${company.id}/settings`, token).data;
  const [mode, setMode] = useState<"shift" | "day" | undefined>(undefined);
  const [endsAt, setEndsAt] = useState<string | undefined>(undefined);
  const [language, setLanguage] = useState<"ar" | "en" | undefined>(undefined);
  const shownLanguage = language ?? saved?.language ?? "ar";
  const [busy, setBusy] = useState(false); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const shownMode = mode ?? saved?.period_mode ?? "shift";
  const shownEnd = endsAt ?? saved?.day_ends_at ?? "00:00";
  async function save() {
    setBusy(true); setNotice(null);
    try { await api(`/platform/companies/${company.id}/settings`, token, { method: "PUT", body: JSON.stringify({ period_mode: shownMode, day_ends_at: shownMode === "day" ? shownEnd : null, language: shownLanguage }) }); setNotice({ text: g.saved, error: false }); }
    catch { setNotice({ text: m.platform.failed, error: true }); } finally { setBusy(false); }
  }
  return <div className="branding-panel settings-panel">
    <h3>{g.mode}</h3>
    <div className="segmented" role="group" aria-label={g.mode}>
      <button type="button" className={shownMode === "shift" ? "active" : ""} aria-pressed={shownMode === "shift"} disabled={busy} onClick={() => setMode("shift")}>{g.shifts}</button>
      <button type="button" className={shownMode === "day" ? "active" : ""} aria-pressed={shownMode === "day"} disabled={busy} onClick={() => setMode("day")}>{g.days}</button>
    </div>
    <p className="hint">{shownMode === "day" ? g.daysHint : g.shiftsHint}</p>
    {shownMode === "day" && <><label className="day-end">{g.endsAt}<input type="time" dir="ltr" required value={shownEnd} disabled={busy} onChange={(event) => setEndsAt(event.target.value || "00:00")} /></label>
      <p className="hint">{g.endsHint}</p></>}
    <h3>{g.language}</h3>
    <div className="segmented" role="group" aria-label={g.language}>
      <button type="button" className={shownLanguage === "ar" ? "active" : ""} aria-pressed={shownLanguage === "ar"} disabled={busy} onClick={() => setLanguage("ar")}>العربية</button>
      <button type="button" className={shownLanguage === "en" ? "active" : ""} aria-pressed={shownLanguage === "en"} disabled={busy} onClick={() => setLanguage("en")}>English</button>
    </div>
    <p className="hint">{g.languageHint}</p>
    {notice && <p className={"status" + (notice.error ? " error" : "")} role={notice.error ? "alert" : "status"}>{notice.text}</p>}
    <div className="form-actions"><button type="button" disabled={busy || !saved} onClick={() => void save()}>{g.save}</button></div>
  </div>;
}

const LOGO_TYPES = ["image/png", "image/jpeg", "image/webp"];
// The chosen picture, before it is fitted (fitLogo) into a small square.
const LOGO_MOST = 10 * 1024 * 1024;

/** The company's logo and main colour, with a preview of the portal's rail. */
function BrandingPanel({ token, company }: { token: string; company: PlatformCompany }) {
  const { locale, messages: m } = useI18n(); const g = m.branding;
  const saved = useApi<Branding>(`/platform/companies/${company.id}/branding`, token).data;
  const [color, setColor] = useState<string | null | undefined>(undefined); const [watermark, setWatermark] = useState<boolean | undefined>(undefined);
  const [logo, setLogo] = useState<{ data: string; type: string; preview: string } | null | undefined>(undefined);
  const [busy, setBusy] = useState(false); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const shownColor = color === undefined ? saved?.color ?? null : color;
  const shownLogo = logo === undefined ? saved?.logo_url ?? null : logo ? logo.preview : null;
  const rail = shades(shownColor ?? "#103e46");
  async function pick(file: File | undefined) {
    setNotice(null);
    if (!file) return;
    if (!LOGO_TYPES.includes(file.type)) { setNotice({ text: g.wrongType, error: true }); return; }
    if (file.size > LOGO_MOST) { setNotice({ text: g.tooBig, error: true }); return; }
    // Fitted whole into a white 512×512 square, so it shows the same everywhere.
    const fitted = await fitLogo(file);
    if (fitted === "small" || fitted === "unreadable") { setNotice({ text: fitted === "small" ? g.tooSmall : g.unreadable, error: true }); return; }
    // A blob: preview (the portal's CSP allows blob: images, not data:).
    const preview = URL.createObjectURL(fitted.blob);
    const reader = new FileReader();
    reader.onload = () => setLogo((old) => { if (old) URL.revokeObjectURL(old.preview); return { data: String(reader.result).split(",")[1] ?? "", type: fitted.type, preview }; });
    reader.readAsDataURL(fitted.blob);
  }
  async function save() {
    setBusy(true); setNotice(null);
    const body: Record<string, unknown> = { color: shownColor };
    if (watermark !== undefined) body.watermark = watermark;
    if (logo !== undefined) body.logo = logo ? { data: logo.data, type: logo.type } : null;
    try {
      await api(`/platform/companies/${company.id}/branding`, token, { method: "PUT", body: JSON.stringify(body) }); setNotice({ text: g.saved, error: false });
      // The portal checks its own company's look again at once (no reload needed).
      window.dispatchEvent(new Event("relay:look"));
    }
    catch { setNotice({ text: m.platform.failed, error: true }); } finally { setBusy(false); }
  }
  return <div className="branding-panel">
    <h3>{g.logo}</h3>
    <div className="logo-pick">{shownLogo ? <img className="company-logo" src={shownLogo} alt="" /> : <span className="logo-empty"><Icon name="company" size={22} /></span>}
      <label className="button-link quiet-button">{g.upload}<input type="file" accept={LOGO_TYPES.join(",")} hidden disabled={busy} onChange={(event) => { void pick(event.target.files?.[0]); event.target.value = ""; }} /></label>
      {shownLogo && <button type="button" className="quiet-button danger-text" disabled={busy} onClick={() => setLogo(null)}>{g.remove}</button>}</div>
    <p className="hint">{g.logoHint}</p>
    {shownLogo && <label className="checkbox watermark-pick"><input type="checkbox" checked={watermark ?? saved?.watermark !== false} disabled={busy} onChange={(event) => setWatermark(event.target.checked)} /><span><strong>{g.watermark}</strong><small>{g.watermarkHint}</small></span></label>}
    <h3>{g.color}</h3>
    <div className="color-pick" role="group" aria-label={g.color}>
      {PRESETS.map((preset) => <button key={preset} type="button" aria-label={preset} aria-pressed={shownColor === preset} style={{ background: preset }} onClick={() => setColor(preset)} />)}
      {/* Any colour: the phone's or browser's own colour picker. */}
      <label className={"custom-color" + (shownColor && !PRESETS.includes(shownColor) ? " chosen" : "")}><span className="custom-swatch" aria-hidden="true" style={shownColor && !PRESETS.includes(shownColor) ? { background: shownColor } : undefined} />{g.custom}{shownColor && !PRESETS.includes(shownColor) && <bdi className="custom-code" dir="ltr">{shownColor}</bdi>}<input type="color" aria-label={g.custom} value={shownColor ?? "#103e46"} onChange={(event) => setColor(event.target.value)} /></label>
    </div>
    {shownColor && <button type="button" className="text-button reset-color" onClick={() => setColor(null)}>{g.reset}</button>}
    <p className="hint">{g.colorHint}</p>
    <h3>{g.preview}</h3>
    <div className="brand-preview" style={{ background: rail?.["--company-brand"] ?? "#103e46", ...(rail?.["--company-glow"] ? { "--preview-glow": rail["--company-glow"] } : {}) } as CSSProperties}>
      {shownLogo ? <img className="company-logo" src={shownLogo} alt="" /> : <RelayMark size={38} />}
      <strong><bdi>{locale === "ar" ? company.name_ar || company.name : company.name}</bdi></strong><span>{g.button}</span></div>
    {notice && <p className={"status" + (notice.error ? " error" : "")} role="status">{notice.text}</p>}
    <div className="form-actions"><button type="button" disabled={busy} onClick={() => void save()}>{g.save}</button></div>
  </div>;
}
