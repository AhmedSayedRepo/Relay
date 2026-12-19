import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectionLog } from "./connectionLog";
import { I18nProvider } from "./i18n";

const json = (value: unknown) => Promise.resolve(new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } }));
// Pinned to a winter day: Egypt is UTC+2 in winter, so the +02:00 offsets below stay right all year.
const day = "2026-01-15";
const at = (time: string) => new Date(`${day}T${time}:00+02:00`).toISOString();
const phones = [{ id: "d1", name: "Counter", sms: false }, { id: "d2", name: "Bank phone", sms: true }];
const base = { device_id: "d2", device_name: "Bank phone", day, sms_phone: true, threshold_minutes: 30 };

beforeEach(() => {
  // Fake only Date so the component's cairoDate() sees the pinned winter day; timers stay real.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(`${day}T10:00:00Z`));
});

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); });

function mount(body: unknown) {
  const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation(() => json(body));
  render(<I18nProvider><ConnectionLog token="t" phones={phones} /></I18nProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Connection log" }));
  return fetcher;
}

describe("ConnectionLog", () => {
  it("lists a gap with its cause, time and fix, SMS phone first", async () => {
    const fetcher = mount({ ...base, contacts: 9, first_at: at("09:00"), last_at: at("14:00"), gaps: [{ from: at("09:15"), to: at("11:30"), minutes: 135, open: false, cause: "app_killed", detail: "", fixes: [{ cause: "battery", en: "Turn off battery optimisation", ar: "اقفل توفير البطارية" }] }] });
    expect(await screen.findByText("11:30", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("The app was closed by the phone")).toBeInTheDocument();
    expect(screen.getByText("Turn off battery optimisation")).toBeInTheDocument();
    expect(String(fetcher.mock.calls[0][0])).toContain("device_id=d2");
    expect(String(fetcher.mock.calls[0][0])).toContain(`day=${day}`);
  });

  it("says so when the phone had no contact that day", async () => {
    mount({ ...base, contacts: 0, first_at: null, last_at: null, gaps: [] });
    await waitFor(() => expect(screen.getByText("No contact from this phone on this day.")).toBeInTheDocument());
  });
});
