import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useI18n, type Locale } from "../i18n";
import { can, useRole } from "../role";
import { useTheme, type Theme } from "../preferences";
import { branchName, useBranches } from "../branches";
import { chooseCompany, companyName } from "../company";
import { NoticeBanner } from "../notices";
import { SubscriptionBanner } from "../billing";
import { usePeriod } from "../period";
import { Icon, RelayMark } from "./Brand";
import { HelpDialog } from "./HelpDialog";
import { SwipeFades } from "./SwipeFades";
import { WhatsNew } from "./WhatsNew";

// Duplicates, Processing and Reports stay reachable (Review links to duplicates;
// the Dashboard exports Excel) but are kept out of the menu.
const routes = ["dashboard", "review", "transactions", "rejected", "bankSms", "audit", "devices", "users", "emailSettings"] as const;
const paths = ["/", "/review", "/transactions", "/rejected", "/bank-sms", "/audit", "/devices", "/users", "/email-settings"];
const tabs = ["dashboard", "review", "transactions"] as const;
const pageKey: Record<string, string> = { dashboard: "page.dashboard", review: "page.review", transactions: "page.transactions", rejected: "page.rejected", bankSms: "page.bank_sms", audit: "page.audit", devices: "page.devices", users: "page.users", emailSettings: "page.email_settings" };

export const LANDING = "https://relay-landing-woad.vercel.app/";

/** Link to the public page with the phone apps (opens outside the portal). */
/** The Relay Operator phone app adds "RelayOperator/<version>" to its browser
 * name; shown beside the portal version so both versions are visible. */
const operatorApp = typeof navigator !== "undefined" ? /RelayOperator\/([\w.-]+)/.exec(navigator.userAgent)?.[1] ?? "" : "";

export function AppsLink() {
  const { locale, messages: m } = useI18n();
  return <a className="apps-link" href={locale === "en" ? LANDING + "en/" : LANDING} target="_blank" rel="noopener noreferrer">
    <svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><rect x="7" y="3" width="10" height="18" rx="2.5" /><path d="M12 8v6" /><path d="m9.5 11.5 2.5 2.5 2.5-2.5" /></svg>
    <span>{m.common.getApps}</span></a>;
}

export function PreferenceControls({ compact = false }: { compact?: boolean }) {
  const { locale, setLocale, messages: m } = useI18n(); const { theme, setTheme } = useTheme();
  // One tap each, instead of two dropdown lists.
  const languages: [Locale, string, string][] = [["ar", "ع", "العربية"], ["en", "EN", "English"]];
  const themes: [Theme, string][] = [["light", m.preferences.light], ["dark", m.preferences.dark], ["system", m.preferences.system]];
  return <div className={"preferences" + (compact ? " compact" : "")}>
    <div className="pref-toggle" role="group" aria-label={m.preferences.switchLanguage}>{languages.map(([value, short, name]) => <button key={value} type="button" lang={value} aria-label={name} title={name} aria-pressed={locale === value} className={locale === value ? "on" : ""} onClick={() => setLocale(value)}>{short}</button>)}</div>
    <div className="pref-toggle" role="group" aria-label={m.preferences.switchTheme}>{themes.map(([value, name]) => <button key={value} type="button" aria-label={name} title={value === "system" ? m.preferences.systemHint : name} aria-pressed={theme === value} className={theme === value ? "on" : ""} onClick={() => setTheme(value)}>{value === "system" ? name : <Icon name={value === "light" ? "sun" : "moon"} size={16} />}</button>)}</div>
  </div>;
}

/** Quiet loop for the rail's empty space: a receipt and a bank SMS meet and turn into a check. */
export function RailArt({ className = "rail-art" }: { className?: string }) {
  return <svg className={"relay-art " + className} viewBox="0 0 160 150" aria-hidden="true" focusable="false">
    <circle className="ra-ring" cx="80" cy="96" r="30" />
    <g className="ra-receipt"><rect x="14" y="26" width="38" height="50" rx="6" /><path d="M22 40h22M22 49h16M22 58h20" /></g>
    <g className="ra-sms"><path d="M110 28h36a6 6 0 0 1 6 6v20a6 6 0 0 1-6 6h-22l-9 8v-8h-5a6 6 0 0 1-6-6V34a6 6 0 0 1 6-6Z" /><path d="M118 40h20M118 48h12" /></g>
    <path className="ra-check" d="M66 96l10 10 20-22" />
  </svg>;
}

