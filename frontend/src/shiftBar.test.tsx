import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cairoDate } from "./hooks";
import { I18nProvider } from "./i18n";
import { Dashboard, Transactions } from "./pages";
import { ThemeProvider } from "./preferences";
import { RoleContext } from "./role";

const json = (value: unknown) => Promise.resolve(new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } }));
const today = cairoDate(); const yesterday = cairoDate(1);
const at = (day: string, time: string) => new Date(`${day}T${time}:00+02:00`).toISOString();
const shift = (id: string, day: string, number: number, from: string, to: string | null) => ({ id, day, number, opened_at: at(day, from), closed_at: to && at(day, to), note: null, open: to === null });
const open = shift("t3", today, 3, "16:00", null);
const week = [open, shift("t2", today, 2, "07:00", "16:00"), shift("y1", yesterday, 1, "07:00", "16:00")];
const dashboard = { date_from: today, date_to: today, final_transaction_count: 0, totals_by_currency: [], review_totals_by_currency: [], bank_sms_received_totals: [], transactions_by_device: [], duplicate_group_count: 0, receipt_image_activity: 0, sms_activity: 0, hidden_image_count: 0 };

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.sessionStorage.clear(); });

function mount() {
  const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation((request) => {
    const url = String(request);
    if (url.includes("/shifts")) return json({ items: url.includes("date_from=") ? week : [], open });
    if (url.includes("/dashboard")) return json(dashboard);
    if (url.includes("/transactions")) return json({ items: [], total: 0, limit: 50, offset: 0 });
    return json({});
  });
  render(<ThemeProvider><I18nProvider><MemoryRouter><Dashboard token="t" /></MemoryRouter></I18nProvider></ThemeProvider>);
  return fetcher;
}
const dashboardUrls = (fetcher: ReturnType<typeof mount>) => fetcher.mock.calls.map(([request]) => String(request)).filter((url) => url.includes("/dashboard"));

describe("Dashboard shift bar", () => {
  it("outlines every day of a chosen period, on phones as on computers", async () => {
    window.sessionStorage.setItem("relay.filters.period", JSON.stringify({ period: { kind: "range", from: yesterday, to: today }, open: null }));
    mount();
    const bar = await screen.findByRole("group", { name: "Shifts" });
    await waitFor(() => expect(bar.querySelectorAll(".shift-day.whole")).toHaveLength(2));
    for (const title of within(bar).getAllByRole("button", { name: /day ·/ })) expect(title).toHaveAttribute("aria-pressed", "true");
  });

  it("shows only shifts, grouped by day, and counts the open shift first", async () => {
    const fetcher = mount();
    const bar = await screen.findByRole("group", { name: "Shifts" });
    expect(within(bar).getByText(/^Today ·/)).toBeInTheDocument();
    expect(within(bar).getByText(/^Yesterday ·/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Custom" })).toBeNull();
    expect(within(bar).getByRole("button", { name: /Shift 3/ })).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(dashboardUrls(fetcher).some((url) => url.includes("time_from=16%3A00") && url.includes("time_to=23%3A59"))).toBe(true));
    expect(screen.getByRole("button", { name: "Close shift 3" })).toBeInTheDocument();
  });

  it("names each day by its date and has no Close button when the company works by date", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((request) => {
      const url = String(request);
      if (url.includes("/shifts")) return json({ items: url.includes("date_from=") ? [open, shift("y1", yesterday, 1, "04:00", "23:59")] : [], open });
      if (url.includes("/dashboard")) return json(dashboard);
      return json({});
    });
    render(<ThemeProvider><I18nProvider><RoleContext.Provider value={{ role: "ADMIN", granted: [], byDay: { endsAt: "04:00" } }}><MemoryRouter><Dashboard token="t" /></MemoryRouter></RoleContext.Provider></I18nProvider></ThemeProvider>);
    const bar = await screen.findByRole("group", { name: "Days" });
    expect(within(bar).queryByText(/Shift \d/)).toBeNull();
    expect(within(bar).getAllByRole("button")).toHaveLength(2);
    expect(within(bar).getByText(/Open · closes 4:00/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Close shift/ })).toBeNull();
  });

  it("counts a closed shift's own hours when it is picked", async () => {
    const fetcher = mount();
    const bar = await screen.findByRole("group", { name: "Shifts" });
    fireEvent.click(within(bar).getByRole("button", { name: /Shift 2/ }));
    await waitFor(() => expect(dashboardUrls(fetcher).some((url) => url.includes("time_from=07%3A00") && url.includes("time_to=15%3A59"))).toBe(true));
    expect(screen.queryByRole("button", { name: "Close shift 3" })).toBeNull();
  });

  it("opens older shifts as a month calendar", async () => {
    mount();
    const more = await screen.findByRole("button", { name: "Older shifts · Period" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(more);
    expect(more).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: /Pick a day/ }));
    const sheet = await screen.findByRole("dialog", { name: "Older shifts" });
    expect(within(sheet).getByRole("button", { name: "Previous month" })).toBeInTheDocument();
  });

  it("shows a whole day when its title is picked", async () => {
    const fetcher = mount();
    const bar = await screen.findByRole("group", { name: "Shifts" });
    fireEvent.click(within(bar).getByRole("button", { name: /^Yesterday ·/ }));
    await waitFor(() => expect(dashboardUrls(fetcher).some((url) => url.includes(`date_from=${yesterday}`) && url.includes(`date_to=${yesterday}`) && url.includes("time_from=00%3A00") && url.includes("time_to=23%3A59"))).toBe(true));
    expect(screen.getByText(/whole day/)).toBeInTheDocument();
  });

  it("shows a range of days from Period", async () => {
    const fetcher = mount();
    fireEvent.click(await screen.findByRole("button", { name: "Older shifts · Period" }));
    fireEvent.click(screen.getByRole("button", { name: /From a day to a day/ }));
    const sheet = await screen.findByRole("dialog", { name: "Period" });
    fireEvent.click(within(sheet).getByRole("button", { name: "Last 7 days" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Show this period" }));
    const first = cairoDate(6);
    await waitFor(() => expect(dashboardUrls(fetcher).some((url) => url.includes(`date_from=${first}`) && url.includes(`date_to=${today}`))).toBe(true));
    // The chip goes back to the open shift.
    fireEvent.click(screen.getByRole("button", { name: "Back to the open shift" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Close shift 3" })).toBeInTheDocument());
  });

  it("keeps the chosen shift when another page opens", async () => {
    const fetcher = mount();
    fireEvent.click(within(await screen.findByRole("group", { name: "Shifts" })).getByRole("button", { name: /Shift 2/ }));
    cleanup();
    render(<ThemeProvider><I18nProvider><MemoryRouter><Transactions token="t" /></MemoryRouter></I18nProvider></ThemeProvider>);
    await waitFor(() => expect(fetcher.mock.calls.map(([request]) => String(request)).some((url) => url.includes("/transactions?") && url.includes("time_from=07%3A00") && url.includes("time_to=15%3A59"))).toBe(true));
  });
});
