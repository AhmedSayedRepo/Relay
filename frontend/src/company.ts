/** The company the portal works for, when the person belongs to several.
 * Sent with every request (X-Relay-Tenant); none: the server picks their first. */
const KEY = "relay.company";
const read = (): string | null => { try { return localStorage.getItem(KEY); } catch { return null; } };
let chosen: string | null = read();

export type Company = { id: string; name: string; name_ar: string | null };

export function companyHeader(): Record<string, string> { return chosen ? { "X-Relay-Tenant": chosen } : {}; }
export const currentCompany = () => chosen;
export const companyName = (company: Company | undefined, locale: string) => company ? (locale === "ar" ? company.name_ar || company.name : company.name) : "";

/** Switch company: its branches differ, so the branch choice is cleared too. */
export function chooseCompany(id: string | null) {
  chosen = id;
  try {
    if (id) localStorage.setItem(KEY, id); else localStorage.removeItem(KEY);
    localStorage.removeItem("relay.branch");
  } catch { /* private mode: this tab only */ }
}
