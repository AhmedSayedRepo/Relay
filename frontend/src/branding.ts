/** A company's look in the portal: its logo and one main colour. The colour
 * is made dark enough for white text (and darker still in dark mode), so any
 * colour the platform owner picks stays readable. */
export type Branding = { color: string | null; logo_url: string | null; watermark?: boolean };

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
const mix = (rgb: Rgb, toward: Rgb, share: number): Rgb => [0, 1, 2].map((i) => rgb[i] + (toward[i] - rgb[i]) * share) as Rgb;

/** Darken until white text reaches `target` contrast. */
function darkEnough(rgb: Rgb, target: number): Rgb {
  let value = rgb;
  for (let step = 0; step < 40 && contrastWithWhite(value) < target; step += 1) value = mix(value, [0, 0, 0], 0.08);
  return value;
}

/** The portal's colours for one company colour; null for a colour that is not #rrggbb. */
export function shades(color: string): Record<string, string> | null {
  const rgb = hex(color);
  if (!rgb) return null;
  const brand = darkEnough(rgb, 7);
  const dark = darkEnough(mix(rgb, [10, 20, 24], 0.55), 12);
  return {
    "--company-brand": toHex(brand), "--company-brand-2": toHex(darkEnough(mix(brand, [255, 255, 255], 0.14), 4.5)),
    "--company-brand-dark": toHex(dark), "--company-brand-2-dark": toHex(mix(dark, [255, 255, 255], 0.12)),
    "--company-glow": toHex(glow(rgb)),
  };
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

/** Apply (or, with no colour, remove) the company colour on the page. */
export function applyBranding(color: string | null) {
  const root = document.documentElement; const values = color ? shades(color) : null;
  for (const key of ["--company-brand", "--company-brand-2", "--company-brand-dark", "--company-brand-2-dark", "--company-glow"]) root.style.removeProperty(key);
  if (!values) { delete root.dataset.branded; return; }
  for (const [key, value] of Object.entries(values)) root.style.setProperty(key, value);
  root.dataset.branded = "true";
}

export const PRESETS = ["#103e46", "#1f4e8c", "#5b2a86", "#8c1d40", "#a2381c", "#6b4e16", "#2f6b2f", "#334155"];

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
export type SavedLook = { color: string | null; logo: string | null; watermark: boolean };
const LOOK_KEY = "relay.look";

export function savedLook(): SavedLook | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(LOOK_KEY) ?? "null");
    if (!value || typeof value !== "object") return null;
    const look = value as Partial<SavedLook>;
    return { color: typeof look.color === "string" ? look.color : null, logo: typeof look.logo === "string" ? look.logo : null, watermark: look.watermark !== false };
  } catch { return null; }
}

export function rememberLook(look: SavedLook | null) {
  try { if (look) localStorage.setItem(LOOK_KEY, JSON.stringify(look)); else localStorage.removeItem(LOOK_KEY); } catch { /* private mode */ }
}