/** True on phone-width screens, where the bottom tab bar replaces the menu button. */
function useNarrow(query = "(max-width: 850px)") {
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && !!window.matchMedia && window.matchMedia(query).matches);
  useEffect(() => {
    if (!window.matchMedia) return;
    const media = window.matchMedia(query); const change = () => setNarrow(media.matches);
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, [query]);
  return narrow;
}

/** The page's help topic: the one help button in the top bar opens it. */
const HelpTopic = createContext<(id: string) => void>(() => undefined);

const initial = (email?: string) => (email?.trim()[0] ?? "R").toUpperCase();

/** A small menu that closes on a tap outside or Escape. */
function usePopover() {
  const [open, setOpen] = useState(false); const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: Event) => { if (box.current && !box.current.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away); document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", escape); };
  }, [open]);
  return { open, setOpen, box };
}

/** "My account": who is signed in (email and role) opens password, the
 * phone apps, language and theme (on phones), and signing out. */
/** The person's companies (when more than one): picking one reloads the portal for it. */
function CompanyChoice({ close }: { close: () => void }) {
  const { locale, messages: m } = useI18n(); const access = useRole();
  const companies = access.companies ?? [];
  if (companies.length < 2) return null;
  const pick = (id: string) => { close(); if (id === access.company) return; chooseCompany(id); window.location.reload(); };
  return <div className="company-choice" role="group" aria-label={m.companies.switch}><small>{m.companies.switch}</small>
    {companies.map((company) => <button key={company.id} role="menuitemradio" aria-checked={company.id === access.company} type="button" className={company.id === access.company ? "on" : ""} onClick={() => pick(company.id)}>
      <Icon name="company" size={16} /><span><bdi>{companyName(company, locale)}</bdi></span>{company.id === access.company && <Icon name="check" size={14} />}</button>)}
    <hr /></div>;
}

function AccountMenu({ email, role, signOut }: { email?: string; role: string; signOut: () => void }) {
  const { locale, messages: m } = useI18n(); const { open, setOpen, box } = usePopover(); const access = useRole();
  const company = access.companies?.find((item) => item.id === access.company);
  return <div className="account-menu" ref={box}>
    <button type="button" className="account-button" aria-haspopup="menu" aria-expanded={open} aria-label={m.navigation.account} onClick={() => setOpen((value) => !value)}>
      <span className="avatar" aria-hidden="true">{initial(email)}</span>
      <span className="account-who"><strong>{company ? <bdi>{companyName(company, locale)}</bdi> : m.common.workspace}</strong><span className="who-line"><bdi>{email ?? m.common.operator}</bdi><span className="role-chip">{role}</span></span></span>
      <Icon name="chevron" size={16} /></button>
    {open && <div className="account-popover" role="menu">
      {email && <p className="account-email"><bdi>{email}</bdi><small>{role}</small></p>}
      <CompanyChoice close={() => setOpen(false)} />
      <NavLink role="menuitem" to="/account" onClick={() => setOpen(false)}><Icon name="account" size={18} />{m.navigation.account}</NavLink>
      <a role="menuitem" href={locale === "en" ? LANDING + "en/" : LANDING} target="_blank" rel="noopener noreferrer" onClick={() => setOpen(false)}><Icon name="devices" size={18} />{m.common.getApps}</a>
      <div className="account-prefs"><PreferenceControls compact /></div>
      <hr />
      <button role="menuitem" type="button" className="sign-out" onClick={() => { setOpen(false); signOut(); }}><Icon name="logout" size={18} />{m.common.signOut}</button>
    </div>}
  </div>;
}

