import * as Dialog from "@radix-ui/react-dialog";
import { useRef, useState, type CSSProperties, type ReactNode } from "react";
import { formatMessage, useI18n } from "../i18n";
import { Icon } from "./Brand";

/** One filter in the menu: a list to pick from, two buttons side by side, or a short text. */
export type FilterField = {
  key: string; label: string; value: string; empty: string; set: (value: string) => void;
  options?: [string, string][]; kind?: "select" | "toggle" | "text"; placeholder?: string;
};

/**
 * The search box with one Filters button beside it. The page's filters live
 * in a small menu (a window under the button on computers, a sheet from the
 * bottom on phones); the button counts the ones in use and each shows as a
 * chip under the search, with ✕ to drop it.
 */
export function FilterMenu({ search, fields, total }: { search: ReactNode; fields: FilterField[]; total?: number }) {
  const { locale, messages: m } = useI18n(); const f = m.filterMenu;
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState<CSSProperties>({});
  const trigger = useRef<HTMLButtonElement>(null);
  const used = fields.filter((field) => field.value !== field.empty);
  const label = (field: FilterField) => field.kind === "text" ? field.value : field.options?.find(([value]) => value === field.value)?.[1] ?? field.value;
  const number = (value: number) => new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en").format(value);
  // On computers the window opens under the button, kept on screen.
  const openChange = (next: boolean) => {
    if (next && trigger.current) {
      const box = trigger.current.getBoundingClientRect(); const width = Math.min(384, window.innerWidth - 16);
      const rtl = document.documentElement.dir === "rtl";
      const left = Math.min(Math.max(8, rtl ? box.left : box.right - width), window.innerWidth - width - 8);
      setPlace({ "--menu-top": `${box.bottom + 6}px`, "--menu-left": `${left}px`, "--menu-width": `${width}px` } as CSSProperties);
    }
    setOpen(next);
  };
  return <>
    <div className="filter-row">
      <div className="filter-search">{search}</div>
      <Dialog.Root open={open} onOpenChange={openChange}>
        <Dialog.Trigger asChild><button ref={trigger} type="button" className={"filter-button" + (used.length ? " in-use" : "")} aria-label={used.length ? formatMessage(f.buttonCount, { count: used.length }) : f.button}>
          <Icon name="filter" size={17} /><span className="filter-button-text">{f.button}</span>{used.length > 0 && <span className="filter-count" aria-hidden="true">{number(used.length)}</span>}<Icon name="chevron" size={15} />
        </button></Dialog.Trigger>
        <Dialog.Portal>
          <Dialog.Overlay className="dialog-overlay filter-overlay" />
          <Dialog.Content className="dialog filter-menu" style={place} aria-describedby={undefined}>
            <div className="dialog-heading"><Dialog.Title>{f.title}</Dialog.Title><Dialog.Close asChild><button className="icon-button" type="button" aria-label={m.common.close}><Icon name="close" /></button></Dialog.Close></div>
            <div className="filter-fields">
              {fields.map((field) => <div key={field.key} className={"filter-field" + (field.kind === "toggle" ? " wide" : "") + (field.value !== field.empty ? " set" : "")}>
                {field.kind === "toggle"
                  ? <><span className="filter-label" id={"filter-" + field.key}>{field.label}</span><div className="segmented" role="group" aria-labelledby={"filter-" + field.key}>{field.options?.map(([value, text]) => <button key={value} type="button" aria-pressed={field.value === value} className={field.value === value ? "active" : ""} onClick={() => field.set(value)}>{text}</button>)}</div></>
                  : <label><span className="filter-label">{field.label}</span>{field.kind === "text"
                    ? <input dir="ltr" maxLength={3} placeholder={field.placeholder} value={field.value} onChange={(event) => field.set(event.target.value.toUpperCase())} />
                    : <select value={field.value} onChange={(event) => field.set(event.target.value)}>{field.options?.map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select>}</label>}
              </div>)}
            </div>
            <div className="filter-foot">
              <button type="button" className="quiet-button danger-text" disabled={!used.length} onClick={() => used.forEach((field) => field.set(field.empty))}>{f.clear}</button>
              <Dialog.Close asChild><button type="button">{total === undefined ? f.done : formatMessage(f.show, { count: number(total) })}</button></Dialog.Close>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </div>
    {used.length > 0 && <div className="filter-chips">
      {used.map((field) => <button key={field.key} type="button" className="filter-chip" aria-label={formatMessage(f.remove, { name: field.label, value: label(field) })} onClick={() => field.set(field.empty)}><span>{field.label}:</span> <strong>{label(field)}</strong><Icon name="close" size={13} /></button>)}
      {used.length > 1 && <button type="button" className="filter-clear" onClick={() => used.forEach((field) => field.set(field.empty))}>{f.clearAll}</button>}
    </div>}
  </>;
}
