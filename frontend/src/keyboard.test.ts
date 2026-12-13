import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import html from "../index.html?raw";
import { installKeyboardAvoidance, opensKeyboard, reveal } from "./keyboard";

function rect(top: number, height: number): DOMRect {
  return { top, bottom: top + height, height, left: 0, right: 360, width: 360, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
}

/** A phone screen 800 px tall: sticky top bar 0–64, tab bar 740–800. */
function phonePage() {
  document.body.innerHTML = `
    <header class="topbar"></header>
    <main><label>Name <input id="name"></label><input id="check" type="checkbox"><input id="day" type="date"><textarea id="note"></textarea></main>
    <nav class="tab-bar"></nav>
    <div role="dialog"><input id="in-dialog"></div>`;
  vi.spyOn(document.querySelector(".topbar")!, "getBoundingClientRect").mockReturnValue(rect(0, 64));
  vi.spyOn(document.querySelector(".tab-bar")!, "getBoundingClientRect").mockReturnValue(rect(740, 60));
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
}
const field = (id: string) => document.getElementById(id) as HTMLElement;
function place(id: string, top: number, height = 44) {
  const el = field(id);
  vi.spyOn(el, "getBoundingClientRect").mockReturnValue(rect(top, height));
  el.scrollIntoView = vi.fn();
  return el;
}

beforeEach(() => {
  phonePage();
  window.scrollBy = vi.fn() as typeof window.scrollBy;
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  delete document.documentElement.dataset.keyboard;
});

describe("opensKeyboard", () => {
  it("is true for text fields and false for pickers, boxes and buttons", () => {
    expect(opensKeyboard(field("name"))).toBe(true);
    expect(opensKeyboard(field("note"))).toBe(true);
    expect(opensKeyboard(field("check"))).toBe(false);
    expect(opensKeyboard(field("day"))).toBe(false);
    expect(opensKeyboard(document.body)).toBe(false);
    (field("name") as HTMLInputElement).readOnly = true;
    expect(opensKeyboard(field("name"))).toBe(false);
  });
});

describe("reveal", () => {
  it("leaves a field that is already clear of the bars", () => {
    const el = place("name", 300);
    expect(reveal(el)).toBe(false);
    expect(el.scrollIntoView).not.toHaveBeenCalled();
  });

  it("scrolls a field hidden behind the tab bar into view", () => {
    const el = place("name", 720);
    expect(reveal(el)).toBe(true);
    expect(el.scrollIntoView).toHaveBeenCalledWith({ block: "center", inline: "nearest" });
  });

  it("scrolls a field tucked under the sticky top bar into view", () => {
    const el = place("name", 40);
    expect(reveal(el)).toBe(true);
  });

  it("ignores the page's bars for a field inside a dialog", () => {
    const el = place("in-dialog", 730);
    expect(reveal(el)).toBe(false);
  });

  it("nudges the page when the keyboard still covers the field after centring", () => {
    Object.defineProperty(window, "visualViewport", { configurable: true, value: { offsetTop: 0, height: 420, addEventListener() {}, removeEventListener() {} } });
    try {
      const el = place("in-dialog", 500);
      expect(reveal(el)).toBe(true);
      // Still at 500 after scrollIntoView (mocked): the page moves up by the hidden part.
      expect(window.scrollBy).toHaveBeenCalledWith({ top: 500 + 44 - (420 - 24) });
    } finally {
      Object.defineProperty(window, "visualViewport", { configurable: true, value: undefined });
    }
  });
});

describe("installKeyboardAvoidance", () => {
  it("marks the page while a text field is focused on a touch screen", async () => {
    const undo = installKeyboardAvoidance(window, { touch: () => true });
    place("name", 300);
    field("name").focus();
    expect(document.documentElement.dataset.keyboard).toBe("open");
    field("name").blur();
    await new Promise((done) => setTimeout(done, 5));
    expect(document.documentElement.dataset.keyboard).toBeUndefined();
    undo();
  });

  it("keeps the mark when moving from one field to the next", async () => {
    const undo = installKeyboardAvoidance(window, { touch: () => true });
    place("name", 300); place("note", 400);
    field("name").focus();
    field("note").focus();
    await new Promise((done) => setTimeout(done, 5));
    expect(document.documentElement.dataset.keyboard).toBe("open");
    undo();
  });

  it("does nothing for a checkbox or on a computer", () => {
    const touchUndo = installKeyboardAvoidance(window, { touch: () => true });
    field("check").focus();
    expect(document.documentElement.dataset.keyboard).toBeUndefined();
    touchUndo();
    const undo = installKeyboardAvoidance(window, { touch: () => false });
    field("name").focus();
    expect(document.documentElement.dataset.keyboard).toBeUndefined();
    undo();
  });

  it("scrolls the focused field clear of the tab bar once the keyboard is up", async () => {
    const undo = installKeyboardAvoidance(window, { touch: () => true });
    const el = place("name", 720);
    el.focus();
    await new Promise((done) => setTimeout(done, 450));
    expect(el.scrollIntoView).toHaveBeenCalled();
    undo();
  });
});

describe("viewport", () => {
  // (The tab bar's hiding is CSS, which the test run leaves out: the
  // phone screenshots check it.)
  it("lets the keyboard resize the page, as in the phone app", () => {
    expect(html).toContain("interactive-widget=resizes-content");
  });
});