/** The branch the portal shows; only when the company has more than one. */
function BranchMenu({ manage }: { manage: boolean }) {
  const { locale, messages: m } = useI18n(); const { active, chosen, choose } = useBranches(); const { open, setOpen, box } = usePopover(); const { setPeriod, setOpen: setOpenShift } = usePeriod();
  if (active.length < 2) return null;
  const current = active.find((branch) => branch.id === chosen);
  // Shifts are per branch: a new branch starts at its own open shift.
  const pick = (id: string | null) => { setOpen(false); if (id === chosen) return; setPeriod(null); setOpenShift(null); choose(id); };
  const phones = (count: number) => count === 1 ? m.branches.onePhone : m.branches.phones.replace("{count}", new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en-GB").format(count));
  return <div className="branch-menu" ref={box}>
    <button type="button" className="branch-button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
      <span className="branch-icon" aria-hidden="true"><Icon name="branch" size={16} /></span>
      <span className="branch-label"><small>{m.branches.branch}</small><span>{current ? branchName(current, locale) : m.branches.all}</span></span>
      <Icon name="chevron" size={16} /></button>
    {open && <div className="branch-popover" role="menu">
      <button role="menuitemradio" aria-checked={!current} type="button" className={!current ? "on" : ""} onClick={() => pick(null)}><span>{m.branches.all}</span><small>{m.branches.combined}</small></button>
      {active.map((branch) => <button key={branch.id} role="menuitemradio" aria-checked={branch.id === chosen} type="button" className={branch.id === chosen ? "on" : ""} onClick={() => pick(branch.id)}><span>{branchName(branch, locale)}</span><small>{branch.id === chosen && <Icon name="check" size={14} />}{phones(branch.device_count)}</small></button>)}
      {manage && <><hr /><NavLink role="menuitem" className="manage" to="/email-settings" onClick={() => setOpen(false)}>{m.branches.manage}</NavLink></>}
    </div>}
  </div>;
}

export function Layout({ signOut, token }: { signOut: () => void; token: string }) {
  const { locale, messages: m } = useI18n(); const { chosen } = useBranches(); const [open, setOpen] = useState(false); const [topic, setTopic] = useState("dashboard-overview"); const access = useRole(); const role = access.role;
  const railCompany = access.companies?.find((item) => item.id === access.company); const { pathname } = useLocation(); const narrow = useNarrow();
  const visible = (key: string) => can(access, pageKey[key]);
  const current = routes.find((key, index) => index > 0 && (pathname === paths[index] || pathname.startsWith(paths[index] + "/")));
  const blocked = current !== undefined && !visible(current);
  // In the Operator app: no pull to refresh while the menu is open, so
  // scrolling the menu never reloads the page.
  useEffect(() => { (window as { RelayRefresh?: { allow(allowed: boolean): void } }).RelayRefresh?.allow(!open); }, [open]);
  return <div className="app-shell"><a className="skip-link" href="#main-content">{m.common.skip}</a>
    <aside className={"side-rail" + (open ? " open" : "")}><NavLink className="brand" to="/" aria-label={m.common.appName + " " + m.navigation.dashboard} onClick={() => setOpen(false)}>{access.logo ? <><img className="company-logo" src={access.logo} alt="" /><b>{railCompany ? <bdi>{companyName(railCompany, locale)}</bdi> : m.common.appName}</b></> : <><RelayMark /><b>{railCompany ? <bdi>{companyName(railCompany, locale)}</bdi> : m.common.appName}</b></>}</NavLink><p className="rail-caption">{m.common.secureEvidence}</p><nav className="primary-nav" aria-label={m.common.workspace}>{routes.map((key, index) => visible(key) && <NavLink end={index === 0} key={key} to={paths[index]} onClick={() => setOpen(false)}><Icon name={key} /><span>{m.navigation[key]}</span></NavLink>)}{access.platform && <NavLink className="platform-link" to="/platform" onClick={() => setOpen(false)}><Icon name="company" /><span>{m.navigation.platform}</span></NavLink>}</nav><AppsLink /><RailArt /><div className="signal-mark"><span aria-hidden="true" /><span aria-hidden="true" /><span aria-hidden="true" />{/* One version: the Operator app's inside it, the portal's in a browser. */}<small className="app-version" dir="ltr" title={operatorApp ? "Relay Operator" : "Relay"}>v{operatorApp || __APP_VERSION__}</small></div></aside>
    <header className="topbar"><button className="menu-button" type="button" aria-label={m.common.menu} aria-expanded={open} onClick={() => setOpen((value) => !value)}><Icon name="menu" /></button>
      <div className="top-context"><AccountMenu email={access.email} role={m.users.roles[role]} signOut={signOut} /><BranchMenu manage={visible("emailSettings")} /></div>
      <div className="top-actions"><PreferenceControls /><span className="top-sep" aria-hidden="true" /><HelpDialog key={topic} topicId={topic} iconOnly /></div></header>
    {open && <button className="rail-scrim" aria-label={m.common.close} onClick={() => setOpen(false)} />}
    <main id="main-content"><SwipeFades /><HelpTopic.Provider value={setTopic}><SubscriptionBanner token={token} /><NoticeBanner token={token} /><div className="page-enter" key={pathname + "|" + (chosen ?? "")}>{blocked ? <div className="status error" role="alert"><strong>{m.users.noAccess}</strong></div> : <Outlet />}</div></HelpTopic.Provider></main>{access.logo && access.watermark !== false && <img className="company-watermark" src={access.logo} alt="" aria-hidden="true" />}<WhatsNew />
    {/* Phones: the main places sit under the thumb; "More" opens the full menu. */}
    {narrow && <nav className="tab-bar" aria-label={m.common.mainPages}>{tabs.filter(visible).map((key) => <NavLink end={key === "dashboard"} key={key} to={paths[routes.indexOf(key)]} onClick={() => setOpen(false)}><Icon name={key} /><span>{m.navigation[key]}</span></NavLink>)}<button type="button" className={open ? "active" : ""} aria-expanded={open} onClick={() => setOpen((value) => !value)}><Icon name="menu" /><span>{m.common.more}</span></button></nav>}
  </div>;
}

/** The page title. Its help opens from the top bar's help button (one per screen). */
export function PageHeading({ title, description, help, actions }: { title: string; description: string; help: string; actions?: ReactNode }) {
  const setTopic = useContext(HelpTopic);
  useEffect(() => { setTopic(help); }, [help, setTopic]);
  // The page's own buttons (Add, Export, Delete selected) sit beside its title.
  return <div className="page-heading"><div><h1>{title}</h1><p>{description}</p></div>{actions && <div className="heading-actions">{actions}</div>}</div>;
}

export function Status({ loading, error, empty = false, emptyMessage }: { loading: boolean; error: string; empty?: boolean; emptyMessage?: string }) {
  const { messages: m } = useI18n();
  if (loading) return <div className="status loading" role="status"><span aria-hidden="true" />{m.state.loading}</div>;
  if (error) { const message = error === "AUTH" ? m.state.authExpired : error === "UNAVAILABLE" ? m.state.unavailable : m.state.genericError; return <div className="status error" role="alert"><strong>{m.state.loadError}</strong><p>{message}</p></div>; }
  if (empty) return <div className="status empty"><strong>{emptyMessage || m.state.noResults}</strong><p>{m.state.noResultsAction}</p></div>;
  return null;
}

/** From / To as one box each (date and time together), for the compact filter row. */
export function DateTimeFields({ dateFrom, dateTo, timeFrom, timeTo, set }: { dateFrom: string; dateTo: string; timeFrom: string; timeTo: string; set: (dateFrom: string, dateTo: string, timeFrom: string, timeTo: string) => void }) {
  const { messages: m } = useI18n();
  const split = (value: string): [string, string] => { const [day, time = ""] = value.split("T"); return [day, time.slice(0, 5)]; };
  return <><label>{m.filters.from}<input type="datetime-local" value={dateFrom ? `${dateFrom}T${timeFrom || "00:00"}` : ""} onChange={(event) => { const [day, time] = split(event.target.value); set(day, dateTo, day ? time || "00:00" : "", timeTo); }} /></label>
    <label>{m.filters.to}<input type="datetime-local" value={dateTo ? `${dateTo}T${timeTo || "23:59"}` : ""} onChange={(event) => { const [day, time] = split(event.target.value); set(dateFrom, day, timeFrom, day ? time || "23:59" : ""); }} /></label></>;
}

export function DateFields({ dateFrom, dateTo, setDateFrom, setDateTo }: { dateFrom: string; dateTo: string; setDateFrom: (v: string) => void; setDateTo: (v: string) => void }) {
  const { messages: m } = useI18n(); return <><label>{m.filters.from}<input type="date" value={dateFrom} onChange={(event) => setDateFrom(event.target.value)} /></label><label>{m.filters.to}<input type="date" value={dateTo} onChange={(event) => setDateTo(event.target.value)} /></label></>;
}

export function Pager({ total, limit, offset, setOffset }: { total: number; limit: number; offset: number; setOffset: (value: number) => void }) {
  const { messages: m } = useI18n();
  // A page past the end (the filter changed and there are fewer results now):
  // jump back to the last page that has rows instead of showing an empty list.
  useEffect(() => { if (total > 0 && offset >= total) setOffset(Math.floor((total - 1) / limit) * limit); }, [total, offset, limit, setOffset]);
  const range = total ? String(offset + 1) + "–" + String(Math.min(total, offset + limit)) + " " + m.common.of + " " + String(total) : "0 " + m.common.records;
  return <nav className="pager" aria-label={m.common.page}><span dir="ltr">{range}</span><button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>{m.common.previous}</button><button type="button" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>{m.common.next}</button></nav>;
}
