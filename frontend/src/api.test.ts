import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";

afterEach(() => vi.restoreAllMocks());

describe("api", () => {
  it("accepts 204 No Content (send back to Review) without reading a body", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
    await expect(api("/receipts/r-1/reopen", "token", { method: "POST" })).resolves.toBeUndefined();
  });
  it("still parses JSON bodies", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ ok: 1 }), { status: 200 }));
    await expect(api<{ ok: number }>("/x", "token")).resolves.toEqual({ ok: 1 });
  });
});
