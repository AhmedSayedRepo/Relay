// Phones: while the on-screen keyboard is up, the field being typed in stays
// in sight. The bottom tab bar steps aside (it would otherwise ride on top of
// the keyboard and cover the field), and a field that ends up behind the
// keyboard, the tab bar or the sticky top bar is scrolled back into view.

/** Inputs that open a picker or nothing (not a keyboard). */
const NO_KEYBOARD = new Set([
  "button", "checkbox", "color", "date", "datetime-local", "file", "hidden", "image",
  "month", "radio", "range", "reset", "submit", "time", "week",
]);

/** True for an element that opens the on-screen keyboard when focused. */
export function opensKeyboard(el: Element | null): el is HTMLElement {
  if (!(el instanceof HTMLElement)) return false;
  if (el instanceof HTMLTextAreaElement) return !el.readOnly && !el.disabled;
  if (el instanceof HTMLInputElement) return !NO_KEYBOARD.has(el.type) && !el.readOnly && !el.disabled;
  return el.isContentEditable === true;
}

/** Space kept between the field and whatever would cover it, in CSS pixels. */
const MARGIN = 24;

/** Whatever pins itself over the page: the sticky top bar and the phone tab bar. */
function shown(selector: string, doc: Document): DOMRect | null {
  const el = doc.querySelector(selector);
  if (!(el instanceof HTMLElement)) return null;
  const view = doc.defaultView;
  if (view && view.getComputedStyle(el).display === "none") return null;
  const rect = el.getBoundingClientRect();
  return rect.height > 0 ? rect : null;
}

/**
 * The part of the screen the user can actually see, in viewport coordinates:
 * the visual viewport (above the keyboard), less the top bar and tab bar when
 * the field is on the page itself (a dialog sits above both).
 */
export function visibleArea(field: HTMLElement, win: Window = window): { top: number; bottom: number } {
  const vv = win.visualViewport;
  let top = vv ? vv.offsetTop : 0;
  let bottom = vv ? vv.offsetTop + vv.height : win.innerHeight;
  if (!field.closest("[role='dialog'], [role='alertdialog'], .dialog")) {
    const bar = shown(".topbar", win.document);
    if (bar && bar.bottom > top && bar.top <= top + 1) top = bar.bottom;
    const tabs = shown(".tab-bar", win.document);
    if (tabs && tabs.top < bottom) bottom = tabs.top;
  }
  return { top, bottom };
}

/** Scrolls `field` into the visible area if any part of it is covered. */
export function reveal(field: HTMLElement, win: Window = window): boolean {
  const rect = field.getBoundingClientRect();
  if (rect.height === 0 && rect.width === 0) return false;
  const { top, bottom } = visibleArea(field, win);
  // A tall text box only needs its top lines in view (where typing starts).
  const needed = Math.min(rect.height, Math.max(0, bottom - top - 2 * MARGIN));
  if (rect.top >= top + MARGIN && rect.top + needed <= bottom - MARGIN) return false;
  field.scrollIntoView({ block: "center", inline: "nearest" });
  // `center` centres on the layout viewport; if the visual viewport is
  // smaller (keyboard over the page), nudge the page by what is still hidden.
  const after = field.getBoundingClientRect();
  const below = after.top + needed - (bottom - MARGIN);
  const above = top + MARGIN - after.top;
  if (below > 0) win.scrollBy({ top: below });
  else if (above > 0) win.scrollBy({ top: -above });
  return true;
}

export interface KeyboardOptions {
  /** Touch screens only: a computer's keyboard covers nothing. */
  touch?: () => boolean;
}

/**
 * Marks the page while a keyboard field is focused (`<html data-keyboard="open">`,
 * which hides the tab bar on phones) and keeps that field visible as the
 * keyboard opens and the screen resizes. Returns a function that undoes it.
 */
export function installKeyboardAvoidance(win: Window = window, options: KeyboardOptions = {}): () => void {
  const doc = win.document;
  const root = doc.documentElement;
  const touch = options.touch ?? (() => win.matchMedia?.("(pointer: coarse)").matches ?? false);
  let frame = 0;
  const timers: number[] = [];

  const active = (): HTMLElement | null => {
    const el = doc.activeElement;
    return opensKeyboard(el) ? el : null;
  };
  const clearTimers = () => {
    while (timers.length) win.clearTimeout(timers.pop());
    if (frame) win.cancelAnimationFrame(frame);
    frame = 0;
  };
  const keepVisible = () => {
    if (frame) return;
    frame = win.requestAnimationFrame(() => {
      frame = 0;
      const field = active();
      if (field) reveal(field, win);
    });
  };

  const onFocusIn = (event: FocusEvent) => {
    if (!touch() || !opensKeyboard(event.target as Element)) return;
    root.dataset.keyboard = "open";
    // The keyboard slides up over ~250 ms; check again once it has settled
    // (visualViewport resize covers most browsers, the timers the rest).
    keepVisible();
    clearTimers();
    timers.push(win.setTimeout(keepVisible, 150), win.setTimeout(keepVisible, 400));
  };
  const onFocusOut = () => {
    // Moving from one field to the next keeps the keyboard (and the mark).
    win.setTimeout(() => {
      if (!active()) {
        delete root.dataset.keyboard;
        clearTimers();
      }
    }, 0);
  };
  const onResize = () => {
    if (root.dataset.keyboard === "open") keepVisible();
  };

  doc.addEventListener("focusin", onFocusIn);
  doc.addEventListener("focusout", onFocusOut);
  win.visualViewport?.addEventListener("resize", onResize);
  win.addEventListener("resize", onResize);
  return () => {
    doc.removeEventListener("focusin", onFocusIn);
    doc.removeEventListener("focusout", onFocusOut);
    win.visualViewport?.removeEventListener("resize", onResize);
    win.removeEventListener("resize", onResize);
    clearTimers();
    delete root.dataset.keyboard;
  };
}
