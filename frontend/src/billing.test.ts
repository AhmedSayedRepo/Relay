import { describe, expect, it } from "vitest";
import { planLimitText } from "./billing";
import { ar } from "./i18n/ar";
import { en } from "./i18n/en";

describe("plan limit message", () => {
  it("is shown in the page's language", () => {
    expect(planLimitText("Your plan allows 3 phones.", ar)).toContain("3 موبايلات");
    expect(planLimitText("Your plan allows 1 branches.", en)).toBe("Your plan allows 1 branches. Contact Relay to upgrade.");
    expect(planLimitText("Something else", en)).toBeNull();
  });
});
