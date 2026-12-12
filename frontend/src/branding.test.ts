import { describe, expect, it } from "vitest";
import { contrastWithWhite, readableText, shades } from "./branding";

const rgb = (value: string) => [1, 3, 5].map((i) => parseInt(value.slice(i, i + 2), 16)) as [number, number, number];

describe("company colours", () => {
  it("darkens a light colour for white text, but keeps it as chosen for small marks", () => {
    const cyan = shades("#00ffff")!;
    expect(cyan["--company-brand"]).toBe("#005e5e");
    expect(contrastWithWhite(rgb(cyan["--company-brand"]))).toBeGreaterThanOrEqual(7);
    expect(cyan["--company-glow"]).toBe("#00ffff");
  });
  it("lightens a dark colour's mark so it stands out from its backgrounds", () => {
    const blue = shades("#1f4e8c")!;
    expect(blue["--company-brand"]).toBe("#1f4e8c");
    expect(contrastWithWhite(rgb(blue["--company-glow"]))).toBeLessThanOrEqual(2.6);
  });
  it("uses a chosen accent for the marks, and darkens the main colour for a chosen text colour", () => {
    const look = shades("#1f4e8c", { accent: "#f2b13d", text: "#fff4d6" })!;
    expect(look["--company-glow"]).toBe("#f2b13d");
    expect(look["--company-text"]).toBe("#fff4d6");
    expect(shades("#1f4e8c", { text: "#162d31" })!["--company-text"]).toBeUndefined();
  });
  it("refuses a dark text colour", () => {
    expect(readableText("#ffffff")).toBe(true);
    expect(readableText("#fff4d6")).toBe(true);
    expect(readableText("#162d31")).toBe(false);
    expect(readableText("red")).toBe(false);
  });
});
