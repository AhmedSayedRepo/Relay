import { Icon } from "./components/Brand";
import { useApi } from "./hooks";
import { formatMessage, useI18n } from "./i18n";
import type { Messages } from "./i18n/en";
import type { Billing } from "./platform";

type Usage = { used: number; max: number | null };
/** The company's own view of its subscription (GET /subscription). */
export type CompanySubscription = {
  plan: { name: string } | null; paid_until: string | null; state: Billing; stops_on: string | null;
  usage: { devices: Usage; branches: Usage; users: Usage };
};

const day = (value: string, locale: string) => new Intl.DateTimeFormat(locale === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "Africa/Cairo" }).format(new Date(value + "T12:00:00Z"));

/** Shown on every page while the subscription is about to end or has ended. */
export function SubscriptionBanner({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const b = m.billing;
  const data = useApi<CompanySubscription>("/subscription", token).data;
  if (!data || !data.paid_until || (data.state !== "due" && data.state !== "grace")) return null;
  const text = data.state === "due" ? formatMessage(b.bannerDue, { date: day(data.paid_until, locale) })
    : formatMessage(b.bannerGrace, { date: day(data.paid_until, locale), stop: data.stops_on ? day(data.stops_on, locale) : "" });
  return <div className={"subscription-banner " + data.state} role="status"><Icon name="calendar" size={18} /><span>{text}</span></div>;
}

/** Settings: the plan, until when it is paid, and what is used of it. */
export function SubscriptionCard({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const b = m.billing;
  const data = useApi<CompanySubscription>("/subscription", token).data;
  if (!data) return null;
  const count = (value: number) => new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en-GB").format(value);
  const rows: [string, Usage][] = [[b.devices, data.usage.devices], [b.branches, data.usage.branches], [b.users, data.usage.users]];
  return <article className="panel subscription-card"><h2>{b.card}</h2>
    {data.plan ? <p className="subscription-plan"><strong><bdi>{data.plan.name}</bdi></strong>{data.paid_until && <span>{formatMessage(data.state === "grace" ? b.expired : b.paidUntil, { date: day(data.paid_until, locale), stop: data.stops_on ? day(data.stops_on, locale) : "" })}</span>}</p>
      : <p className="hint">{b.cardNone}</p>}
    {data.plan && <ul className="usage-list">{rows.map(([label, usage]) => {
      const share = usage.max ? Math.min(100, Math.round((usage.used / usage.max) * 100)) : 0;
      return <li key={label}><span>{label}</span><strong>{usage.max == null ? count(usage.used) + " · " + b.unlimited : formatMessage(b.of, { used: count(usage.used), max: count(usage.max) })}</strong>
        {usage.max != null && <i className={"usage-bar" + (share >= 100 ? " full" : "")} style={{ ["--share" as string]: share + "%" }} aria-hidden="true" />}</li>;
    })}</ul>}
  </article>;
}

/** The server's "Your plan allows 3 phones." in the page's language; null if it is not a plan limit. */
export function planLimitText(message: string, m: Messages): string | null {
  const found = message.match(/^Your plan allows (\d+) (phones|branches|users)\./);
  if (!found) return null;
  const text = found[2] === "phones" ? m.billing.limitDevices : found[2] === "branches" ? m.billing.limitBranches : m.billing.limitUsers;
  return formatMessage(text, { max: found[1] });
}
