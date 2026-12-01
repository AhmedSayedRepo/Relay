import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BranchProvider } from "./branches";
import { BankAccountsCard } from "./components/BankAccountsCard";
import { I18nProvider } from "./i18n";
import { ThemeProvider } from "./preferences";

const json = (value: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } }));
const branch = (id: string, name: string) => ({ id, name, name_ar: null, active: true, device_count: 1, close_at: null, close_on: false });

function serve(branches: unknown[]) {
  const writes: { method: string; url: string; body: unknown }[] = [];
  let accounts = [{ id: "cib", name: "CIB company", active: true, all_branches: true, branch_ids: [] as string[], devices: [{ id: "bank-1", name: "Bank phone" }] }];
  vi.spyOn(globalThis, "fetch").mockImplementation((request, init) => {
    const url = String(request);
    if (init?.method === "POST" || init?.method === "PATCH") {
      const body = JSON.parse(String(init.body)) as { name: string; all_branches: boolean; branch_ids: string[] };
      writes.push({ method: init.method, url, body });
      accounts = [...accounts, { id: "new", name: body.name, active: true, all_branches: body.all_branches, branch_ids: body.branch_ids, devices: [] }];
      return json(accounts.at(-1), 201);
    }
    if (url.includes("/branches")) return json({ items: branches });
    if (url.includes("/bank-accounts")) return json({ items: accounts });
    if (url.includes("/operations/devices")) return json({ items: [{ id: "bank-1", name: "Bank phone" }, { id: "bank-2", name: "Maadi phone" }], total: 2 });
    return json({});
  });
  return writes;
}
const mount = () => render(<ThemeProvider><I18nProvider><BranchProvider token="t"><BankAccountsCard token="t" /></BranchProvider></I18nProvider></ThemeProvider>);

beforeEach(() => { vi.restoreAllMocks(); localStorage.clear(); });
afterEach(() => cleanup());

describe("bank accounts", () => {
  it("lists accounts and adds one for some branches", async () => {
    const writes = serve([branch("main", "Main branch"), branch("maadi", "Maadi")]);
    mount();
    expect(await screen.findByText("CIB company")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add account" }));
    fireEvent.change(screen.getByLabelText("Account name"), { target: { value: "QNB Maadi" } });
    fireEvent.change(screen.getByLabelText("Bank SMS phone"), { target: { value: "bank-2" } });
    fireEvent.click(await screen.findByRole("radio", { name: "Some branches" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose the branches this account is for.");
    expect(writes).toEqual([]);
    fireEvent.click(screen.getByRole("checkbox", { name: "Maadi" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toEqual({ method: "POST", url: "/api/v1/bank-accounts", body: { name: "QNB Maadi", all_branches: false, branch_ids: ["maadi"], device_ids: ["bank-2"] } });
  });

  it("asks nothing about branches when the company has one", async () => {
    const writes = serve([branch("main", "Main branch")]);
    mount();
    const card = (await screen.findByText("CIB company")).closest("li") as HTMLElement;
    expect(within(card).getByText("All branches")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add account" }));
    expect(screen.queryByRole("radio", { name: "Some branches" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Account name"), { target: { value: "NBE" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toEqual({ name: "NBE", all_branches: true, branch_ids: [], device_ids: [] });
  });
});
