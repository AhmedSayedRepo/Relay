import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConnectionLog } from "./connectionLog";
import { cairoDate } from "./hooks";
import { I18nProvider } from "./i18n";

const json = (value: unknown) => Promise.resolve(new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } }));
const day = cairoDate();
const at = (time: string) => new Date(`${day}T${time}:00+02:00`).toISOString();
const phones = [{ id: "d1", name: "Counter", sms: false }, { id: "d2", name: "Bank phone", sms: true }];
const base = { device_id: "d2", device_name: "Bank phone", day, sms_phone: true, threshold_minutes: 30 };

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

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
