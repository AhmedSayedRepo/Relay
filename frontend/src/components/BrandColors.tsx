import type { CSSProperties, ReactNode } from "react";
import { ACCENT_PRESETS, PRESETS, readableText, RELAY_COLOR, shades, TEXT_PRESETS } from "../branding";
import { useI18n } from "../i18n";
import { RelayMark } from "./Brand";

export type Colors = { color: string | null; accent: string | null; text: string | null };

/** One row of colour choices: an optional "automatic", the presets, and any other colour. */
function ColorRow({ label, value, presets, auto, fallback, disabled, onChange }: { label: string; value: string | null; presets: readonly string[]; auto?: string; fallback: string; disabled?: boolean; onChange: (value: string | null) => void }) {
  const { messages: m } = useI18n(); const g = m.branding;
  const other = !!value && !presets.includes(value);
  return <div className="color-pick" role="group" aria-label={label}>
    {auto && <button type="button" className={"auto-color" + (value ? "" : " chosen")} aria-pressed={!value} disabled={disabled} onClick={() => onChange(null)}>{auto}</button>}
    {presets.map((preset) => <button key={preset} type="button" aria-label={preset} aria-pressed={value === preset} disabled={disabled} style={{ background: preset }} onClick={() => onChange(preset)} />)}
    {/* Any colour: the phone's or browser's own colour picker. */}
    <label className={"custom-color" + (other ? " chosen" : "")}><span className="custom-swatch" aria-hidden="true" style={other ? { background: value } : undefined} />{g.custom}{other && <bdi className="custom-code" dir="ltr">{value}</bdi>}<input type="color" aria-label={label + " · " + g.custom} disabled={disabled} value={value ?? fallback} onChange={(event) => onChange(event.target.value)} /></label>
  </div>;
}

/** The company's main colour, accent and text colour, with a preview of the
 * portal's side menu (the platform's company page and the company's own settings). */
export function BrandColors({ value, onChange, name, logo, disabled }: { value: Colors; onChange: (value: Colors) => void; name: ReactNode; logo?: string | null; disabled?: boolean }) {
  const { messages: m } = useI18n(); const g = m.branding; const c = m.brandColors;
  const textOk = !value.text || readableText(value.text);
  const look = shades(value.color ?? RELAY_COLOR, { accent: value.accent, text: value.text });
  const glow = look?.["--company-glow"];
  return <>
    <h3>{g.color}</h3>
    <ColorRow label={g.color} value={value.color} presets={PRESETS} fallback={RELAY_COLOR} disabled={disabled} onChange={(color) => onChange({ ...value, color })} />
    {value.color && <button type="button" className="text-button reset-color" disabled={disabled} onClick={() => onChange({ ...value, color: null })}>{g.reset}</button>}
    <p className="hint">{g.colorHint}</p>
    <h3>{c.accent}</h3>
    <ColorRow label={c.accent} value={value.accent} presets={ACCENT_PRESETS} auto={c.auto} fallback="#f2b13d" disabled={disabled} onChange={(accent) => onChange({ ...value, accent })} />
    <p className="hint">{c.accentHint}</p>
    <h3>{c.text}</h3>
    <ColorRow label={c.text} value={value.text} presets={TEXT_PRESETS} auto={c.auto} fallback="#ffffff" disabled={disabled} onChange={(text) => onChange({ ...value, text })} />
    {textOk ? <p className="hint">{c.textHint}</p> : <p className="status error" role="alert">{c.unreadable}</p>}
    <h3>{g.preview}</h3>
    <div className="brand-preview" style={{ background: look?.["--company-brand"] ?? RELAY_COLOR, color: (textOk && value.text) || "#fff", ...(glow ? { "--preview-glow": glow } : {}) } as CSSProperties}>
      {logo ? <img className="company-logo" src={logo} alt="" /> : <RelayMark size={38} />}
      <strong><bdi>{name}</bdi></strong>{glow && <i className="preview-dot" aria-hidden="true" />}<span>{g.button}</span></div>
  </>;
}

/** Whether these colours can be saved (a text colour must stay readable). */
export const colorsOk = (value: Colors) => !value.text || readableText(value.text);
