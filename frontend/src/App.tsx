import { useEffect, useState } from "react";
import { HashRouter, Route, Routes } from "react-router-dom";
import { Account } from "./account";
import { api, ApiError } from "./api";
import { Login } from "./auth";
import { Layout } from "./components/Layout";
import { BranchProvider } from "./branches";
import { AuditTrail } from "./audit";
import { BankSms } from "./bankSms";
import { EmailSettingsPage } from "./emailSettings";
import { endSession, rememberSignedIn, resumeSession, useSessionKeepAlive, wasSignedIn } from "./session";
import { RelayMark } from "./components/Brand";
import { clearFilters } from "./filters";
import { CompareReceipts, Dashboard, Devices, DuplicateDetail, Duplicates, HelpPage, ProcessingQueue, Reports, ReviewQueue, SetAside, TransactionDetail, Transactions } from "./pages";
import { RoleContext, can, type Access, type Role } from "./role";
import { Users } from "./users";
import { PlatformPage } from "./platform";
import { chooseCompany, currentCompany, type Company } from "./company";
import { applyBranding, rememberLook, savedLook, type Branding } from "./branding";
import { useI18n } from "./i18n";

export default function App() {
  const [token, setToken] = useState("");
  const [resuming, setResuming] = useState(wasSignedIn);
  // A reset or invite link opens its own form, even on a browser that is
  // still signed in: the signed-in pages have no route for it (blank page).
  const [linkForm, setLinkForm] = useState(() => /^#\/(reset-password|invite)\?/.test(window.location.hash));
  const [role, setRole] = useState<Access>({ role: "ADMIN", granted: [] }); const [logo, setLogo] = useState<string | null>(() => savedLook()?.logo ?? null); const [watermark, setWatermark] = useState(() => savedLook()?.watermark ?? true); const [byDay, setByDay] = useState<{ endsAt: string } | null>(null);
  useSessionKeepAlive(token, setToken); const { applyCompanyLanguage } = useI18n();
  useEffect(() => {
    // A reload keeps the operator signed in through the httpOnly session cookie.
    let live = true;
    void resumeSession().then((value) => {
      if (!live) return;
      // Signed in again by the session cookie (every app start) counts too:
      // without this the flag was only set by typing the password, so the
      // phone app kept showing the login form for a moment on every start.
      if (value) { rememberSignedIn(true); setToken((current) => current || value); } else rememberSignedIn(false);
      setResuming(false);
    });
    return () => { live = false; };
  }, []);
  useEffect(() => {
    if (!token) {
      // Signed out: Relay's own look, and none kept for the next person.
      if (!resuming) { applyBranding(null); rememberLook(null); }
      return;
    }
    let live = true;
    api<{ role?: Role; granted?: string[]; email?: string; platform_admin?: boolean; companies?: Company[]; company_id?: string | null }>("/auth/me", token).then((user) => { if (live && user.role) setRole({ role: user.role, granted: Array.isArray(user.granted) ? user.granted : [], email: typeof user.email === "string" ? user.email : undefined, platform: user.platform_admin === true, companies: Array.isArray(user.companies) ? user.companies : [], company: user.company_id ?? null }); }).catch((failure) => {
      // A company remembered from another account, or left since: start over with the first.
      if (live && failure instanceof ApiError && failure.status === 403 && currentCompany()) { chooseCompany(null); window.location.reload(); }
    });
    const loadLook = () => api<Branding>("/branding", token).then((look) => { if (!live) return; const extras = { accent: look.accent ?? null, text: look.text_color ?? null }; applyBranding(look.color, extras); setLogo(look.logo_url); setWatermark(look.watermark !== false); rememberLook(look.color || look.logo_url || extras.accent || extras.text ? { color: look.color, logo: look.logo_url, watermark: look.watermark !== false, ...extras } : null); }).catch(() => undefined);
    void loadLook();
    // A look changed meanwhile (on the Platform page, elsewhere) shows on coming back to the page.
    const onShow = () => { if (document.visibilityState === "visible") void loadLook(); };
    document.addEventListener("visibilitychange", onShow); window.addEventListener("relay:look", loadLook);
    // How the company works: shifts, or by date (one day per branch, closed by itself).
    api<{ period_mode?: string; day_ends_at?: string | null; language?: string }>("/company/settings", token).then((settings) => {
      if (!live) return;
      setByDay(settings.period_mode === "day" ? { endsAt: settings.day_ends_at || "00:00" } : null);
      if (settings.language === "ar" || settings.language === "en") applyCompanyLanguage(settings.language);
    }).catch(() => undefined);
    // No reset here: a renewed sign-in keeps the look (no flash); signing out resets it above.
    return () => { live = false; document.removeEventListener("visibilitychange", onShow); window.removeEventListener("relay:look", loadLook); };
    // Fetched once per sign-in; a language change must not fetch again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);
  if (linkForm) return <Login onLogin={(value) => { clearFilters(); rememberSignedIn(true); setLinkForm(false); setToken(value); }} />;
  if (!token && resuming) return <main className="resume-splash" aria-busy="true" aria-label="Relay"><RelayMark size={56} /></main>;
  if (!token) return <Login onLogin={(value) => { clearFilters(); rememberSignedIn(true); setToken(value); }} />;
  return <RoleContext.Provider value={{ ...role, logo, byDay, watermark }}><BranchProvider token={token}><HashRouter><Routes><Route element={<Layout token={token} signOut={() => { chooseCompany(null); endSession(); rememberSignedIn(false); clearFilters(); setToken(""); }} />}><Route index element={<Dashboard token={token} />} /><Route path="transactions" element={<Transactions token={token} />} /><Route path="transactions/:id" element={<TransactionDetail token={token} />} /><Route path="rejected" element={<SetAside token={token} />} /><Route path="compare/:id" element={<CompareReceipts token={token} />} /><Route path="duplicates" element={<Duplicates token={token} />} /><Route path="duplicates/:id" element={<DuplicateDetail token={token} />} /><Route path="review" element={<ReviewQueue token={token} />} /><Route path="bank-sms" element={can(role, "page.bank_sms") ? <BankSms token={token} /> : <Dashboard token={token} />} /><Route path="audit" element={can(role, "page.audit") ? <AuditTrail token={token} /> : <Dashboard token={token} />} /><Route path="processing" element={<ProcessingQueue token={token} />} /><Route path="reports" element={<Reports token={token} />} />{can(role, "page.devices") && <Route path="devices" element={<Devices token={token} />} />}{can(role, "page.users") && <Route path="users" element={<Users token={token} />} />}{can(role, "page.email_settings") && <Route path="email-settings" element={<EmailSettingsPage token={token} />} />}{role.platform && <Route path="platform" element={<PlatformPage token={token} />} />}<Route path="account" element={<Account token={token} />} /><Route path="help" element={<HelpPage />} /><Route path="*" element={<Dashboard token={token} />} /></Route></Routes></HashRouter></BranchProvider></RoleContext.Provider>;
}
