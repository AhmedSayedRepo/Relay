import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BranchProvider, useBranches } from "./branches";
import { Layout } from "./components/Layout";
import { I18nProvider } from "./i18n";
import { ThemeProvider } from "./preferences";

const json = (value: unknown) => Promise.resolve(new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } }));
const branch = (id: string, name: string) => ({ id, name, name_ar: null, active: true, device_count: 1, close_at: null, close_on: false });
type Call = { url: string; branch: string | null };

function serve(branches: unknown[]) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation((request, init) => {
    const headers = (init?.headers ?? {}) as Record<string, string>;
    calls.push({ url: String(request), branch: headers["X-Relay-Branch"] ?? null });
    return String(request).includes("/branches") ? json({ items: branches }) : json({ items: [], total: 0 });
  });
  return calls;
}

function Page() { const { chosen } = useBranches(); return <p>page for {chosen ?? "all"}</p>; }
const mount = () => render(<ThemeProvider><I18nProvider><BranchProvider token="t"><MemoryRouter><Routes><Route element={<Layout token="test-token" signOut={() => undefined} />}><Route index element={<Page />} /></Route></Routes></MemoryRouter></BranchProvider></I18nProvider></ThemeProvider>);

beforeEach(() => { vi.restoreAllMocks(); localStorage.clear(); });
afterEach(() => cleanup());

describe("branches", () => {
  it("shows no branch picker with one branch, as before branches", async () => {
    const calls = serve([branch("main", "Main branch")]);
    mount();
    await waitFor(() => expect(calls.some((call) => call.url.endsWith("/branches"))).toBe(true));
    expect(screen.queryByRole("button", { name: /Branch/ })).toBeNull();
    // The account (email and role) is its own menu.
    expect(screen.getByRole("button", { name: "Account" })).toBeInTheDocument();
  });

  it("picks a branch beside the account and sends it with every request", async () => {
    const calls = serve([branch("main", "Main branch"), branch("maadi", "Maadi")]);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /All branches/ }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: /Maadi/ }));
    expect(await screen.findByText("page for maadi")).toBeInTheDocument();
    expect(localStorage.getItem("relay.branch")).toBe("maadi");
    const { api } = await import("./api");
    await api("/transactions", "t");
    expect(calls.at(-1)).toEqual({ url: "/api/v1/transactions", branch: "maadi" });
    fireEvent.click(screen.getByRole("button", { name: /Maadi/ }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: /All branches/ }));
    await api("/transactions", "t");
    expect(calls.at(-1)?.branch).toBeNull();
  });

  it("forgets a chosen branch that is gone", async () => {
    localStorage.setItem("relay.branch", "closed");
    const { branchHeader } = await import("./branches");
    serve([branch("main", "Main branch"), branch("maadi", "Maadi")]);
    mount();
    expect(await screen.findByText("page for all")).toBeInTheDocument();
    await waitFor(() => expect(localStorage.getItem("relay.branch")).toBeNull());
    expect(branchHeader()).toEqual({});
  });
});
