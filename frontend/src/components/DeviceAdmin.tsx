import { FormEvent, useState } from "react";
import { ApiError, send } from "../api";
import { useI18n } from "../i18n";
import { Icon } from "./Brand";
import { useConfirm, useToast } from "./Feedback";
import { LinkPhoneDialog } from "./LinkPhone";

function suggestedId() {
  const bytes = crypto.getRandomValues(new Uint8Array(3));
  return "phone-" + Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function AddDevice({ token, added }: { token: string; added: (device: { id: string; name: string }) => void }) {
  const { messages: m } = useI18n();
  const [open, setOpen] = useState(false); const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const [deviceId, setDeviceId] = useState(suggestedId);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget); setBusy(true); setError("");
    try {
      const device = await send<{ id: string; name: string }>("/devices", { name: String(form.get("name") || "").trim(), external_device_id: String(form.get("deviceId") || "").trim(), platform: "android" }, { token });
      setOpen(false); setDeviceId(suggestedId()); added(device);
    } catch (err) { setError(err instanceof ApiError && err.status === 409 ? m.link.alreadyExists : m.link.createFailed); } finally { setBusy(false); }
  }
  if (!open) return <button type="button" className="with-icon" onClick={() => setOpen(true)}><Icon name="plus" size={18} />{m.link.addDevice}</button>;
  return <form className="panel add-device" onSubmit={(event) => void submit(event)} aria-labelledby="add-device-title">
    <h2 id="add-device-title">{m.link.addTitle}</h2>
    {error && <p className="status error" role="alert">{error}</p>}
    <div className="field-row">
      <label>{m.link.name}<input name="name" placeholder={m.link.namePlaceholder} maxLength={120} required autoFocus /></label>
      <label>{m.link.deviceId}<input name="deviceId" dir="ltr" value={deviceId} onChange={(event) => setDeviceId(event.target.value)} maxLength={128} required aria-describedby="device-id-hint" /></label>
    </div>
    <p className="hint" id="device-id-hint">{m.link.deviceIdHint}</p>
    <div className="button-row"><button disabled={busy} type="submit">{m.link.create}</button><button className="quiet-button" type="button" onClick={() => setOpen(false)}>{m.link.cancel}</button></div>
  </form>;
}

export function DeviceActions({ id, name, status, token, changed, linkOpen, setLinkOpen }: {
  id: string; name: string; status: string; token: string; changed: () => void; linkOpen: boolean; setLinkOpen: (open: boolean) => void;
}) {
  const { messages: m } = useI18n();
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
  const deleteControl = <button className="text-button danger" type="button" disabled={busy} onClick={() => void remove()}>{m.link.delete}</button>;
  if (status === "DISABLED") return <div className="device-actions">
    <p className="hint">{m.link.disabledNote}</p>
    <button className="quiet-button" type="button" disabled={busy} onClick={() => void setStatus("PENDING")}>{m.link.enable}</button>
    {deleteControl}
    {error && <p className="status error" role="alert">{error}</p>}
    {dialog}
  </div>;
  return <div className="device-actions">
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
