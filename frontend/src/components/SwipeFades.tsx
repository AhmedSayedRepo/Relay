import { useEffect } from "react";

/** Rows that can scroll sideways: categories, shift cards, wide tables. */
const ROWS = ".category-tabs, .shift-strip, .table-wrap, .journey";

/** Marks which ends of a sideways row still hide something, in either direction. */
function mark(row: HTMLElement) {
  const hidden = row.scrollWidth - row.clientWidth;
  const done = Math.abs(row.scrollLeft);
  row.classList.toggle("more-end", hidden > 4 && done < hidden - 4);
  row.classList.toggle("more-start", hidden > 4 && done > 4);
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
    const scrolled = (event: Event) => { const row = event.target; if (row instanceof HTMLElement && row.matches(ROWS)) mark(row); };
    document.addEventListener("scroll", scrolled, { capture: true, passive: true });
    window.addEventListener("resize", all);
    const changes = new MutationObserver(all);
    changes.observe(document.body, { childList: true, subtree: true, characterData: true });
    all();
    return () => { cancelAnimationFrame(frame); document.removeEventListener("scroll", scrolled, { capture: true }); window.removeEventListener("resize", all); changes.disconnect(); };
  }, []);
  return null;
}
