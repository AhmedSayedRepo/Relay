import { describe, expect, it } from "vitest";
import { contrastWithWhite, shades } from "./branding";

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
});
