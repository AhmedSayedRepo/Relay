import { describe, expect, it } from "vitest";
import { chooseCompany, companyHeader, companyName } from "./company";

describe("company choice", () => {
  it("is sent with every request and clears the branch when it changes", () => {
    localStorage.setItem("relay.branch", "maadi");
    chooseCompany("c2");
    expect(companyHeader()).toEqual({ "X-Relay-Tenant": "c2" });
    expect(localStorage.getItem("relay.company")).toBe("c2");
    expect(localStorage.getItem("relay.branch")).toBeNull();
    chooseCompany(null);
    expect(companyHeader()).toEqual({});
  });
  it("shows the Arabic name in Arabic", () => {
    const company = { id: "c1", name: "AbuAfsa", name_ar: "أبو عفصه" };
    expect(companyName(company, "ar")).toBe("أبو عفصه");
    expect(companyName(company, "en")).toBe("AbuAfsa");
  });
});
