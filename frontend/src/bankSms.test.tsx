import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BankSms } from "./bankSms";
import { I18nProvider } from "./i18n";
import { Dashboard } from "./pages";
import { ThemeProvider } from "./preferences";

const json = (value: unknown) => Promise.resolve(new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } }));
const T0 = "2026-12-18T10:44:00+00:00";
const late = {
  total_seconds: 10200, late: true, slowest: "to_app", source: "inbox",
  stages: [
    { stage: "to_phone", from: T0, to: T0, seconds: 6, reasons: [] },
    { stage: "to_app", from: T0, to: "2026-12-18T13:30:00+00:00", seconds: 9960, reasons: ["caught_from_inbox", "app_closed_low_memory", "battery_optimized", "something_new"] },
    { stage: "to_send", from: "2026-12-18T13:30:00+00:00", to: "2026-12-18T13:34:00+00:00", seconds: 240, reasons: [] },
  ],
};
const row = (delay: unknown) => ({ event_id: "e1", device_id: "d1", device_name: "Bank phone", sender: "QNB", source: "bank", occurred_at: T0, amount: "500.00", currency: "EGP", status: "UNUSED", candidate_id: null, reason: null, delay });

function serve(items: unknown[], alerts: unknown[] = []) {
  vi.spyOn(globalThis, "fetch").mockImplementation((request) => {
    const url = String(request);
    if (url.includes("/bank-sms")) return json({ items, total: items.length, limit: 50, offset: 0, counts: {} });
    if (url.includes("/alerts")) return json({ alerts });
    if (url.includes("/dashboard")) return json({ totals_by_currency: [], review_totals_by_currency: [], bank_sms_received_totals: [], transactions_by_device: [] });
    if (url.includes("/shifts")) return json({ items: [], open: null });
    return json({ items: [], total: 0 });
  });
}
const mount = (page: React.ReactNode) => render(<ThemeProvider><I18nProvider><MemoryRouter>{page}</MemoryRouter></I18nProvider></ThemeProvider>);

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.sessionStorage.clear(); localStorage.clear(); });

describe("late bank SMS", () => {
  it("marks a late SMS and shows where and why it waited", async () => {
    serve([row(late)]);
    mount(<BankSms token="t" />);
    const badge = await screen.findByRole("button", { name: /Late by 2 h 50 min/ });
    expect(screen.queryByText("On the phone, before the app caught it")).toBeNull();
    fireEvent.click(badge);
    expect(screen.getByText("On the phone, before the app caught it")).toBeInTheDocument();
    expect(screen.getByText(/Caught later from the phone's inbox/)).toBeInTheDocument();
    expect(screen.getByText(/Android closed the app: low memory/)).toBeInTheDocument();
    expect(screen.getByText(/Battery optimisation was on/)).toBeInTheDocument();
    expect(screen.getByText(/something_new/)).toBeInTheDocument();
  });

  it("shows nothing extra for an SMS on time or from before the record", async () => {
    serve([row({ ...late, late: false, slowest: null }), { ...row(null), event_id: "e2" }]);
    mount(<BankSms token="t" />);
    expect(await screen.findAllByText("Bank phone")).not.toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Late by/ })).toBeNull();
  });

  it("lists a late SMS warning with its proven fix on the dashboard", async () => {
    serve([], [{ key: "late_sms:e1", kind: "late_sms", device: "Bank phone", since: T0, minutes: 170, stage: "to_app", reasons: ["caught_from_inbox"], fixes: [{ cause: "battery_optimized", en: "Set it to Unrestricted.", ar: "خليها غير مقيد." }] }]);
    mount(<Dashboard token="t" />);
    expect(await screen.findByText(/late by 2 h 50 min/)).toBeInTheDocument();
    expect(screen.getByText("Set it to Unrestricted.")).toBeInTheDocument();
  });
});

describe("phone disconnection on the dashboard", () => {
  it("shows a phone_gap as a disconnection with its times, cause and confirmed fix", async () => {
    serve([], [{ key: "phone_gap:d1:x", kind: "phone_gap", device: "Bank phone", since: "2026-12-18T09:30:00+00:00", until: "2026-12-18T13:34:00+00:00", cause: "app_killed", detail: "battery_saving", fixes: [{ cause: "battery_optimized", en: "Set it to Unrestricted.", ar: "خليها غير مقيد." }] }]);
    mount(<Dashboard token="t" />);
    expect(await screen.findByText(/The app was closed by the phone/)).toBeInTheDocument();
    expect(screen.getByText(/11:30/)).toBeInTheDocument();
    expect(screen.getByText(/15:34/)).toBeInTheDocument();
    expect(screen.getByText("Set it to Unrestricted.")).toBeInTheDocument();
    expect(screen.getAllByText("Phone was disconnected").length).toBeGreaterThan(0);
    expect(screen.queryByText(/no matching receipt/)).toBeNull();
    expect(screen.queryByText("0.00")).toBeNull();
  });
});
