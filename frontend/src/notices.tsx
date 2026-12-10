import { useState, type FormEvent } from "react";
import { api } from "./api";
import { Icon } from "./components/Brand";
import { useConfirm } from "./components/Feedback";
import { useApi } from "./hooks";
import { useI18n } from "./i18n";

export type NoticeLevel = "info" | "warning" | "urgent";
export type Notice = { id: string; company_id: string | null; company_name?: string | null; text: string; level: NoticeLevel; active: boolean; created_at: string; updated_at: string };
type Company = { id: string; name: string; name_ar?: string | null };

const HIDDEN_KEY = "relay.hiddenNotices";
const LEVELS: NoticeLevel[] = ["info", "warning", "urgent"];

function hiddenNotices(): string[] {
  try { const value: unknown = JSON.parse(localStorage.getItem(HIDDEN_KEY) ?? "[]"); return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []; }
  catch { return []; }
}

/** The platform owner's messages to this company, at the top of every page. Each can be hidden until it changes. */
export function NoticeBanner({ token }: { token: string }) {
  const { messages: m } = useI18n(); const n = m.notices;
  const items = useApi<{ items: Notice[] }>("/notices", token).data?.items;
  const [hidden, setHidden] = useState<string[]>(hiddenNotices);
  const shown = Array.isArray(items) ? items.filter((item) => !hidden.includes(item.id + "@" + item.updated_at)) : [];
  if (!shown.length) return null;
  const hide = (item: Notice) => {
    const next = [...hidden, item.id + "@" + item.updated_at].slice(-50);
    setHidden(next); try { localStorage.setItem(HIDDEN_KEY, JSON.stringify(next)); } catch { /* private mode */ }
  };
  return <div className="notice-banners">{shown.map((item) => <div key={item.id} className={"notice-banner " + item.level} role={item.level === "urgent" ? "alert" : "status"}>
    <Icon name="bankSms" size={18} /><div><small>{n.from}</small><p>{item.text}</p></div>
    <button type="button" className="icon-button" aria-label={n.hide} title={n.hide} onClick={() => hide(item)}><Icon name="close" size={16} /></button>
  </div>)}</div>;
}

/** Platform: write a message to one company or to all, switch it on and off. */
export function PlatformNotices({ token, companies }: { token: string; companies: Company[] }) {
  const { locale, messages: m } = useI18n(); const n = m.notices;
  const list = useApi<{ items: Notice[] }>("/platform/notices", token); const { confirm, dialog } = useConfirm();
  const [target, setTarget] = useState(""); const [text, setText] = useState(""); const [level, setLevel] = useState<NoticeLevel>("info");
  const [busy, setBusy] = useState(false); const [status, setStatus] = useState<{ text: string; error: boolean } | null>(null);
  const name = (company: Company) => locale === "ar" ? company.name_ar || company.name : company.name;
  const when = (iso: string) => new Date(iso).toLocaleString(locale === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Africa/Cairo" });
  async function run(work: () => Promise<unknown>, done: string) {
    setBusy(true); setStatus(null);
    try { await work(); setStatus({ text: done, error: false }); list.reload(); return true; }
    catch { setStatus({ text: m.platform.failed, error: true }); return false; } finally { setBusy(false); }
  }
  async function send(event: FormEvent) {
    event.preventDefault(); if (!text.trim()) return;
    if (await run(() => api("/platform/notices", token, { method: "POST", body: JSON.stringify({ company_id: target || null, text: text.trim(), level }) }), n.sent)) setText("");
  }
  const items = Array.isArray(list.data?.items) ? list.data.items : [];
  return <div className="platform-notices">
    <form className="panel form-panel notice-form" onSubmit={(event) => void send(event)}>
      <h2>{n.title}</h2><p className="hint">{n.hint}</p>
      <label>{n.to}<select value={target} disabled={busy} onChange={(event) => setTarget(event.target.value)}><option value="">{n.all}</option>{companies.map((company) => <option key={company.id} value={company.id}>{name(company)}</option>)}</select></label>
      <label>{n.text}<textarea value={text} maxLength={500} rows={3} required disabled={busy} placeholder={n.placeholder} onChange={(event) => setText(event.target.value)} /></label>
      <div className="segmented" role="group" aria-label={n.level}>{LEVELS.map((key) => <button key={key} type="button" className={(level === key ? "active " : "") + "level-" + key} aria-pressed={level === key} disabled={busy} onClick={() => setLevel(key)}>{n.levels[key]}</button>)}</div>
      {status && <p className={"status" + (status.error ? " error" : "")} role={status.error ? "alert" : "status"}>{status.text}</p>}
      <div className="form-actions"><button type="submit" disabled={busy || !text.trim()}>{n.send}</button></div>
    </form>
    <div className="notice-list">{items.length === 0 ? <p className="muted">{n.none}</p> : items.map((item) => <article key={item.id} className={"panel notice-item " + item.level + (item.active ? "" : " off")}>
      <header><span className={"notice-level " + item.level}>{n.levels[item.level]}</span><strong>{item.company_id ? item.company_name ?? "" : n.all}</strong><small>{when(item.created_at)}</small></header>
      <p>{item.text}</p>
      <footer><label className="checkbox"><input type="checkbox" checked={item.active} disabled={busy} onChange={(event) => void run(() => api(`/platform/notices/${item.id}`, token, { method: "PATCH", body: JSON.stringify({ active: event.target.checked }) }), event.target.checked ? n.turnedOn : n.turnedOff)} />{item.active ? n.on : n.off}</label>
        <button type="button" className="quiet-button danger-text" disabled={busy} onClick={() => void (async () => { if (await confirm({ message: n.deleteAsk, confirm: m.feedback.delete, danger: true })) void run(() => api(`/platform/notices/${item.id}`, token, { method: "DELETE" }), n.deleted); })()}>{n.delete}</button></footer>
    </article>)}</div>
    {dialog}
  </div>;
}
