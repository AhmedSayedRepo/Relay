import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { I18nProvider } from "./i18n";
import { ThemeProvider } from "./preferences";

const json = (value: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } }));
const renderRelay = () => render(<ThemeProvider><I18nProvider><App /></I18nProvider></ThemeProvider>);

beforeEach(() => { vi.restoreAllMocks(); localStorage.clear(); sessionStorage.clear(); window.location.hash = ""; });
afterEach(() => cleanup());

describe("opening the console when signed in last time", () => {
  it("shows a loading screen, never the login form, while the session comes back", async () => {
    localStorage.setItem("relay.signedIn", "1");
    let finish: (value: Response) => void = () => undefined;
    vi.spyOn(globalThis, "fetch").mockImplementation((request) => {
      if (String(request).endsWith("/auth/session")) return new Promise<Response>((resolve) => { finish = resolve; });
      return json({ error: { message: "not here" } }, 404);
    });
    renderRelay();
    expect(document.querySelector(".resume-splash")).not.toBeNull();
    expect(screen.queryByLabelText("Email")).toBeNull();
    finish(new Response(JSON.stringify({ access_token: "t" }), { status: 200, headers: { "Content-Type": "application/json" } }));
    await waitFor(() => expect(document.querySelector(".resume-splash")).toBeNull());
    expect(screen.queryByLabelText("Email")).toBeNull();
  });

  it("falls back to the login form when the session is gone, and forgets the flag", async () => {
    localStorage.setItem("relay.signedIn", "1");
    vi.spyOn(globalThis, "fetch").mockImplementation(() => json({}, 401));
    renderRelay();
    expect(await screen.findByLabelText("Email")).toBeInTheDocument();
    expect(localStorage.getItem("relay.signedIn")).toBeNull();
  });

  it("remembers a session that came back by itself, so the next start shows no login form", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((request) => String(request).endsWith("/auth/session") ? json({ access_token: "t" }) : json({ error: { message: "not here" } }, 404));
    renderRelay();
    await waitFor(() => expect(localStorage.getItem("relay.signedIn")).toBe("1"));
  });

  it("goes straight to the login form when not signed in before", () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => json({}, 401));
    renderRelay();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });
});

describe("a reset or invite link on a browser that is still signed in", () => {
  it("opens the reset form, not a blank page", async () => {
    localStorage.setItem("relay.signedIn", "1");
    window.location.hash = "#/reset-password?token=I75QY47z-wUHRUTAbhMLEFiK7rL3ZJU0jULJBpPuURU";
    vi.spyOn(globalThis, "fetch").mockImplementation((request) => String(request).endsWith("/auth/session") ? json({ access_token: "t" }) : String(request).endsWith("/auth/me") ? json({ role: "ADMIN", granted: [] }) : json({ error: { message: "not here" } }, 404));
    renderRelay();
    expect(await screen.findByRole("heading", { name: "Choose a new password" })).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByRole("heading", { name: "Choose a new password" })).toBeInTheDocument();
  });
});
