import { FormEvent, useState } from "react";
import { ApiError, send } from "../api";
import { branchName, useBranches } from "../branches";
import { useI18n } from "../i18n";
import { planLimitText } from "../billing";
import { Icon } from "./Brand";
import { useConfirm, useToast } from "./Feedback";
import { LinkPhoneDialog } from "./LinkPhone";

function suggestedId() {
  const bytes = crypto.getRandomValues(new Uint8Array(3));
  return "phone-" + Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** The phone's branch, shown only when the company has more than one. */
export function DeviceBranch({ id }: { id: string | null | undefined }) {
  const { locale } = useI18n(); const { branches, active } = useBranches();
  const branch = branches.find((item) => item.id === id);
  if (active.length < 2 || !branch) return null;
  return <span className="branch-chip">{branchName(branch, locale)}</span>;
}

export function AddDevice({ token, added }: { token: string; added: (device: { id: string; name: string }) => void }) {
  const { locale, messages: m } = useI18n(); const { active, chosen } = useBranches();
  const [open, setOpen] = useState(false); const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const [deviceId, setDeviceId] = useState(suggestedId);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget); setBusy(true); setError("");
    try {
      const device = await send<{ id: string; name: string }>("/devices", { name: String(form.get("name") || "").trim(), external_device_id: String(form.get("deviceId") || "").trim(), platform: "android", ...(form.get("branch") ? { branch_id: String(form.get("branch")) } : {}) }, { token });
      setOpen(false); setDeviceId(suggestedId()); added(device);
    } catch (err) { setError(err instanceof ApiError && err.status === 402 ? planLimitText(err.message, m) ?? m.link.createFailed : err instanceof ApiError && err.status === 409 ? m.link.alreadyExists : m.link.createFailed); } finally { setBusy(false); }
  }
  if (!open) return <button type="button" className="with-icon" onClick={() => setOpen(true)}><Icon name="plus" size={18} />{m.link.addDevice}</button>;
  return <form className="panel add-device" onSubmit={(event) => void submit(event)} aria-labelledby="add-device-title">
    <h2 id="add-device-title">{m.link.addTitle}</h2>
    {error && <p className="status error" role="alert">{error}</p>}
    <div className="field-row">
      <label>{m.link.name}<input name="name" placeholder={m.link.namePlaceholder} maxLength={120} required autoFocus /></label>
      <label>{m.link.deviceId}<input name="deviceId" dir="ltr" value={deviceId} onChange={(event) => setDeviceId(event.target.value)} maxLength={128} required aria-describedby="device-id-hint" /></label>
      {active.length > 1 && <label>{m.branches.branch}<select name="branch" defaultValue={chosen ?? active[0].id}>{active.map((branch) => <option key={branch.id} value={branch.id}>{branchName(branch, locale)}</option>)}</select></label>}
    </div>
    <p className="hint" id="device-id-hint">{m.link.deviceIdHint}</p>
    <div className="button-row"><button disabled={busy} type="submit">{m.link.create}</button><button className="quiet-button" type="button" onClick={() => setOpen(false)}>{m.link.cancel}</button></div>
  </form>;
}

export function DeviceActions({ id, name, status, branchId, token, changed, linkOpen, setLinkOpen }: {
  id: string; name: string; status: string; branchId?: string | null; token: string; changed: () => void; linkOpen: boolean; setLinkOpen: (open: boolean) => void;
}) {
  const { locale, messages: m } = useI18n(); const { active, reload } = useBranches();
  const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const { confirm, dialog } = useConfirm(); const toast = useToast();
  async function remove() {
    if (!(await confirm({ title: m.link.delete, message: m.link.deleteConfirm, confirm: m.link.confirmDelete, cancel: m.link.cancel, danger: true }))) return;
    setBusy(true); setError("");
    try { await send(`/devices/${id}`, undefined, { token, method: "DELETE" }); toast(m.feedback.deviceDeleted); changed(); }
    catch { setError(m.link.actionFailed); } finally { setBusy(false); }
  }
  async function setStatus(next: "DISABLED" | "PENDING") {
    if (next === "DISABLED" && !(await confirm({ title: m.link.disable, message: m.link.disableConfirm, confirm: m.link.confirmDisable, cancel: m.link.cancel, danger: true }))) return;
    setBusy(true); setError("");
    try { await send(`/devices/${id}`, { status: next }, { token, method: "PATCH" }); toast(next === "DISABLED" ? m.feedback.deviceDisabled : m.feedback.deviceEnabled); changed(); }
    catch (err) { setError(err instanceof ApiError && err.status === 409 ? m.link.nameInUse : m.link.actionFailed); } finally { setBusy(false); }
  }
  async function move(branch: string) {
    setBusy(true); setError("");
    try { await send(`/devices/${id}`, { branch_id: branch }, { token, method: "PATCH" }); toast(m.branches.moved); reload(); changed(); }
    catch { setError(m.link.actionFailed); } finally { setBusy(false); }
  }
  // A phone moves to another branch; its past receipts stay where they were.
  const branchControl = active.length > 1 && <label className="device-branch">{m.branches.branch}<select value={branchId ?? ""} disabled={busy} title={m.branches.moveHint} onChange={(event) => void move(event.target.value)}>{!active.some((branch) => branch.id === branchId) && <option value={branchId ?? ""} disabled>—</option>}{active.map((branch) => <option key={branch.id} value={branch.id}>{branchName(branch, locale)}</option>)}</select></label>;
  const deleteControl = <button className="text-button danger" type="button" disabled={busy} onClick={() => void remove()}>{m.link.delete}</button>;
  if (status === "DISABLED") return <div className="device-actions">
    <p className="hint">{m.link.disabledNote}</p>
    {branchControl}
    <button className="quiet-button" type="button" disabled={busy} onClick={() => void setStatus("PENDING")}>{m.link.enable}</button>
    {deleteControl}
    {error && <p className="status error" role="alert">{error}</p>}
    {dialog}
  </div>;
  return <div className="device-actions">
    {branchControl}
    {/* Linked already: changing the phone is the rare case, so it stays quiet. */}
    {status === "ACTIVE" ? <button type="button" className="quiet-button with-icon" title={m.link.replaceHint} onClick={() => setLinkOpen(true)}><Icon name="link" size={18} />{m.link.replacePhone}</button>
      : <button type="button" className="with-icon" onClick={() => setLinkOpen(true)}><Icon name="link" size={18} />{m.link.linkPhone}</button>}
    <button className="text-button danger" type="button" disabled={busy} onClick={() => void setStatus("DISABLED")}>{m.link.disable}</button>
    {status === "PENDING" && deleteControl}
    {error && <p className="status error" role="alert">{error}</p>}
    {dialog}
    <LinkPhoneDialog deviceId={id} name={name} token={token} open={linkOpen} onOpenChange={(open) => { setLinkOpen(open); if (!open) changed(); }} />
  </div>;
}
