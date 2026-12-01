import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { branchName, useBranches } from "../branches";
import { useApi } from "../hooks";
import { useI18n } from "../i18n";

/** A company's bank account: its bank SMS phones, and the branches whose
 * receipts its messages confirm (all of them, or the ones listed). */
export type BankAccount = { id: string; name: string; active: boolean; all_branches: boolean; branch_ids: string[]; devices: { id: string; name: string }[] };
type Draft = { id: string | null; name: string; phone: string; all: boolean; branches: string[]; active: boolean };

/** The accounts whose messages confirm a branch's receipts. */
export const accountsFor = (accounts: BankAccount[], branch: string | null | undefined) =>
  accounts.filter((account) => account.active && account.devices.length > 0 && (account.all_branches || (!!branch && account.branch_ids.includes(branch))));

export function BankAccountsCard({ token }: { token: string }) {
  const { locale, messages: m } = useI18n(); const b = m.bankAccounts; const { branches, active } = useBranches();
  const accounts = useApi<{ items: BankAccount[] }>("/bank-accounts", token);
  const phones = useApi<{ items: { id: string; name: string }[] }>("/operations/devices?limit=100", token);
  const [draft, setDraft] = useState<Draft | null>(null); const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const items = Array.isArray(accounts.data?.items) ? accounts.data.items : [];
  const phoneList = Array.isArray(phones.data?.items) ? phones.data.items : [];
  const several = active.length > 1;
  const nameOf = (id: string) => branchName(branches.find((branch) => branch.id === id), locale);
  const scope = (account: BankAccount) => account.all_branches || !several ? b.allBranches : account.branch_ids.map(nameOf).join("، ");
  const edit = (account: BankAccount | null) => { setNotice(null); setDraft(account ? { id: account.id, name: account.name, phone: account.devices[0]?.id ?? "", all: account.all_branches, branches: account.branch_ids, active: account.active } : { id: null, name: "", phone: "", all: true, branches: [], active: true }); };
  async function save(event: FormEvent) {
    event.preventDefault(); if (!draft || !draft.name.trim()) return;
    if (!draft.all && several && draft.branches.length === 0) { setNotice({ text: b.pickBranches, error: true }); return; }
    setBusy(true); setNotice(null);
    const body = { name: draft.name.trim(), all_branches: draft.all || !several, branch_ids: draft.all || !several ? [] : draft.branches, device_ids: draft.phone ? [draft.phone] : [], ...(draft.id ? { active: draft.active } : {}) };
    try {
      await api(draft.id ? "/bank-accounts/" + draft.id : "/bank-accounts", token, { method: draft.id ? "PATCH" : "POST", body: JSON.stringify(body) });
      setDraft(null); setNotice({ text: b.saved, error: false }); accounts.reload();
    } catch (failure) { setNotice({ text: failure instanceof ApiError && failure.status === 422 ? b.pickBranches : b.saveFailed, error: true }); }
    finally { setBusy(false); }
  }
  const form = draft && <form className="branch-edit" onSubmit={(event) => void save(event)}>
    <div className="form-row"><label>{b.name}<input value={draft.name} maxLength={120} required disabled={busy} placeholder={b.namePlaceholder} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
    <label>{b.phone}<select value={draft.phone} disabled={busy} onChange={(event) => setDraft({ ...draft, phone: event.target.value })}><option value="">{b.noPhone}</option>{phoneList.map((phone) => <option key={phone.id} value={phone.id}>{phone.name}</option>)}</select></label></div>
    {several && <fieldset className="scope-pick"><legend>{b.serves}</legend>
      <label className="checkbox"><input type="radio" name={"scope-" + (draft.id ?? "new")} checked={draft.all} disabled={busy} onChange={() => setDraft({ ...draft, all: true })} />{b.allBranches}</label>
      <label className="checkbox"><input type="radio" name={"scope-" + (draft.id ?? "new")} checked={!draft.all} disabled={busy} onChange={() => setDraft({ ...draft, all: false })} />{b.someBranches}</label>
      {!draft.all && <div className="scope-branches">{active.map((branch) => <label key={branch.id} className="checkbox"><input type="checkbox" checked={draft.branches.includes(branch.id)} disabled={busy} onChange={(event) => setDraft({ ...draft, branches: event.target.checked ? [...draft.branches, branch.id] : draft.branches.filter((id) => id !== branch.id) })} />{branchName(branch, locale)}</label>)}</div>}
    </fieldset>}
    {draft.id && <label className="checkbox"><input type="checkbox" checked={draft.active} disabled={busy} onChange={(event) => setDraft({ ...draft, active: event.target.checked })} />{b.active}</label>}
    <div className="form-actions"><button type="submit" disabled={busy || !draft.name.trim()}>{b.save}</button><button type="button" className="quiet-button" disabled={busy} onClick={() => setDraft(null)}>{m.common.cancel}</button></div>
  </form>;
  return <div className="panel form-panel bank-accounts-card"><h2>{b.title}</h2><p className="hint">{b.hint}</p>
    {items.length === 0 && !draft && <p className="hint">{b.none}</p>}
    {items.length > 0 && <ul className="branch-list">{items.map((account) => <li key={account.id} className={account.active ? "" : "off"}>
      {draft?.id === account.id ? form : <>
        <span className="branch-row-name"><strong><bdi>{account.name}</bdi></strong><span className="branch-chip">{scope(account)}</span>{!account.active && <span className="badge warning">{b.inactive}</span>}</span>
        <span className="branch-row-meta">{b.phoneIs} {account.devices.length ? <bdi>{account.devices.map((device) => device.name).join("، ")}</bdi> : b.noPhone}</span>
        <button type="button" className="text-button" disabled={busy} onClick={() => edit(account)}>{b.edit}</button>
      </>}
    </li>)}</ul>}
    {draft && !draft.id ? form : <div className="form-actions"><button type="button" className="quiet-button" disabled={busy} onClick={() => edit(null)}>{b.add}</button></div>}
    {notice && <p className={"status" + (notice.error ? " error" : "")} role={notice.error ? "alert" : "status"}>{notice.text}</p>}
  </div>;
}
