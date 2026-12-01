import { useLayoutEffect, useRef } from "react";
import { useI18n } from "../i18n";
import { Icon } from "./Brand";

export type SearchField = "all" | "amount" | "reference" | "name" | "device" | "person";

/** Arabic-Indic and Persian digits as ASCII, so "٥٠٠" and "500" match the same. */
export function plainDigits(text: string): string {
  return text.replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660)).replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x06f0)).replace(/٫/g, ".").replace(/٬/g, ",");
}

/** One search box with "search in" beside it (every field, or one), the
 * same on every list page. The server does the matching. */
export function SearchBar({ value, onChange, field, onField, fields, placeholder }: { value: string; onChange: (value: string) => void; field: SearchField; onField: (field: SearchField) => void; fields: SearchField[]; placeholder?: string }) {
  const { messages: m } = useI18n(); const s = m.search;
  // "Search in" as wide as the choice it shows, no wider: the rest of the
  // bar is the box (on a phone it left room for two or three letters).
  const select = useRef<HTMLSelectElement>(null); const mirror = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const box = select.current; const text = mirror.current; if (!box || !text) return;
    const style = getComputedStyle(box);
    text.style.font = style.font; text.style.letterSpacing = style.letterSpacing;
    // Text, its padding, and the phone's own dropdown arrow inside the box.
    const width = Math.ceil(text.getBoundingClientRect().width + parseFloat(style.paddingInlineStart || "0") + parseFloat(style.paddingInlineEnd || "0")) + 22;
    box.style.width = width + "px";
  }, [field, s.fields]);
  return <div className="search-bar" role="search">
    <label className="search-field"><span className="sr-only">{s.in}</span>
      <span ref={mirror} className="search-field-measure" aria-hidden="true">{s.fields[field]}</span>
      <select ref={select} aria-label={s.in} value={field} onChange={(e) => onField(e.target.value as SearchField)}>{(["all", ...fields.filter((f) => f !== "all")] as SearchField[]).map((f) => <option key={f} value={f}>{s.fields[f]}</option>)}</select></label>
    <span className="search-icon" aria-hidden="true"><Icon name="search" size={18} /></span>
    <input type="search" aria-label={m.filters.search} placeholder={placeholder ?? s.placeholder} value={value} maxLength={64} onChange={(e) => onChange(e.target.value)} />
    {value && <button type="button" className="search-clear" aria-label={s.clear} title={s.clear} onClick={() => onChange("")}><Icon name="close" size={16} /></button>}
  </div>;
}
