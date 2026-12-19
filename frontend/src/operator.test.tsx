import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { Layout } from "./components/Layout";
import { Dashboard, Devices, DuplicateDetail, HelpPage, ProcessingQueue, Reports, CollectionSettings, SmsSources, SmsVerificationPanel, TransactionDetail, Transactions } from "./pages";
import { contextHelp, getHelpTopics, helpRegistry, helpTopics } from "./help/topics";
import { ar } from "./i18n/ar";
import { en } from "./i18n/en";
import { I18nProvider } from "./i18n";
import { ThemeProvider } from "./preferences";

const json = (value: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } }));
const page = <T,>(items: T[]) => ({ items, total: items.length, limit: 25, offset: 0 });
const dashboard = { date_from: "2026-09-01", date_to: "2026-09-07", final_transaction_count: 2, reviewed_count: 1, needs_review_count: 1, duplicate_group_count: 1, duplicate_candidate_count: 1, processing_failure_count: 0, pending_processing_count: 1, receipt_image_activity: 2, sms_activity: 1, hidden_image_count: 0, totals_by_currency: [{ currency: "EGP", amount: "2501.00", transaction_count: 2 }], processing_by_status: [], activity_by_source: [], transactions_by_device: [] };
const transaction = {
  id: "candidate-1", job_id: "job-1", object_id: "object-1", device_id: "device-1", device_name: "مكتب الاستقبال",
  receipt_type: "INSTAPAY", review_status: "NEEDS_REVIEW", processing_status: "NEEDS_REVIEW", processing_failure: null,
  amount: "2501.00", currency: "EGP", transaction_occurred_at: "2026-09-06T12:00:00Z", reference_original: "IPN-123/A",
  sender_name: "أحمد علي", recipient_name: "Nora Smith", duplicate_group_id: "group-1", duplicate_of_candidate_id: "candidate-0",
  duplicate_reason: "NORMALIZED_REFERENCE_MATCH", is_canonical: false, source_type: "IMAGE", received_at: "2026-09-06T12:01:00Z",
  created_at: "2026-09-06T12:02:00Z", ocr_mean_confidence: 0.91, image_url: "/api/v1/receipts/candidate-1/image",
};

function providers(node: React.ReactNode) {
  return <ThemeProvider><I18nProvider>{node}</I18nProvider></ThemeProvider>;
}
function renderRelay(node: React.ReactNode) { return render(providers(node)); }
function atRoute(path: string, routePath: string, element: React.ReactNode) {
  return renderRelay(<MemoryRouter initialEntries={[path]}><Routes><Route path={routePath} element={element} /></Routes></MemoryRouter>);
}
function leafPaths(value: unknown, prefix = ""): string[] {
  if (typeof value === "string") return [prefix];
  if (Array.isArray(value)) return value.flatMap((item, index) => leafPaths(item, prefix + "." + index));
  if (value && typeof value === "object") return Object.entries(value).flatMap(([key, item]) => leafPaths(item, prefix ? prefix + "." + key : key));
  return [];
}

beforeEach(() => {
  vi.restoreAllMocks(); localStorage.clear(); sessionStorage.clear(); document.documentElement.removeAttribute("lang"); document.documentElement.removeAttribute("dir"); delete document.documentElement.dataset.theme;
});
afterEach(() => { cleanup(); document.body.removeAttribute("data-scroll-locked"); document.body.removeAttribute("style"); });

