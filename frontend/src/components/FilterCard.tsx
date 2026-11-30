import type { ReactNode } from "react";

/**
 * A number card that filters the list below it on the same page. Picking
 * the chosen card again shows everything.
 */
export function FilterCard({ label, value, active, onPick, tone = "", title }: { label: string; value: ReactNode; active: boolean; onPick: () => void; tone?: string; title?: string }) {
  return <button type="button" className={"metric metric-link filter-card " + tone + (active ? " active" : "")} aria-pressed={active} title={title} onClick={onPick}><span>{label}</span><strong>{value}</strong></button>;
}
