import { planLimitText } from "../billing";
import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { branchName, useBranches, type Branch } from "../branches";
import { formatMessage, useI18n } from "../i18n";
import { useRole } from "../role";

/** The company's branches: add one, rename one, switch one off. Phones,
 * shifts and their automatic close belong to a branch. */
export function BranchesCard({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const b = m.branches; const { branches, reload } = useBranches();
  const [name, setName] = useState(""); const [nameAr, setNameAr] = useState(""); const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<Branch | null>(null);
  const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const phones = (count: number) => count === 1 ? b.onePhone : formatMessage(b.phones, { count: new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en-GB").format(count) });
  const byDay = useRole().byDay;
  const closes = (branch: Branch) => byDay ? formatMessage(b.closesAt, { time: byDay.endsAt }) : branch.close_on && branch.close_at ? formatMessage(b.closesAt, { time: branch.close_at }) : b.noAutoClose;
  async function run(work: () => Promise<unknown>, done: string) {
    setBusy(true); setNotice(null);
    try { await work(); setNotice({ text: done, error: false }); reload(); return true; }
    catch (failure) {
      const status = failure instanceof ApiError ? failure.status : 0;
      setNotice({ text: status === 402 ? planLimitText((failure as Error).message, m) ?? b.saveFailed : status === 409 ? (failure as Error).message.includes("phones") ? b.movePhonesFirst : b.keepOne : b.saveFailed, error: true });
      return false;
    } finally { setBusy(false); }
  }
  async function add(event: FormEvent) {
    event.preventDefault(); if (!name.trim()) return;
    if (await run(() => api("/branches", token, { method: "POST", body: JSON.stringify({ name: name.trim(), name_ar: nameAr.trim() || null }) }), b.added)) { setName(""); setNameAr(""); }
  }
  async function save(event: FormEvent) {
    event.preventDefault(); if (!editing) return;
    if (await run(() => api("/branches/" + editing.id, token, { method: "PATCH", body: JSON.stringify({ name: editing.name.trim(), name_ar: (editing.name_ar ?? "").trim() || null, active: editing.active }) }), b.saved)) setEditing(null);
  }
  return <div className="panel form-panel branches-card"><h2>{b.title}</h2><p className="hint">{b.hint}</p>
    <ul className="branch-list">{branches.map((branch) => <li key={branch.id} className={branch.active ? "" : "off"}>
      {editing?.id === branch.id ? <form className="branch-edit" onSubmit={(event) => void save(event)}>
        <div className="form-row"><label>{b.nameEn}<input value={editing.name} maxLength={120} required disabled={busy} onChange={(event) => setEditing({ ...editing, name: event.target.value })} /></label>
        <label>{b.nameAr}<input dir="rtl" value={editing.name_ar ?? ""} maxLength={120} disabled={busy} onChange={(event) => setEditing({ ...editing, name_ar: event.target.value })} /></label></div>
        <label className="checkbox"><input type="checkbox" checked={editing.active} disabled={busy} onChange={(event) => setEditing({ ...editing, active: event.target.checked })} />{b.active}</label>
        <div className="form-actions"><button type="submit" disabled={busy}>{b.save}</button><button type="button" className="quiet-button" disabled={busy} onClick={() => setEditing(null)}>{m.common.cancel}</button></div>
      </form> : <>
        <span className="branch-row-name"><strong>{branchName(branch, locale)}</strong>{!branch.active && <span className="badge warning">{b.inactive}</span>}</span>
        <span className="branch-row-meta">{phones(branch.device_count)} · {closes(branch)}</span>
        <button type="button" className="text-button" disabled={busy} onClick={() => { setNotice(null); setEditing(branch); }}>{b.edit}</button>
      </>}
    </li>)}</ul>
    <form className="branch-add" onSubmit={(event) => void add(event)}>
      <div className="form-row"><label>{b.newName}<input value={name} maxLength={120} disabled={busy} placeholder={b.newPlaceholder} onChange={(event) => setName(event.target.value)} /></label>
      <label>{b.nameAr}<input dir="rtl" value={nameAr} maxLength={120} disabled={busy} placeholder={b.newPlaceholderAr} onChange={(event) => setNameAr(event.target.value)} /></label></div>
      <div className="form-actions"><button type="submit" disabled={busy || !name.trim()}>{b.add}</button></div>
    </form>
    {notice && <p className={"status" + (notice.error ? " error" : "")} role={notice.error ? "alert" : "status"}>{notice.text}</p>}
  </div>;
}