describe("Sprint 7 operator experience", () => {
  it("keeps complete English and Arabic catalogs in exact key parity", () => {
    expect(leafPaths(ar).sort()).toEqual(leafPaths(en).sort());
    for (const catalog of [en, ar]) for (const path of leafPaths(catalog)) expect(path).not.toBe("");
    expect(ar.navigation.dashboard).toBe("لوحة التحكم");
    expect(ar.navigation.transactions).toBe("المعاملات");
  });

  it("keeps all 33 Help topics stable, connected, and bilingual", () => {
    const english = getHelpTopics("en"); const arabic = getHelpTopics("ar");
    expect(english).toHaveLength(33); expect(arabic).toHaveLength(33); expect(arabic.map((topic) => topic.id)).toEqual(english.map((topic) => topic.id));
    expect(helpRegistry.size).toBe(helpTopics.length);
    for (const topic of english) for (const related of topic.related) expect(helpRegistry.has(related)).toBe(true);
    for (const topicId of Object.values(contextHelp)) expect(helpRegistry.has(topicId)).toBe(true);
    expect(arabic.every((topic) => topic.title && topic.summary && topic.steps.every(Boolean))).toBe(true);
  });

  it("persists only allowlisted locale and sets true document direction", async () => {
    renderRelay(<App />);
    fireEvent.click(screen.getByRole("button", { name: "العربية" }));
    await waitFor(() => expect(document.documentElement).toHaveAttribute("dir", "rtl"));
    expect(document.documentElement).toHaveAttribute("lang", "ar");
    expect(screen.getByRole("heading", { name: "مرحباً بك في Relay" })).toBeInTheDocument();
    expect(localStorage.getItem("relay.locale")).toBe("ar");
    expect(localStorage.getItem("access_token")).toBeNull();
    cleanup(); localStorage.setItem("relay.locale", "unsafe-locale");
    renderRelay(<App />); await waitFor(() => expect(document.documentElement).toHaveAttribute("lang", "en"));
  });

  it("persists light, dark, and system theme choices without credentials", async () => {
    renderRelay(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Dark" }));
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("dark"));
    expect(localStorage.getItem("relay.theme")).toBe("dark");
    fireEvent.click(screen.getByRole("button", { name: "Light" }));
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("light"));
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));
    await waitFor(() => expect(localStorage.getItem("relay.theme")).toBe("system"));
    expect([...Array(localStorage.length)].map((_, index) => localStorage.key(index)).sort()).toEqual(["relay.locale", "relay.theme"]);
  });

  it("shows dashboard loading and currency-separated operational hierarchy", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => json(dashboard));
    renderRelay(<MemoryRouter><Dashboard token="token" /></MemoryRouter>);
    expect(screen.getByRole("status")).toHaveTextContent("Loading operational data");
    expect(await screen.findByText("Received by bank SMS")).toBeInTheDocument();
    expect(screen.getByText("Not confirmed yet")).toBeInTheDocument();
    expect(screen.getAllByText(/2,501/).length).toBeGreaterThan(0);
  });

  it("shows rejected receipts as their own card, in place of confirmed duplicates", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => json({ ...dashboard, rejected_count: 4 }));
    renderRelay(<MemoryRouter><Dashboard token="token" /></MemoryRouter>);
    const card = (await screen.findByText("Rejected receipts")).closest(".metric");
    expect(card).toHaveTextContent("4");
    expect(screen.queryByText("Confirmed duplicates")).not.toBeInTheDocument();
    expect(screen.queryByText(/4 rejected/)).not.toBeInTheDocument();
  });

  it("leaves the duplicate column empty for a receipt with no copies, instead of saying Unique", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((request) => String(request).includes("/shifts") ? json({ items: [], open: null }) : json({ items: [{ id: "r1", created_at: "2026-09-07T10:00:00Z", review_status: "AUTO_ACCEPTED", is_canonical: false, duplicate_of_candidate_id: null, device_name: "Counter", amount: "100.00", currency: "EGP", reference_original: "REF1" }], total: 1 }));
    renderRelay(<MemoryRouter><Transactions token="token" /></MemoryRouter>);
    expect(await screen.findByText("REF1")).toBeInTheDocument();
    expect(screen.queryByText("Unique")).not.toBeInTheDocument();
  });

  it("renders intentional authorization, service, and empty states", async () => {
    // The shift bar asks for /shifts too: only the list answers 403, then empty.
    const fetcher = vi.spyOn(globalThis, "fetch");
    fetcher.mockImplementation((request) => String(request).includes("/shifts") ? json({ items: [], open: null }) : json({ error: { message: "Denied" } }, 403));
    renderRelay(<Transactions token="token" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("session is invalid or expired");
    cleanup();
    fetcher.mockImplementation((request) => String(request).includes("/shifts") ? json({ items: [], open: null }) : json(page([])));
    renderRelay(<Transactions token="token" />);
    expect(await screen.findByText("No transactions in this range.")).toBeInTheDocument();
    expect(screen.getByText(/Change the filters/)).toBeInTheDocument();
  });

  it("applies server filters and isolates references, money, and mixed Arabic data", async () => {
    const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation(() => json(page([transaction])));
    atRoute("/transactions", "/transactions", <Transactions token="token" />);
    const link = await screen.findByRole("link", { name: /Open transaction evidence IPN-123/ });
    expect(link).toHaveAttribute("href", "/transactions/candidate-1");
    expect(screen.getByText("IPN-123/A").closest("bdi")).toHaveAttribute("dir", "ltr");
    expect(screen.getByText(/2,501/).closest("bdi")).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("أحمد علي")).toBeInTheDocument();
    // When it reached the phone shows the seconds: copies come seconds apart.
    expect(screen.getByText(new Date("2026-09-06T12:02:00Z").toLocaleString("en", { dateStyle: "medium", timeStyle: "medium" }))).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "IPN-123" } }); fireEvent.change(screen.getByLabelText("Search in"), { target: { value: "reference" } });
    // The filters live in the Filters menu now; each one shows as a chip.
    fireEvent.click(screen.getByRole("button", { name: "Filters" }));
    fireEvent.change(screen.getByLabelText("Review"), { target: { value: "NEEDS_REVIEW" } });
    fireEvent.change(screen.getByLabelText("Duplicate"), { target: { value: "DUPLICATE" } });
    fireEvent.change(screen.getByLabelText("Currency"), { target: { value: "egp" } });
    fireEvent.change(screen.getByLabelText("Sort"), { target: { value: "reference" } });
    await waitFor(() => expect(fetcher).toHaveBeenCalledWith(expect.stringMatching(/search=IPN-123.*search_field=reference.*review_status=NEEDS_REVIEW.*duplicate_status=DUPLICATE.*currency=EGP.*sort_by=reference/), expect.any(Object)));
    fireEvent.click(screen.getByRole("button", { name: "Show 1 results" }));
    expect(screen.getByRole("button", { name: "Filters, 4 in use" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove filter Currency: EGP" }));
    expect(screen.getByRole("button", { name: "Filters, 3 in use" })).toBeInTheDocument();
  });

  it("shows protected evidence and fails closed without a trust projection", async () => {
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:receipt") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation((request) => {
      const url = String(request);
      if (url.endsWith("/image")) return Promise.resolve(new Response("image", { status: 200 }));
      return json({ ...transaction, ocr: { provider: "tesseract", text: "safe <script>text</script>" }, review_history: [], duplicate_resolution_history: [] });
    });
    atRoute("/transactions/candidate-1", "/transactions/:id", <TransactionDetail token="token" />);
    expect(await screen.findByRole("heading", { name: "Receipt journey" })).toBeInTheDocument();
    expect(screen.getByText("Final").closest("li")).toHaveClass("pending");
    expect(await screen.findByRole("img", { name: /Receipt evidence for IPN-123/ })).toHaveAttribute("src", "blob:receipt");
    expect(document.querySelector("script")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Show technical evidence"));
    expect(screen.getByText((_, element) => element?.tagName === "PRE" && Boolean(element.textContent?.includes("safe <script>text</script>")))).toBeInTheDocument();
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Record audited review" })).not.toBeInTheDocument();
    expect(fetcher.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("compares canonical and duplicate evidence while preserving provenance", async () => {
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:receipt") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    const canonical = { ...transaction, id: "candidate-0", is_canonical: true, duplicate_of_candidate_id: null, amount: "2500.00", sender_name: "Ahmed" };
    vi.spyOn(globalThis, "fetch").mockImplementation((request, init) => {
      const url = String(request); if (url.endsWith("/image")) return Promise.resolve(new Response("image", { status: 200 }));
      if (url.includes("/resolution") && init?.method === "POST") return json({ status: "recorded" });
      return json({ group_id: "group-1", group_size: 2, members: [canonical, transaction] });
    });
    atRoute("/duplicates/group-1", "/duplicates/:id", <DuplicateDetail token="token" />);
    expect(await screen.findByText("Why Relay grouped these")).toBeInTheDocument();
    expect(screen.getByText("Canonical candidate")).toBeInTheDocument();
    expect(screen.getAllByText("Differs from canonical").length).toBeGreaterThanOrEqual(2);
    fireEvent.change(screen.getAllByLabelText("Operator decision")[1], { target: { value: "CONFIRMED_DUPLICATE" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Record audited decision" })[1]);
    expect(await screen.findByText(/deterministic link remains preserved/i)).toBeInTheDocument();
  });

  it("offers reading again for any failed image, up to five attempts", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((request, init) => {
      if (String(request).endsWith("/retry") && init?.method === "POST") return json({ id: "job-1", status: "PENDING" });
      return json({ items: [{ id: "job-1", status: "FAILED", failure_code: "OCR_TIMEOUT", attempt_count: 3, max_attempts: 5, next_attempt_at: "2026-09-07T00:00:00Z", object_id: "one" }, { id: "job-2", status: "FAILED", failure_code: "OCR_EMPTY", attempt_count: 5, max_attempts: 5, next_attempt_at: "2026-09-07T00:00:00Z", object_id: "two" }], has_more: false });
    });
    renderRelay(<ProcessingQueue token="token" />);
    const retry = await screen.findByRole("button", { name: "Read again" });
    expect(screen.getAllByRole("button", { name: "Read again" })).toHaveLength(1);
    expect(screen.getAllByText("No retry")).toHaveLength(1);
    fireEvent.click(retry);
    expect(await screen.findByText(/read again within a minute/i)).toBeInTheDocument();
  });

  it("downloads a filtered export and translates device configuration without secrets", async () => {
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:export") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const fetcher = vi.spyOn(globalThis, "fetch").mockImplementation((request) => String(request).includes("export.xlsx") ? Promise.resolve(new Response("xlsx", { status: 200, headers: { "Content-Disposition": 'attachment; filename="relay-filtered.xlsx"' } })) : json(dashboard));
    renderRelay(<Reports token="token" />); await screen.findByText(/2 final transactions/);
    fireEvent.change(screen.getByLabelText("Currency"), { target: { value: "egp" } }); fireEvent.click(screen.getByRole("button", { name: "Export Excel" }));
    expect(await screen.findByText("Workbook downloaded.")).toBeInTheDocument(); expect(click).toHaveBeenCalled();
    cleanup();
    fetcher.mockImplementation(() => json(page([{ id: "device-1", name: "Front desk", status: "ACTIVE", last_seen_at: "2026-09-07T00:00:00Z", external_device_id: "installation-1", app_version: "0.6.0", configuration_version: 4, transaction_count: 10, duplicate_count: 2, needs_review_count: 1, configuration: { sms_enabled: true, image_rules: 2 } }])));
    renderRelay(<Devices token="token" />);
    expect(await screen.findByRole("heading", { name: "Front desk" })).toBeInTheDocument();
    expect(screen.getByText("SMS collection")).toBeInTheDocument(); expect(screen.getByText("Image rules")).toBeInTheDocument();
    expect(screen.queryByText("sensitive-credential-value")).not.toBeInTheDocument();
  });

  it("turns on receipt-image and bank SMS collection for a device", async () => {
    const writes: { expected_version: number; settings: { collectors: Record<string, { enabled: boolean; rules: unknown[] }> } }[] = []; let version = 1;
    vi.spyOn(globalThis, "fetch").mockImplementation((_request, init) => {
      if (init?.method === "PUT") { const body = JSON.parse(String(init.body)); writes.push(body); version += 1; return json({ version, schema_version: 1, settings: body.settings }); }
      return json({ version, schema_version: 1, settings: {} });
    });
    renderRelay(<CollectionSettings deviceId="device-1" token="token" />);
    const save = await screen.findByRole("button", { name: "Save" }); expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Receipt images from a folder" }));
    expect(screen.getByRole("checkbox", { name: "Receipt images from a folder" })).toBeChecked(); expect(writes).toHaveLength(0);
    fireEvent.click(save);
    expect(await screen.findByText(/^Saved\./)).toBeInTheDocument();
    expect(writes[0].expected_version).toBe(1); expect(writes[0].settings.collectors.images.enabled).toBe(true); expect(writes[0].settings.collectors.sms.enabled).toBe(false);
    fireEvent.click(screen.getByRole("checkbox", { name: "Bank SMS" }));
    expect(screen.getByText(/^Any sender:/)).toBeInTheDocument(); fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[1].settings.collectors.sms).toEqual({ enabled: true, rules: [{ id: "any-bank", enabled: true, body: { any_contains: ["EGP", "جنيه", "ج.م", "ج م", "L.E"] } }] });
    fireEvent.change(screen.getByLabelText(/Only these senders/), { target: { value: "CIB, NBE" } }); fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(writes).toHaveLength(3));
    expect(writes[2].expected_version).toBe(3); expect(writes[2].settings.collectors.sms.rules).toHaveLength(2); expect(writes[2].settings.collectors.images.enabled).toBe(true);
  });

  it("lets an operator opt a device in and out of training capture", async () => {
    const device = { id: "device-1", name: "Front desk", status: "ACTIVE", last_seen_at: null, external_device_id: "installation-1", app_version: "0.6.0", configuration_version: 1, transaction_count: 0, duplicate_count: 0, needs_review_count: 0, configuration: {} };
    let saved = false; const writes: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((request, init) => {
      const url = String(request);
      if (url.endsWith("/devices/device-1/training-consent")) {
        if (init?.method === "PUT") { const body = JSON.parse(String(init.body)) as { enabled: boolean }; writes.push(body); if (body.enabled === false) return json({ error: { message: "nope" } }, 500); saved = body.enabled; }
        return json({ device_id: "device-1", enabled: saved });
      }
      return json(page([device]));
    });
    renderRelay(<Devices token="token" />);
    const toggle = await screen.findByRole("checkbox", { name: "Use this device’s reviewed receipts for model training" });
    expect(toggle).not.toBeChecked(); expect(screen.getByText(/^Off:/)).toBeInTheDocument();
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toBeChecked()); expect(screen.getByText(/^On:/)).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(await screen.findByRole("alert")).toHaveTextContent("The change was not saved."); expect(toggle).toBeChecked();
    expect(writes).toEqual([{ enabled: true }, { enabled: false }]);
  });

  it("shows SMS verification and lets an operator pick the matching SMS", async () => {
    const options = [{ event_id: "sms-1", device_id: "phone-b", amount: "1250.50", currency: "EGP", occurred_at: "2026-09-06T12:01:00Z", in_window: true }];
    const writes: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((_request, init) => {
      if (init?.method === "PUT") { writes.push(JSON.parse(String(init.body))); return json({ status: "VERIFIED", method: "MANUAL", sms: options[0], option_count: 1, options: [] }); }
      return json({ status: "AMBIGUOUS", method: "AUTO", sms: null, option_count: 2, options });
    });
    renderRelay(<SmsVerificationPanel id="candidate-1" token="token" />);
    expect(await screen.findByText("Choose SMS")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use this SMS" }));
    expect(await screen.findByText("SMS verified")).toBeInTheDocument();
    expect(screen.getByText("Operator")).toBeInTheDocument();
    expect(writes).toEqual([{ sms_event_id: "sms-1" }]);
  });

  it("re-checks a rejected receipt against unused bank SMS and brings it back", async () => {
    const posts: string[] = []; const restored = vi.fn();
    vi.spyOn(globalThis, "fetch").mockImplementation((request, init) => {
      const url = String(request);
      if (url.includes("/unused-sms")) return json({ items: [{ event_id: "sms-9", at: "2026-11-30T17:37:00Z", amount: "3000.00", currency: "EGP" }] });
      if (init?.method === "POST") { posts.push(url + " " + String(init.body)); return Promise.resolve(new Response(null, { status: 204 })); }
      return json({ status: "NOT_READY", method: null, sms: null, option_count: 0, options: [] });
    });
    renderRelay(<SmsVerificationPanel id="candidate-9" token="token" rejected onRestored={restored} />);
    fireEvent.click(await screen.findByRole("button", { name: "Re-check now" }));
    expect(await screen.findByText("A bank SMS with this amount is unused:")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Bring back and confirm" }));
    await waitFor(() => expect(restored).toHaveBeenCalled());
    expect(posts).toEqual(['/api/v1/receipts/candidate-9/restore-with-sms {"sms_event_id":"sms-9"}'].map((tail) => expect.stringContaining(tail)));
  });

  it("shows which bank accounts check a phone's receipts and saves money in / out", async () => {
    let direction = "IN"; const sent: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((_request, init) => {
      if (init?.method === "PUT") { sent.push(String(init.body)); ({ direction } = JSON.parse(String(init.body)) as { direction: string }); }
      return json({ device_id: "device-a", sms_device_ids: [], direction });
    });
    const accounts = [
      { id: "cib", name: "CIB company", active: true, all_branches: true, branch_ids: [], devices: [{ id: "bank-1", name: "Bank phone" }] },
      { id: "qnb", name: "QNB Maadi", active: true, all_branches: false, branch_ids: ["maadi"], devices: [{ id: "bank-2", name: "Maadi phone" }] },
      { id: "off", name: "Old account", active: false, all_branches: true, branch_ids: [], devices: [{ id: "bank-3", name: "Old phone" }] },
    ];
    renderRelay(<SmsSources deviceId="device-a" token="token" branchId="main" accounts={accounts} />);
    expect(await screen.findByText("CIB company")).toBeInTheDocument();
    expect(screen.queryByText("QNB Maadi")).toBeNull(); expect(screen.queryByText("Old account")).toBeNull();
    fireEvent.change(screen.getByLabelText("This phone's receipts are for"), { target: { value: "OUT" } });
    await waitFor(() => expect(direction).toBe("OUT"));
    expect(JSON.parse(sent[0])).toEqual({ sms_device_ids: [], direction: "OUT" });
    cleanup();
    renderRelay(<SmsSources deviceId="bank-1" token="token" accountId="cib" accounts={accounts} />);
    expect(await screen.findByText("Bank SMS phone")).toBeInTheDocument();
    expect(screen.getByText("CIB company")).toBeInTheDocument();
    expect(screen.queryByLabelText("This phone's receipts are for")).toBeNull();
  });

  it("supports Arabic Help search with no mixed Relay-controlled labels", () => {
    localStorage.setItem("relay.locale", "ar"); renderRelay(<HelpPage />);
    expect(screen.getByRole("heading", { name: "دليل Relay" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("البحث في المساعدة"), { target: { value: "إعادة المعالجة" } });
    expect(screen.getByRole("heading", { name: "إعادة المعالجة الآمنة" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "نطاقات التاريخ" })).not.toBeInTheDocument();
  });

  it("exposes keyboard-operable responsive navigation semantics", () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => json(dashboard));
    atRoute("/", "*", <Routes><Route element={<Layout token="test-token" signOut={() => undefined} />}><Route index element={<Dashboard token="token" />} /></Route></Routes>);
    const menu = screen.getByRole("button", { name: "Open navigation" });
    expect(menu).toHaveAttribute("aria-expanded", "false"); fireEvent.click(menu); expect(menu).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("link", { name: "Transactions" })).toHaveAttribute("href", "/transactions");
    expect(screen.getByText("Skip to main content")).toHaveAttribute("href", "#main-content");
  });

  it("keeps the bearer token in memory through sign-in", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((request) => String(request).includes("/auth/login") ? json({ access_token: "memory-token" }) : json(dashboard));
    renderRelay(<App />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "admin@example.com" } }); fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-password" } }); fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Operations overview" })).toBeInTheDocument());
    expect(localStorage.getItem("access_token")).toBeNull(); // Only saved filters live in sessionStorage; never the token.
    expect(Object.keys(sessionStorage).filter((key) => !key.startsWith("relay.filters."))).toEqual([]);
    expect(Object.values(sessionStorage).some((value) => String(value).includes("memory-token"))).toBe(false);
    expect([...Array(localStorage.length)].map((_, index) => localStorage.key(index)).sort()).toEqual(["relay.locale", "relay.remember", "relay.theme"]);
  });
});
