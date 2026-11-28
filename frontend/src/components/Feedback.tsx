import * as Dialog from "@radix-ui/react-dialog";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useI18n } from "../i18n";

/* A small window that asks before an action (instead of the browser's
   confirm/prompt, which the phone app's WebView does not show at all), and a
   toast that says an action was done. */

type Ask = {
  title?: string;
  message: string;
  confirm?: string;
  cancel?: string;
  danger?: boolean;
  /** Ask for a value too (a new password, say); the answer is the value. */
  input?: { label: string; type?: "text" | "password"; minLength?: number; maxLength?: number };
};
type Open = Ask & { resolve: (value: string | null) => void };

/** `confirm` resolves true/false; `prompt` resolves the typed value or null. Render `dialog` once in the component. */
export function useConfirm() {
  const { messages: m } = useI18n();
  const [open, setOpen] = useState<Open | null>(null);
  const [value, setValue] = useState("");
  const current = useRef<Open | null>(null);
  const ask = useCallback((options: Ask) => new Promise<string | null>((resolve) => {
    current.current?.resolve(null);
    const next = { ...options, resolve };
    current.current = next; setValue(""); setOpen(next);
  }), []);
  const finish = (answer: string | null) => { const item = current.current; current.current = null; setOpen(null); item?.resolve(answer); };
  // An unmounted page never leaves a caller waiting.
  useEffect(() => () => { current.current?.resolve(null); current.current = null; }, []);
  const confirm = useCallback(async (options: Omit<Ask, "input">) => (await ask(options)) !== null, [ask]);
  const prompt = useCallback((options: Ask & { input: NonNullable<Ask["input"]> }) => ask(options), [ask]);
  const submit = (event: FormEvent) => { event.preventDefault(); if (!open) return; finish(open.input ? value : ""); };
  const dialog = <Dialog.Root open={open !== null} onOpenChange={(next) => { if (!next) finish(null); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="dialog-overlay" />
      <Dialog.Content className="dialog confirm-dialog" role="alertdialog" aria-describedby="confirm-message">
        {open && <form onSubmit={submit}>
          <Dialog.Title className="confirm-title">{open.title ?? m.common.confirmTitle}</Dialog.Title>
          <Dialog.Description id="confirm-message" className="confirm-message">{open.message}</Dialog.Description>
          {open.input && <label className="confirm-input">{open.input.label}<input type={open.input.type ?? "text"} value={value} onChange={(event) => setValue(event.target.value)} minLength={open.input.minLength} maxLength={open.input.maxLength} required autoFocus autoComplete={open.input.type === "password" ? "new-password" : "off"} /></label>}
          <div className="confirm-actions">
            <button type="button" className="quiet-button" onClick={() => finish(null)} autoFocus={!open.input}>{open.cancel ?? m.common.cancel}</button>
            <button type="submit" className={open.danger ? "danger-button" : undefined}>{open.confirm ?? m.common.confirm}</button>
          </div>
        </form>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
  return { confirm, prompt, dialog };
}

type Toast = { id: number; text: string; error: boolean };
const ToastContext = createContext<(text: string, error?: boolean) => void>(() => undefined);

/** Toasts outlive the page that raised them (an action that moves on to the next receipt). */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const next = useRef(0);
  const show = useCallback((text: string, error = false) => {
    if (!text) return;
    const id = ++next.current;
    setItems((now) => [...now.filter((item) => item.text !== text), { id, text, error }].slice(-3));
    window.setTimeout(() => setItems((now) => now.filter((item) => item.id !== id)), error ? 8000 : 4500);
  }, []);
  return <ToastContext.Provider value={show}>{children}
    <div className="toast-stack" aria-live="polite">{items.map((item) => <p key={item.id} className={"status toast" + (item.error ? " error" : "")} role={item.error ? "alert" : "status"}>{item.text}</p>)}</div>
  </ToastContext.Provider>;
}

export function useToast() { return useContext(ToastContext); }
