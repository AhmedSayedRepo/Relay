import { cleanup, render, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "./i18n";
import { CollectionSettings, CompareReceipts, DuplicateDetail, SmsSources, SmsVerificationPanel, TransactionDetail } from "./pages";
import { ThemeProvider } from "./preferences";

// An id from the address bar or the server must stay one path segment (#275).
// React Router decodes %2F, so without encodeURIComponent this id would walk
// up to /api/v1/users and add a query of its own.
const hostile = "../../users?role=OWNER#x";
const encoded = encodeURIComponent(hostile);

function requested(fetcher: { mock: { calls: unknown[][] } }) { return fetcher.mock.calls.map(([url]) => String(url)); }
function expectOneSegment(urls: string[], prefix: string) {
  const mine = urls.filter((url) => url.startsWith(prefix));
  expect(mine.length).toBeGreaterThan(0);
  for (const url of mine) expect(url.startsWith(prefix + encoded)).toBe(true);
  for (const url of urls) { expect(url).not.toContain("/users"); expect(url).not.toContain("role=OWNER"); expect(url).not.toContain("#"); }
}
function atRoute(routePath: string, element: React.ReactNode) {
  const path = routePath.replace(":id", encoded);
  return render(<ThemeProvider><I18nProvider><MemoryRouter initialEntries={[path]}><Routes><Route path={routePath} element={element} /></Routes></MemoryRouter></I18nProvider></ThemeProvider>);
}

beforeEach(() => { vi.restoreAllMocks(); localStorage.clear(); });
afterEach(() => cleanup());

describe("ids in API paths stay one encoded segment", () => {
  it.each([
    ["/transactions/:id", <TransactionDetail token="token" />, "/api/v1/transactions/"],
    ["/duplicates/:id", <DuplicateDetail token="token" />, "/api/v1/duplicate-groups/"],
    ["/compare/:id", <CompareReceipts token="token" />, "/api/v1/transactions/"],
  ])("route %s", async (routePath, element, prefix) => {
    const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation(() => Promise.resolve(new Response("{}", { status: 404, headers: { "Content-Type": "application/json" } })));
    atRoute(routePath, element);
    await waitFor(() => expect(fetcher).toHaveBeenCalled());
    expectOneSegment(requested(fetcher), prefix);
  });

  it.each([
    ["SmsVerificationPanel", <SmsVerificationPanel id={hostile} token="token" />, "/api/v1/receipts/"],
    ["SmsSources", <SmsSources deviceId={hostile} token="token" accounts={[]} />, "/api/v1/devices/"],
    ["CollectionSettings", <CollectionSettings deviceId={hostile} token="token" />, "/api/v1/devices/"],
  ])("%s", async (_name, element, prefix) => {
    const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation(() => Promise.resolve(new Response("{}", { status: 404, headers: { "Content-Type": "application/json" } })));
    render(<ThemeProvider><I18nProvider>{element}</I18nProvider></ThemeProvider>);
    await waitFor(() => expect(fetcher).toHaveBeenCalled());
    expectOneSegment(requested(fetcher), prefix);
  });
});
