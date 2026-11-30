import { useEffect } from "react";

/** Rows that can scroll sideways: categories, shift cards, wide tables. */
const ROWS = ".category-tabs, .shift-strip, .table-wrap, .journey";

/** Marks which ends of a sideways row still hide something, in either direction. */
function mark(row: HTMLElement) {
  const hidden = row.scrollWidth - row.clientWidth;
  const done = Math.abs(row.scrollLeft);
  const end = hidden > 4 && done < hidden - 4, start = hidden > 4 && done > 4;
  // Only touch the classes when they change: a class change restyles the row.
  if (row.classList.contains("more-end") !== end) row.classList.toggle("more-end", end);
  if (row.classList.contains("more-start") !== start) row.classList.toggle("more-start", start);
}

/**
 * Keeps a fade on the side of every sideways row that still has more to
 * swipe to, on every page, so nobody misses the categories or columns past
 * the edge of a phone screen.
 */
export function SwipeFades() {
  useEffect(() => {
    let frame = 0;
    const all = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => document.querySelectorAll<HTMLElement>(ROWS).forEach(mark)); };
    // At most once a frame per row, never inside the scroll event itself.
    const due = new Set<HTMLElement>(); let pending = 0;
    // While a row moves, "scrolling" rests anything animated inside it.
    const resting = new Map<HTMLElement, number>();
    const scrolled = (event: Event) => {
      const row = event.target; if (!(row instanceof HTMLElement) || !row.matches(ROWS)) return;
      if (!resting.has(row)) row.classList.add("scrolling");
      window.clearTimeout(resting.get(row));
      resting.set(row, window.setTimeout(() => { row.classList.remove("scrolling"); resting.delete(row); }, 200));
      due.add(row);
      if (!pending) pending = requestAnimationFrame(() => { pending = 0; due.forEach(mark); due.clear(); });
    };
    document.addEventListener("scroll", scrolled, { capture: true, passive: true });
    window.addEventListener("resize", all);
    const changes = new MutationObserver(all);
    changes.observe(document.body, { childList: true, subtree: true, characterData: true });
    all();
    return () => { cancelAnimationFrame(frame); cancelAnimationFrame(pending); resting.forEach((timer) => window.clearTimeout(timer)); document.removeEventListener("scroll", scrolled, { capture: true }); window.removeEventListener("resize", all); changes.disconnect(); };
  }, []);
  return null;
}
