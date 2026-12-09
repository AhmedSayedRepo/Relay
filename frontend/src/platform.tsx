import { useState, type FormEvent } from "react";
import { api, ApiError } from "./api";
import { Icon } from "./components/Brand";
import { PageHeading, Status } from "./components/Layout";
import { contextHelp } from "./help/topics";
import { useApi } from "./hooks";
import { formatMessage, useI18n } from "./i18n";

/** A company as the platform owner sees it: numbers only, never receipts. */
export type PlatformCompany = {
  id: string; name: string; name_ar: string | null; status: "ACTIVE" | "SUSPENDED"; created_at: string;
  owner_email: string | null; owner_pending: boolean; branches: number; devices: number; users: number; receipts_month: number; last_activity: string | null;
};
export type SignupRequest = { id: string; company_name: string; contact_name: string; email: string; phone: string; branches: number; notes: string | null; created_at: string };
type PlatformEmail = { sender_name: string; sender_email: string; password_set: boolean };

const number = (value: number, locale: string) => new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en-GB").format(value);
const when = (value: string, locale: string) => new Intl.DateTimeFormat(locale === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Africa/Cairo" }).format(new Date(value));
const day = (value: string, locale: string) => new Intl.DateTimeFormat(locale === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "Africa/Cairo" }).format(new Date(value));

type Tab = "companies" | "requests" | "email";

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
      {(["companies", "requests", "email"] as const).map((key) => <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? "on" : ""} onClick={() => setTab(key)}>
        {p.tabs[key]}{key === "requests" && waiting > 0 && <span className="count-pill danger">{waiting}</span>}</button>)}
    </div>
    {tab === "companies" && <Companies token={token} items={companies.data?.items} loading={companies.loading} error={companies.error} reload={reload} />}
    {tab === "requests" && <Requests token={token} items={requests.data?.items} loading={requests.loading} error={requests.error} reload={reload} />}
    {tab === "email" && <PlatformEmailCard token={token} />}
  </section>;
}

function Companies({ token, items, loading, error, reload }: { token: string; items?: PlatformCompany[]; loading: boolean; error: string; reload: () => void }) {
  const { locale, messages: m } = useI18n(); const p = m.platform;
  const [adding, setAdding] = useState(false); const [busy, setBusy] = useState(""); const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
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
        <span className={"badge " + (company.status === "ACTIVE" ? "success" : "warning")}>{company.status === "ACTIVE" ? p.active : p.suspended}</span></div>
      <dl className="company-stats">
        <div><dt>{p.branches}</dt><dd>{number(company.branches, locale)}</dd></div>
        <div><dt>{p.devices}</dt><dd>{number(company.devices, locale)}</dd></div>
        <div><dt>{p.users}</dt><dd>{number(company.users, locale)}</dd></div>
        <div><dt>{p.receipts}</dt><dd>{number(company.receipts_month, locale)}</dd></div>
      </dl>
      <p className="company-meta"><span>{p.owner_}: <bdi dir="ltr">{company.owner_email ?? "—"}</bdi>{company.owner_pending && <em> · {p.invited}</em>}</span>
        <span>{company.last_activity ? formatMessage(p.lastActive, { time: when(company.last_activity, locale) }) : p.never}</span></p>
      <div className="company-actions"><button type="button" className={company.status === "ACTIVE" ? "quiet-button danger-text" : ""} disabled={busy === company.id} onClick={() => void toggle(company)}>{company.status === "ACTIVE" ? p.suspend : p.resume}</button></div>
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
