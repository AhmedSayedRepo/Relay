import { describe, expect, it } from "vitest";
import { shouldOfferFingerprint } from "./auth";

describe("fingerprint offer", () => {
  it("offers when nothing is saved", () => {
    expect(shouldOfferFingerprint(false, "a@x.com", null)).toBe(true);
  });
  it("offers another account than the saved one, once", () => {
    expect(shouldOfferFingerprint(true, "New@X.com", "old@x.com")).toBe(true);
    expect(shouldOfferFingerprint(true, "new@x.com ", "new@x.com")).toBe(false);
  });
  it("asks once when the saved account is not known yet", () => {
    expect(shouldOfferFingerprint(true, "a@x.com", null)).toBe(true);
  });
});
