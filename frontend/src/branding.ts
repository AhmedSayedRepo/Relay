/** A company's look in the portal: its logo and one main colour. The colour
 * is made dark enough for white text (and darker still in dark mode), so any
 * colour the platform owner picks stays readable. */
export type Branding = { color: string | null; logo_url: string | null; watermark?: boolean; accent?: string | null; text_color?: string | null };
/** The portal's colours beside the main one: the accent (the side menu's
 * edges and marks) and the text on the main colour; null: Relay's own. */
export type Extras = { accent?: string | null; text?: string | null };

type Rgb = [number, number, number];
const hex = (value: string): Rgb | null => {
  const found = /^#?([0-9a-f]{6})$/i.exec(value.trim());
  if (!found) return null;
  const n = parseInt(found[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
};
const toHex = (rgb: Rgb) => "#" + rgb.map((part) => Math.round(Math.max(0, Math.min(255, part))).toString(16).padStart(2, "0")).join("");
const channel = (value: number) => { const v = value / 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
const luminance = ([r, g, b]: Rgb) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
/** Contrast of white text on this colour (WCAG). */
export const contrastWithWhite = (rgb: Rgb) => 1.05 / (luminance(rgb) + 0.05);
/** Contrast of this text colour on this background (WCAG). */
const contrast = (text: Rgb, background: Rgb) => (Math.max(luminance(text), luminance(background)) + 0.05) / (Math.min(luminance(text), luminance(background)) + 0.05);
const WHITE: Rgb = [255, 255, 255];
const mix = (rgb: Rgb, toward: Rgb, share: number): Rgb => [0, 1, 2].map((i) => rgb[i] + (toward[i] - rgb[i]) * share) as Rgb;

/** Darken until the text colour (white unless given) reaches `target` contrast. */
function darkEnough(rgb: Rgb, target: number, text: Rgb = WHITE): Rgb {
  let value = rgb;
  for (let step = 0; step < 40 && contrast(text, value) < target; step += 1) value = mix(value, [0, 0, 0], 0.08);
  return value;
}

/** A text colour light enough to read on the main colour once it is darkened
 * (as white is); a dark one never could be, so it is refused. */
export function readableText(color: string | null | undefined): boolean {
  const rgb = color ? hex(color) : null;
  return !!rgb && contrast(rgb, [0, 0, 0]) >= 9;
}

/** The portal's colours for one company colour; null for a colour that is not #rrggbb. */
export function shades(color: string, extras: Extras = {}): Record<string, string> | null {
  const rgb = hex(color);
  if (!rgb) return null;
  const text = extras.text && readableText(extras.text) ? hex(extras.text) : null;
  const ink = text ?? WHITE;
  const brand = darkEnough(rgb, 7, ink);
  const dark = darkEnough(mix(rgb, [10, 20, 24], 0.55), 12, ink);
  const accent = extras.accent ? hex(extras.accent) : null;
  const values: Record<string, string> = {
    "--company-brand": toHex(brand), "--company-brand-2": toHex(darkEnough(mix(brand, [255, 255, 255], 0.14), 4.5, ink)),
    "--company-brand-dark": toHex(dark), "--company-brand-2-dark": toHex(darkEnough(mix(dark, [255, 255, 255], 0.12), 4.5, ink)),
    "--company-glow": toHex(glow(accent ?? rgb)),
  };
  if (text) values["--company-text"] = toHex(text);
  return values;
}

/** The chosen colour as it was, for small marks on the dark company colour
 * (the rail's edge, the open page's bar): a light colour stays itself, so
 * cyan still shows as cyan though its backgrounds are darkened for white
 * text; a dark one is lightened until it stands out from them. */
function glow(rgb: Rgb): Rgb {
  let value = rgb;
  for (let step = 0; step < 40 && contrastWithWhite(value) > 2.6; step += 1) value = mix(value, [255, 255, 255], 0.08);
  return value;
}

/** Relay's own main colour: the base for an accent or text colour chosen alone. */
export const RELAY_COLOR = "#103e46";

/** Apply (or, with no colour, remove) the company colours on the page. */
export function applyBranding(color: string | null, extras: Extras = {}) {
  const root = document.documentElement;
  const base = color ?? (extras.accent || extras.text ? RELAY_COLOR : null);
  const values = base ? shades(base, extras) : null;
  for (const key of ["--company-brand", "--company-brand-2", "--company-brand-dark", "--company-brand-2-dark", "--company-glow", "--company-text"]) root.style.removeProperty(key);
  delete root.dataset.text;
  if (!values) { delete root.dataset.branded; return; }
  for (const [key, value] of Object.entries(values)) root.style.setProperty(key, value);
  root.dataset.branded = "true";
  if (values["--company-text"]) root.dataset.text = "true";
}

export const PRESETS = ["#103e46", "#1f4e8c", "#5b2a86", "#8c1d40", "#a2381c", "#6b4e16", "#2f6b2f", "#334155"];
/** Accents: bright enough to show on any dark main colour. */
export const ACCENT_PRESETS = ["#f2b13d", "#35c3a8", "#ef7d57", "#7cc4ff", "#e879a6", "#b6e36b", "#ffffff"];
/** Text on the main colour: light ones only (the main colour is darkened for them). */
export const TEXT_PRESETS = ["#ffffff", "#fff4d6", "#e3f0ff", "#e6f4ea"];

/** Saved logos: a white square of this side, whatever was chosen (sharp
 * even as the large watermark on a phone). */
export const LOGO_SIDE = 1024;
/** The chosen picture's longer side must reach this (smaller looks blurred). */
export const LOGO_SMALLEST = 512;
// The server keeps logos up to 256 KB (and phones already released fetch no more).
const LOGO_MOST = 256 * 1024;

/**
 * Any picture fitted whole, centred in a white LOGO_SIDE square (as the
 * portal, the email and the app show it): wide or tall logos are never cut.
 * PNG, or JPEG when the PNG is over 256 KB.
 */
export async function fitLogo(file: Blob): Promise<{ blob: Blob; type: string } | "small" | "unreadable"> {
  const url = URL.createObjectURL(file);
  try {
    const image = await new Promise<HTMLImageElement>((done, fail) => { const value = new Image(); value.onload = () => done(value); value.onerror = () => fail(new Error("unreadable")); value.src = url; });
    const width = image.naturalWidth; const height = image.naturalHeight;
    if (!width || !height) return "unreadable";
    if (Math.max(width, height) < LOGO_SMALLEST) return "small";
    const canvas = document.createElement("canvas"); canvas.width = LOGO_SIDE; canvas.height = LOGO_SIDE;
    const context = canvas.getContext("2d"); if (!context) return "unreadable";
    context.fillStyle = "#ffffff"; context.fillRect(0, 0, LOGO_SIDE, LOGO_SIDE);
    // A thin margin, so nothing touches the rounded corners.
    const scale = Math.min((LOGO_SIDE * 0.94) / width, (LOGO_SIDE * 0.94) / height);
    const drawnWidth = width * scale; const drawnHeight = height * scale;
    context.imageSmoothingQuality = "high";
    context.drawImage(image, (LOGO_SIDE - drawnWidth) / 2, (LOGO_SIDE - drawnHeight) / 2, drawnWidth, drawnHeight);
    for (const [type, quality] of [["image/png", undefined], ["image/jpeg", 0.92], ["image/jpeg", 0.85], ["image/jpeg", 0.75]] as const) {
      const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, type, quality));
      if (blob && blob.size <= LOGO_MOST) return { blob, type };
    }
    return "unreadable";
  } catch { return "unreadable"; } finally { URL.revokeObjectURL(url); }
}

/** The last company look seen on this device, applied before the page draws so
 * a reload never flashes Relay's own colours first. */
export type SavedLook = { color: string | null; logo: string | null; watermark: boolean; accent?: string | null; text?: string | null };
const LOOK_KEY = "relay.look";

export function savedLook(): SavedLook | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(LOOK_KEY) ?? "null");
    if (!value || typeof value !== "object") return null;
    const look = value as Partial<SavedLook>;
    const text = (key: keyof SavedLook) => typeof look[key] === "string" ? look[key] as string : null;
    return { color: text("color"), logo: text("logo"), watermark: look.watermark !== false, accent: text("accent"), text: text("text") };
  } catch { return null; }
}

export function rememberLook(look: SavedLook | null) {
  try { if (look) localStorage.setItem(LOOK_KEY, JSON.stringify(look)); else localStorage.removeItem(LOOK_KEY); } catch { /* private mode */ }
}
